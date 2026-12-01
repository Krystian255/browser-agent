import uuid

from pathlib import Path

from core.file_proposals import (
    PROJECT_ROOT,
    connect,
    _resolve_target,
    _hash_file,
    _read_original_content,
    BLOCKED_PATHS,
    MAX_CONTENT_SIZE,
    now,
)


MAX_BATCH_FILES = 20
MAX_BATCH_SIZE = 5_000_000


def create_batch(conversation_id, files, summary=""):
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Brak identyfikatora rozmowy.")

    if not isinstance(files, list) or not files:
        raise ValueError("Pakiet musi zawierać co najmniej jeden plik.")

    if len(files) > MAX_BATCH_FILES:
        raise ValueError(
            f"Pakiet może zawierać maksymalnie {MAX_BATCH_FILES} plików."
        )

    if not isinstance(summary, str):
        raise ValueError("Opis pakietu musi być tekstem.")

    prepared = []
    seen_paths = set()
    total_size = 0

    for index, item in enumerate(files, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Plik nr {index} musi być obiektem.")

        path = item.get("path")
        content = item.get("content")
        file_summary = item.get("summary", "")

        if not isinstance(path, str) or not path.strip():
            raise ValueError(f"Nieprawidłowa ścieżka pliku nr {index}.")

        if not isinstance(content, str):
            raise ValueError(f"Treść pliku nr {index} musi być tekstem.")

        if not isinstance(file_summary, str):
            raise ValueError(f"Opis pliku nr {index} musi być tekstem.")

        size = len(content.encode("utf-8"))

        if size > MAX_CONTENT_SIZE:
            raise ValueError(
                f"Plik {path} przekracza limit 1 MB."
            )

        total_size += size

        if total_size > MAX_BATCH_SIZE:
            raise ValueError("Pakiet przekracza łączny limit 5 MB.")

        relative_path = Path(path)

        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise PermissionError("Niedozwolona ścieżka.")

        candidate = PROJECT_ROOT

        for part in relative_path.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise PermissionError(
                    f"Dowiązania symboliczne są zablokowane: {path}"
                )

        target = _resolve_target(path)
        normalized = relative_path.as_posix()

        if normalized in seen_paths:
            raise ValueError(
                f"Ten sam plik występuje w pakiecie więcej niż raz: {normalized}"
            )

        seen_paths.add(normalized)

        prepared.append({
            "path": normalized,
            "content": content,
            "summary": file_summary,
            "expected_hash": _hash_file(target),
            "original_content": _read_original_content(target),
        })

    batch_id = str(uuid.uuid4())
    timestamp = now()

    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS change_batches (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                result TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS change_batch_files (
                id TEXT PRIMARY KEY,
                batch_id TEXT NOT NULL,
                path TEXT NOT NULL,
                content TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                expected_hash TEXT,
                original_content TEXT,
                FOREIGN KEY(batch_id) REFERENCES change_batches(id),
                UNIQUE(batch_id, path)
            )
        """)

        db.execute("""
            INSERT INTO change_batches (
                id, conversation_id, summary, status,
                result, created_at, updated_at
            )
            VALUES (?, ?, ?, 'pending', '', ?, ?)
        """, (
            batch_id,
            conversation_id,
            summary,
            timestamp,
            timestamp,
        ))

        for item in prepared:
            db.execute("""
                INSERT INTO change_batch_files (
                    id, batch_id, path, content,
                    summary, expected_hash, original_content
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                str(uuid.uuid4()),
                batch_id,
                item["path"],
                item["content"],
                item["summary"],
                item["expected_hash"],
                item["original_content"],
            ))

    return {
        "batch_id": batch_id,
        "status": "pending",
        "summary": summary,
        "file_count": len(prepared),
        "files": [
            {
                "path": item["path"],
                "summary": item["summary"],
            }
            for item in prepared
        ],
        "message": (
            "Pakiet przygotowany. Żaden plik nie został zmieniony. "
            "Pakiet oczekuje na zatwierdzenie użytkownika."
        ),
    }


def list_pending_batches(conversation_id):
    with connect() as db:
        _ensure_batch_tables(db)

        batches = db.execute("""
            SELECT id, summary, status, created_at
            FROM change_batches
            WHERE conversation_id = ? AND status = 'pending'
            ORDER BY created_at DESC
        """, (conversation_id,)).fetchall()

        result = []

        for batch in batches:
            files = db.execute("""
                SELECT id, path, content, summary, expected_hash, original_content
                FROM change_batch_files
                WHERE batch_id = ?
                ORDER BY path
            """, (batch["id"],)).fetchall()

            result.append({
                "id": batch["id"],
                "summary": batch["summary"],
                "status": batch["status"],
                "created_at": batch["created_at"],
                "files": [dict(item) for item in files],
            })

    return result


# ---------------------------------------------------------
# Bezpieczne zatwierdzanie pakietów zmian
# ---------------------------------------------------------

import fcntl
import hashlib
import json
import os
import shutil
import stat
import tempfile
from contextlib import contextmanager


BATCH_LOCK_PATH = PROJECT_ROOT / "data" / "batch_approval.lock"


@contextmanager
def _batch_lock():
    BATCH_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)

    with BATCH_LOCK_PATH.open("a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _batch_target(relative_path):
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("Ścieżka pliku nie może być pusta.")

    # Odrzucamy niejednoznaczne ścieżki.
    if "\\" in relative_path or "\x00" in relative_path:
        raise PermissionError("Niedozwolony format ścieżki.")

    raw_parts = relative_path.split("/")

    if any(part in ("", ".", "..") for part in raw_parts):
        raise PermissionError("Niedozwolona ścieżka.")

    if any(part.startswith(".") for part in raw_parts):
        raise PermissionError("Nie można modyfikować ukrytych plików.")

    normalized = "/".join(raw_parts)

    if (
        normalized in BLOCKED_PATHS
        or normalized.startswith("data/backups/")
        or normalized.startswith("data/agent.db-")
    ):
        raise PermissionError("Ten plik jest chroniony.")

    root = PROJECT_ROOT.resolve()
    candidate = PROJECT_ROOT

    # Nie pozwalamy przechodzić przez dowiązania symboliczne.
    for part in raw_parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise PermissionError(
                f"Dowiązania symboliczne są zablokowane: {normalized}"
            )

    target = candidate.resolve(strict=False)

    if not target.is_relative_to(root) or target == root:
        raise PermissionError("Dostęp poza katalog projektu jest zablokowany.")

    if not target.parent.is_dir():
        raise ValueError(f"Katalog docelowy nie istnieje: {normalized}")

    if target.exists() and not target.is_file():
        raise ValueError(f"To nie jest zwykły plik: {normalized}")

    return target, normalized


def _fsync_directory(path):
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def _ensure_batch_tables(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS change_batches (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS change_batch_files (
            id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            path TEXT NOT NULL,
            content TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            expected_hash TEXT,
            original_content TEXT,
            FOREIGN KEY(batch_id) REFERENCES change_batches(id),
            UNIQUE(batch_id, path)
        )
    """)

    columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(change_batches)").fetchall()
    }

    if "manifest" not in columns:
        db.execute("""
            ALTER TABLE change_batches
            ADD COLUMN manifest TEXT NOT NULL DEFAULT ''
        """)

    file_columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(change_batch_files)"
        ).fetchall()
    }

    if "original_content" not in file_columns:
        db.execute("""
            ALTER TABLE change_batch_files
            ADD COLUMN original_content TEXT
        """)


def reject_batch(batch_id, conversation_id):
    with _batch_lock():
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _ensure_batch_tables(db)

            cursor = db.execute("""
                UPDATE change_batches
                SET status = 'rejected', updated_at = ?
                WHERE id = ?
                  AND conversation_id = ?
                  AND status = 'pending'
            """, (now(), batch_id, conversation_id))

            if cursor.rowcount != 1:
                db.rollback()
                raise ValueError(
                    "Pakiet nie istnieje lub nie jest już oczekujący."
                )

            db.commit()

    return {"id": batch_id, "status": "rejected"}


def approve_batch(batch_id, conversation_id):
    temporary_files = []
    prepared = []
    manifest = []

    with _batch_lock():
        # Pobranie pakietu i zablokowanie równoległej zmiany jego statusu.
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _ensure_batch_tables(db)

            batch = db.execute("""
                SELECT *
                FROM change_batches
                WHERE id = ? AND conversation_id = ?
            """, (batch_id, conversation_id)).fetchone()

            if batch is None:
                db.rollback()
                raise ValueError("Nie znaleziono pakietu.")

            if batch["status"] != "pending":
                db.rollback()
                raise ValueError("Pakiet nie jest już oczekujący.")

            files = db.execute("""
                SELECT path, content, summary, expected_hash
                FROM change_batch_files
                WHERE batch_id = ?
                ORDER BY path
            """, (batch_id,)).fetchall()

            if not files:
                db.rollback()
                raise ValueError("Pakiet nie zawiera plików.")

            db.commit()

        try:
            # Najpierw sprawdzamy WSZYSTKIE pliki.
            for item in files:
                target, normalized = _batch_target(item["path"])
                current_hash = _hash_file(target)

                if current_hash != item["expected_hash"]:
                    raise RuntimeError(
                        f"Plik {normalized} zmienił się od przygotowania "
                        "pakietu. Nie zapisano żadnych zmian."
                    )

                prepared.append({
                    "path": normalized,
                    "target": target,
                    "content": item["content"],
                    "expected_hash": item["expected_hash"],
                    "existed": current_hash is not None,
                })

            # Przygotowanie wszystkich nowych wersji i kopii zapasowych.
            backup_root = PROJECT_ROOT / "data" / "backups" / batch_id

            if backup_root.exists() and backup_root.is_symlink():
                raise PermissionError("Katalog kopii zapasowych jest dowiązaniem.")

            for item in prepared:
                target = item["target"]
                backup_path = None

                if item["existed"]:
                    backup_path = backup_root / item["path"]
                    backup_path.parent.mkdir(parents=True, exist_ok=True)

                    # Nie zapisujemy kopii przez dowiązania symboliczne.
                    check = backup_root
                    for part in Path(item["path"]).parts:
                        check = check / part
                        if check.is_symlink():
                            raise PermissionError(
                                "Niebezpieczne dowiązanie w katalogu kopii."
                            )

                    if backup_path.exists():
                        raise RuntimeError(
                            "Kopia zapasowa dla tego pliku już istnieje."
                        )

                    shutil.copy2(target, backup_path)

                    if _hash_file(backup_path) != item["expected_hash"]:
                        raise RuntimeError(
                            f"Nie udało się zweryfikować kopii {item['path']}."
                        )

                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=target.parent,
                    prefix=".agent-batch-",
                    delete=False,
                ) as temporary:
                    temp_path = Path(temporary.name)
                    temporary.write(item["content"].encode("utf-8"))
                    temporary.flush()
                    os.fsync(temporary.fileno())

                temporary_files.append(temp_path)

                if item["existed"]:
                    original_mode = stat.S_IMODE(target.stat().st_mode)
                    os.chmod(temp_path, original_mode)
                else:
                    os.chmod(temp_path, 0o644)

                item["temp_path"] = temp_path
                item["backup_path"] = backup_path

                manifest.append({
                    "path": item["path"],
                    "existed": item["existed"],
                    "expected_hash": item["expected_hash"],
                    "new_hash": hashlib.sha256(
                        item["content"].encode("utf-8")
                    ).hexdigest(),
                    "backup_path": (
                        str(backup_path.relative_to(PROJECT_ROOT))
                        if backup_path else None
                    ),
                })

            # Dziennik musi trafić do SQLite PRZED pierwszym zapisem pliku.
            with connect() as db:
                db.execute("BEGIN IMMEDIATE")
                _ensure_batch_tables(db)

                cursor = db.execute("""
                    UPDATE change_batches
                    SET status = 'applying',
                        manifest = ?,
                        result = ?,
                        updated_at = ?
                    WHERE id = ?
                      AND conversation_id = ?
                      AND status = 'pending'
                """, (
                    json.dumps(manifest, ensure_ascii=False),
                    "Rozpoczęto zatwierdzanie pakietu.",
                    now(),
                    batch_id,
                    conversation_id,
                ))

                if cursor.rowcount != 1:
                    db.rollback()
                    raise RuntimeError(
                        "Nie udało się zarezerwować pakietu do zatwierdzenia."
                    )

                db.commit()

            # Ponowna kontrola i zapis kolejnych plików.
            for item in prepared:
                target = item["target"]

                # Ponowna kontrola ścieżki i zawartości przed zapisem.
                checked_target, _ = _batch_target(item["path"])

                if checked_target != target:
                    raise RuntimeError("Zmieniła się ścieżka docelowa.")

                if _hash_file(target) != item["expected_hash"]:
                    raise RuntimeError(
                        f"Plik {item['path']} zmienił się podczas zatwierdzania."
                    )

                if item["existed"]:
                    os.replace(item["temp_path"], target)
                else:
                    # link() nie nadpisze pliku utworzonego w międzyczasie.
                    os.link(item["temp_path"], target)
                    item["temp_path"].unlink()

                item["temp_path"] = None
                _fsync_directory(target.parent)

            result_text = (
                f"Zatwierdzono pakiet. Zmieniono {len(prepared)} plików. "
                f"Kopie zapasowe: data/backups/{batch_id}/"
            )

            with connect() as db:
                db.execute("BEGIN IMMEDIATE")
                cursor = db.execute("""
                    UPDATE change_batches
                    SET status = 'approved',
                        result = ?,
                        updated_at = ?
                    WHERE id = ?
                      AND conversation_id = ?
                      AND status = 'applying'
                """, (result_text, now(), batch_id, conversation_id))

                if cursor.rowcount != 1:
                    db.rollback()
                    raise RuntimeError(
                        "Pliki zapisano, ale nie udało się potwierdzić statusu."
                    )

                db.commit()

            return {
                "id": batch_id,
                "status": "approved",
                "file_count": len(prepared),
                "files": [item["path"] for item in prepared],
                "result": result_text,
            }

        except Exception as error:
            rollback_errors = []

            # Cofamy tylko pliki, których aktualna zawartość odpowiada
            # wersji przygotowanej przez ten pakiet.
            for item in reversed(prepared):
                target = item["target"]
                new_hash = hashlib.sha256(
                    item["content"].encode("utf-8")
                ).hexdigest()

                try:
                    current_hash = _hash_file(target)

                    if current_hash == item["expected_hash"]:
                        # Plik nie został jeszcze zmieniony.
                        continue

                    if current_hash != new_hash:
                        raise RuntimeError(
                            "Plik ma nieoczekiwaną zawartość; "
                            "nie zostanie nadpisany podczas rollbacku."
                        )

                    if item["existed"]:
                        backup_path = item.get("backup_path")

                        if not backup_path or not backup_path.is_file():
                            raise RuntimeError("Brakuje kopii zapasowej.")

                        with tempfile.NamedTemporaryFile(
                            mode="wb",
                            dir=target.parent,
                            prefix=".agent-rollback-",
                            delete=False,
                        ) as temporary:
                            restore_path = Path(temporary.name)
                            with backup_path.open("rb") as source:
                                shutil.copyfileobj(source, temporary)
                            temporary.flush()
                            os.fsync(temporary.fileno())

                        shutil.copystat(backup_path, restore_path)
                        os.replace(restore_path, target)
                    else:
                        target.unlink()

                    _fsync_directory(target.parent)

                except Exception as rollback_error:
                    rollback_errors.append(
                        f"{item['path']}: {rollback_error}"
                    )

            for temp_path in temporary_files:
                if temp_path is not None:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            final_status = (
                "rollback_failed" if rollback_errors else "failed"
            )

            details = str(error)

            if rollback_errors:
                details += " | Błędy przywracania: " + "; ".join(rollback_errors)

            try:
                with connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    _ensure_batch_tables(db)
                    db.execute("""
                        UPDATE change_batches
                        SET status = ?, result = ?, updated_at = ?
                        WHERE id = ? AND conversation_id = ?
                    """, (
                        final_status,
                        details,
                        now(),
                        batch_id,
                        conversation_id,
                    ))
                    db.commit()
            except Exception:
                pass

            raise RuntimeError(
                f"Zatwierdzanie pakietu nie powiodło się. "
                f"Status: {final_status}. Szczegóły: {details}"
            ) from error

        finally:
            for temp_path in temporary_files:
                if temp_path is not None:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass


def recover_interrupted_batches():
    """
    Odzyskuje pakiety pozostawione w statusie 'applying'.
    Bezpiecznie cofa zmiany, korzystając z manifestu i kopii zapasowych.
    Nie nadpisuje plików o nieoczekiwanej zawartości.
    """
    recovered = []

    with _batch_lock():
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _ensure_batch_tables(db)

            batches = db.execute("""
                SELECT id, manifest
                FROM change_batches
                WHERE status = 'applying'
                ORDER BY created_at
            """).fetchall()

            db.commit()

        for batch in batches:
            batch_id = batch["id"]
            errors = []
            restored = []

            try:
                manifest = json.loads(batch["manifest"] or "[]")

                if not isinstance(manifest, list) or not manifest:
                    raise RuntimeError("Brak prawidłowego manifestu.")

                for item in reversed(manifest):
                    if not isinstance(item, dict):
                        errors.append("Nieprawidłowy wpis manifestu.")
                        continue

                    relative_path = item.get("path")
                    expected_hash = item.get("expected_hash")
                    new_hash = item.get("new_hash")
                    existed = item.get("existed")

                    try:
                        if not isinstance(relative_path, str):
                            raise RuntimeError("Nieprawidłowa ścieżka.")

                        if not isinstance(new_hash, str) or len(new_hash) != 64:
                            raise RuntimeError("Nieprawidłowy hash nowego pliku.")

                        if existed not in (True, False):
                            raise RuntimeError("Nieprawidłowa informacja o pliku.")

                        if expected_hash is not None:
                            if not isinstance(expected_hash, str) or len(expected_hash) != 64:
                                raise RuntimeError("Nieprawidłowy hash poprzedniego pliku.")

                        target, normalized = _batch_target(relative_path)

                        if normalized != relative_path:
                            raise RuntimeError("Ścieżka w manifeście nie jest znormalizowana.")

                        current_hash = _hash_file(target)

                        # Plik nie został jeszcze zmieniony.
                        if current_hash == expected_hash:
                            continue

                        # Nieznana zawartość — nie dotykamy pliku.
                        if current_hash != new_hash:
                            raise RuntimeError(
                                "Zawartość pliku jest nieoczekiwana. "
                                "Odmowa automatycznego nadpisania."
                            )

                        if existed:
                            expected_backup = (
                                Path("data") / "backups" / batch_id / relative_path
                            ).as_posix()

                            if item.get("backup_path") != expected_backup:
                                raise RuntimeError("Nieprawidłowa ścieżka kopii zapasowej.")

                            backup_path = PROJECT_ROOT / expected_backup

                            # Sprawdzamy każdy element ścieżki kopii.
                            check = PROJECT_ROOT
                            for part in Path(expected_backup).parts:
                                check = check / part
                                if check.is_symlink():
                                    raise RuntimeError(
                                        "Kopia zapasowa zawiera dowiązanie symboliczne."
                                    )

                            if not backup_path.is_file():
                                raise RuntimeError("Brakuje kopii zapasowej.")

                            if _hash_file(backup_path) != expected_hash:
                                raise RuntimeError(
                                    "Hash kopii zapasowej jest niezgodny."
                                )

                            # Ponowna kontrola przed przywróceniem.
                            if _hash_file(target) != new_hash:
                                raise RuntimeError(
                                    "Plik zmienił się podczas odzyskiwania."
                                )

                            with tempfile.NamedTemporaryFile(
                                mode="wb",
                                dir=target.parent,
                                prefix=".agent-recovery-",
                                delete=False,
                            ) as temporary:
                                restore_path = Path(temporary.name)

                                with backup_path.open("rb") as source:
                                    shutil.copyfileobj(source, temporary)

                                temporary.flush()
                                os.fsync(temporary.fileno())

                            try:
                                shutil.copystat(backup_path, restore_path)

                                if _hash_file(restore_path) != expected_hash:
                                    raise RuntimeError(
                                        "Przywracany plik ma nieprawidłowy hash."
                                    )

                                if _hash_file(target) != new_hash:
                                    raise RuntimeError(
                                        "Plik zmienił się przed przywróceniem."
                                    )

                                os.replace(restore_path, target)
                                _fsync_directory(target.parent)
                            finally:
                                restore_path.unlink(missing_ok=True)

                        else:
                            # Usuwamy wyłącznie plik utworzony przez ten pakiet.
                            if _hash_file(target) != new_hash:
                                raise RuntimeError(
                                    "Nowy plik zmienił się przed usunięciem."
                                )

                            target.unlink()
                            _fsync_directory(target.parent)

                        restored.append(relative_path)

                    except Exception as error:
                        errors.append(f"{relative_path}: {error}")

            except Exception as error:
                errors.append(str(error))

            final_status = "rollback_failed" if errors else "failed"

            message = (
                "Odzyskiwanie po przerwanym zatwierdzaniu zakończone. "
                f"Przywrócono {len(restored)} plików."
            )

            if errors:
                message += " Błędy: " + "; ".join(errors)

            with connect() as db:
                db.execute("BEGIN IMMEDIATE")

                cursor = db.execute("""
                    UPDATE change_batches
                    SET status = ?,
                        result = ?,
                        updated_at = ?
                    WHERE id = ?
                      AND status = 'applying'
                """, (
                    final_status,
                    message,
                    now(),
                    batch_id,
                ))

                db.commit()

                if cursor.rowcount == 1:
                    recovered.append({
                        "id": batch_id,
                        "status": final_status,
                        "restored": restored,
                        "errors": errors,
                        "result": message,
                    })

    return recovered


def undo_batch(batch_id, conversation_id):
    """
    Ręcznie cofa zatwierdzony pakiet zmian.
    Najpierw weryfikuje cały pakiet, a dopiero potem modyfikuje pliki.
    """
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ValueError("Brak identyfikatora pakietu.")

    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Brak identyfikatora rozmowy.")

    with _batch_lock():
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _ensure_batch_tables(db)

            batch = db.execute("""
                SELECT id, conversation_id, status, manifest
                FROM change_batches
                WHERE id = ? AND conversation_id = ?
            """, (batch_id, conversation_id)).fetchone()

            if batch is None:
                db.rollback()
                raise ValueError("Nie znaleziono pakietu.")

            if batch["status"] != "approved":
                db.rollback()
                raise ValueError(
                    "Można cofnąć wyłącznie zatwierdzony pakiet."
                )

            try:
                manifest = json.loads(batch["manifest"] or "")
            except (TypeError, json.JSONDecodeError) as error:
                db.rollback()
                raise RuntimeError("Manifest pakietu jest nieprawidłowy.") from error

            db.commit()

        if not isinstance(manifest, list) or not manifest:
            raise RuntimeError("Manifest pakietu jest pusty lub nieprawidłowy.")

        prepared = []
        seen_paths = set()

        # Pełna walidacja manifestu, plików i kopii przed zmianami.
        for item in manifest:
            if not isinstance(item, dict):
                raise RuntimeError("Nieprawidłowy wpis manifestu.")

            relative_path = item.get("path")
            expected_hash = item.get("expected_hash")
            new_hash = item.get("new_hash")
            existed = item.get("existed")
            backup_relative = item.get("backup_path")

            if not isinstance(relative_path, str):
                raise RuntimeError("Nieprawidłowa ścieżka w manifeście.")

            if relative_path in seen_paths:
                raise RuntimeError("Manifest zawiera powtórzoną ścieżkę.")

            seen_paths.add(relative_path)

            if not isinstance(new_hash, str) or len(new_hash) != 64:
                raise RuntimeError("Nieprawidłowy hash nowego pliku.")

            if existed not in (True, False):
                raise RuntimeError("Nieprawidłowa informacja o pliku.")

            if existed:
                if not isinstance(expected_hash, str) or len(expected_hash) != 64:
                    raise RuntimeError("Nieprawidłowy hash poprzedniego pliku.")
            elif expected_hash is not None:
                raise RuntimeError("Nowy plik nie może mieć starego hasha.")

            target, normalized = _batch_target(relative_path)

            if normalized != relative_path:
                raise RuntimeError("Ścieżka w manifeście nie jest znormalizowana.")

            current_hash = _hash_file(target)

            if current_hash != new_hash:
                raise RuntimeError(
                    f"Plik {relative_path} zmienił się po zatwierdzeniu. "
                    "Nie cofnięto żadnego pliku."
                )

            backup_path = None

            if existed:
                expected_backup = (
                    Path("data") / "backups" / batch_id / relative_path
                ).as_posix()

                if backup_relative != expected_backup:
                    raise RuntimeError(
                        f"Nieprawidłowa ścieżka kopii dla {relative_path}."
                    )

                backup_path = PROJECT_ROOT / expected_backup

                check = PROJECT_ROOT
                for part in Path(expected_backup).parts:
                    check = check / part
                    if check.is_symlink():
                        raise RuntimeError(
                            "Kopia zapasowa zawiera dowiązanie symboliczne."
                        )

                if not backup_path.is_file():
                    raise RuntimeError(
                        f"Brakuje kopii zapasowej: {relative_path}."
                    )

                if _hash_file(backup_path) != expected_hash:
                    raise RuntimeError(
                        f"Hash kopii zapasowej jest niezgodny: {relative_path}."
                    )
            elif backup_relative is not None:
                raise RuntimeError(
                    "Nowy plik nie powinien mieć kopii zapasowej."
                )

            prepared.append({
                "path": normalized,
                "target": target,
                "existed": existed,
                "expected_hash": expected_hash,
                "new_hash": new_hash,
                "backup_path": backup_path,
            })

        # Przygotowanie kopii docelowych i kopii awaryjnych przed zmianami.
        temporary_files = []
        changed = []

        try:
            for item in prepared:
                target = item["target"]

                # Snapshot zachowuje stan sprzed cofania.
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=target.parent,
                    prefix=".agent-undo-snapshot-",
                    delete=False,
                ) as temporary:
                    snapshot_path = Path(temporary.name)
                    with target.open("rb") as current:
                        shutil.copyfileobj(current, temporary)
                    temporary.flush()
                    os.fsync(temporary.fileno())

                temporary_files.append(snapshot_path)
                shutil.copystat(target, snapshot_path)

                if _hash_file(snapshot_path) != item["new_hash"]:
                    raise RuntimeError(
                        f"Nie udało się zabezpieczyć pliku {item['path']}."
                    )

                item["snapshot_path"] = snapshot_path

                if item["existed"]:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        dir=target.parent,
                        prefix=".agent-undo-restore-",
                        delete=False,
                    ) as temporary:
                        restore_path = Path(temporary.name)
                        with item["backup_path"].open("rb") as backup:
                            shutil.copyfileobj(backup, temporary)
                        temporary.flush()
                        os.fsync(temporary.fileno())

                    temporary_files.append(restore_path)
                    shutil.copystat(item["backup_path"], restore_path)

                    if _hash_file(restore_path) != item["expected_hash"]:
                        raise RuntimeError(
                            f"Nieprawidłowa zawartość kopii: {item['path']}."
                        )

                    item["restore_path"] = restore_path
                else:
                    item["restore_path"] = None

            # Ostatnia kontrola wszystkich plików przed pierwszą zmianą.
            for item in prepared:
                checked_target, _ = _batch_target(item["path"])
                if checked_target != item["target"]:
                    raise RuntimeError("Zmieniła się ścieżka docelowa.")

                if _hash_file(item["target"]) != item["new_hash"]:
                    raise RuntimeError(
                        f"Plik {item['path']} zmienił się przed cofnięciem. "
                        "Nie cofnięto żadnego pliku."
                    )

            restored = []

            try:
                for item in prepared:
                    target = item["target"]

                    if _hash_file(target) != item["new_hash"]:
                        raise RuntimeError(
                            f"Plik {item['path']} zmienił się przed cofnięciem."
                        )

                    if item["existed"]:
                        os.replace(item["restore_path"], target)
                    else:
                        target.unlink()

                    changed.append(item)
                    _fsync_directory(target.parent)
                    restored.append(item["path"])

                result_text = (
                    f"Cofnięto pakiet. Przywrócono lub usunięto "
                    f"{len(restored)} plików."
                )

                with connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    cursor = db.execute("""
                        UPDATE change_batches
                        SET status = 'undone',
                            result = ?,
                            updated_at = ?
                        WHERE id = ?
                          AND conversation_id = ?
                          AND status = 'approved'
                    """, (result_text, now(), batch_id, conversation_id))

                    if cursor.rowcount != 1:
                        db.rollback()
                        raise RuntimeError(
                            "Nie udało się zaktualizować statusu pakietu."
                        )

                    db.commit()

            except Exception as undo_error:
                rollback_errors = []

                # Przywrócenie stanu sprzed próby cofania.
                for item in reversed(changed):
                    target = item["target"]

                    try:
                        current_hash = _hash_file(target)
                        allowed_hashes = {item["new_hash"]}

                        if item["existed"]:
                            allowed_hashes.add(item["expected_hash"])
                        else:
                            allowed_hashes.add(None)

                        if current_hash not in allowed_hashes:
                            raise RuntimeError(
                                "Plik został zmieniony z zewnątrz; "
                                "nie nadpisano go."
                            )

                        if current_hash == item["new_hash"]:
                            continue

                        snapshot_path = item["snapshot_path"]

                        with tempfile.NamedTemporaryFile(
                            mode="wb",
                            dir=target.parent,
                            prefix=".agent-undo-rollback-",
                            delete=False,
                        ) as temporary:
                            rollback_path = Path(temporary.name)
                            with snapshot_path.open("rb") as snapshot:
                                shutil.copyfileobj(snapshot, temporary)
                            temporary.flush()
                            os.fsync(temporary.fileno())

                        temporary_files.append(rollback_path)
                        shutil.copystat(snapshot_path, rollback_path)

                        if _hash_file(rollback_path) != item["new_hash"]:
                            raise RuntimeError(
                                "Nieprawidłowa kopia do odtworzenia."
                            )

                        if _hash_file(target) != current_hash:
                            raise RuntimeError(
                                "Plik zmienił się podczas odtwarzania."
                            )

                        os.replace(rollback_path, target)
                        temporary_files.remove(rollback_path)
                        _fsync_directory(target.parent)

                    except Exception as rollback_error:
                        rollback_errors.append(
                            f"{item['path']}: {rollback_error}"
                        )

                if rollback_errors:
                    raise RuntimeError(
                        f"Cofanie nie powiodło się: {undo_error}. "
                        "Nie udało się w pełni odtworzyć stanu: "
                        + "; ".join(rollback_errors)
                    ) from undo_error

                raise RuntimeError(
                    f"Cofanie nie powiodło się. "
                    f"Odtworzono stan sprzed próby cofania. "
                    f"Przyczyna: {undo_error}"
                ) from undo_error

            return {
                "id": batch_id,
                "status": "undone",
                "file_count": len(restored),
                "files": restored,
                "result": result_text,
            }

        finally:
            for temporary in temporary_files:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        temporary_files = []

        try:
            for item in prepared:
                if not item["existed"]:
                    item["restore_path"] = None
                    continue

                target = item["target"]

                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=target.parent,
                    prefix=".agent-undo-",
                    delete=False,
                ) as temporary:
                    restore_path = Path(temporary.name)
                    with item["backup_path"].open("rb") as backup:
                        shutil.copyfileobj(backup, temporary)
                    temporary.flush()
                    os.fsync(temporary.fileno())

                temporary_files.append(restore_path)
                shutil.copystat(item["backup_path"], restore_path)

                if _hash_file(restore_path) != item["expected_hash"]:
                    raise RuntimeError(
                        f"Nieprawidłowa zawartość kopii: {item['path']}."
                    )

                item["restore_path"] = restore_path

            # Ostatnia kontrola wszystkich plików przed pierwszą zmianą.
            for item in prepared:
                checked_target, _ = _batch_target(item["path"])
                if checked_target != item["target"]:
                    raise RuntimeError("Zmieniła się ścieżka docelowa.")

                if _hash_file(item["target"]) != item["new_hash"]:
                    raise RuntimeError(
                        f"Plik {item['path']} zmienił się przed cofnięciem. "
                        "Nie cofnięto żadnego pliku."
                    )

            restored = []

            for item in prepared:
                target = item["target"]

                if item["existed"]:
                    os.replace(item["restore_path"], target)
                    temporary_files.remove(item["restore_path"])
                    item["restore_path"] = None
                else:
                    if _hash_file(target) != item["new_hash"]:
                        raise RuntimeError(
                            f"Plik {item['path']} zmienił się przed usunięciem."
                        )
                    target.unlink()

                _fsync_directory(target.parent)
                restored.append(item["path"])

            result_text = (
                f"Cofnięto pakiet. Przywrócono lub usunięto "
                f"{len(restored)} plików."
            )

            with connect() as db:
                db.execute("BEGIN IMMEDIATE")
                cursor = db.execute("""
                    UPDATE change_batches
                    SET status = 'undone',
                        result = ?,
                        updated_at = ?
                    WHERE id = ?
                      AND conversation_id = ?
                      AND status = 'approved'
                """, (result_text, now(), batch_id, conversation_id))

                if cursor.rowcount != 1:
                    db.rollback()
                    raise RuntimeError(
                        "Nie udało się zaktualizować statusu pakietu."
                    )

                db.commit()

            return {
                "id": batch_id,
                "status": "undone",
                "file_count": len(restored),
                "files": restored,
                "result": result_text,
            }

        finally:
            for temporary in temporary_files:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
