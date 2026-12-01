import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
import stat

from pathlib import Path
from datetime import datetime, timezone


PROJECT_ROOT = Path.home() / "browser-agent"
DB_PATH = PROJECT_ROOT / "data" / "agent.db"
MAX_CONTENT_SIZE = 1_000_000

BLOCKED_PATHS = {
    ".env",
    "data/agent.db",
    "data/terminal.log",
}

def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row

    db.execute("""
        CREATE TABLE IF NOT EXISTS file_proposals (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            path TEXT NOT NULL,
            content TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            expected_hash TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(file_proposals)").fetchall()
    }
    if "original_content" not in columns:
        db.execute(
            "ALTER TABLE file_proposals ADD COLUMN original_content TEXT"
        )

    db.commit()
    return db


def _resolve_target(relative_path):
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("Ścieżka pliku nie może być pusta.")

    path = Path(relative_path)

    if path.is_absolute() or ".." in path.parts:
        raise PermissionError("Niedozwolona ścieżka.")

    if any(part.startswith(".") for part in path.parts):
        raise PermissionError("Nie można modyfikować ukrytych plików ani katalogów.")

    normalized = path.as_posix()

    if normalized in BLOCKED_PATHS or normalized.startswith("data/backups/"):
        raise PermissionError("Ten plik jest chroniony.")

    target = (PROJECT_ROOT / path).resolve()

    if not target.is_relative_to(PROJECT_ROOT.resolve()):
        raise PermissionError("Dostęp poza katalogiem projektu jest zablokowany.")

    if target == PROJECT_ROOT.resolve():
        raise PermissionError("Nie można wskazać katalogu projektu jako pliku.")

    if not target.parent.is_dir():
        raise ValueError("Katalog docelowy nie istnieje.")

    if target.exists() and not target.is_file():
        raise ValueError("Wskazana ścieżka nie jest zwykłym plikiem.")

    return target


def _hash_file(path):
    if not path.exists():
        return None

    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()



def _read_original_content(path):
    """Odczytuje oryginalną treść pliku do podglądu zmian."""
    if not path.exists():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(
            "Nie można utworzyć podglądu diff: plik nie jest tekstem UTF-8."
        ) from error


def create_proposal(conversation_id, path, content, summary=""):
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Brak identyfikatora rozmowy.")

    if not isinstance(content, str):
        raise ValueError("Treść pliku musi być tekstem.")

    if len(content.encode("utf-8")) > MAX_CONTENT_SIZE:
        raise ValueError("Plik przekracza limit 1 MB.")

    if not isinstance(summary, str):
        raise ValueError("Opis zmiany musi być tekstem.")

    target = _resolve_target(path)
    proposal_id = str(uuid.uuid4())
    timestamp = now()
    expected_hash = _hash_file(target)
    original_content = _read_original_content(target)

    with connect() as db:
        db.execute("""
            INSERT INTO file_proposals (
                id, conversation_id, path, content, summary,
                expected_hash, original_content, status, result,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, ?)
        """, (
            proposal_id,
            conversation_id,
            Path(path).as_posix(),
            content,
            summary,
            expected_hash,
            original_content,
            timestamp,
            timestamp
        ))
        db.commit()

    return get_proposal(proposal_id)


def get_proposal(proposal_id):
    with connect() as db:
        row = db.execute(
            "SELECT * FROM file_proposals WHERE id = ?",
            (proposal_id,)
        ).fetchone()

    return dict(row) if row else None


def list_pending(conversation_id):
    with connect() as db:
        rows = db.execute("""
            SELECT id, conversation_id, path, content, summary,
                   expected_hash, original_content, status, created_at
            FROM file_proposals
            WHERE conversation_id = ? AND status = 'pending'
            ORDER BY created_at DESC
        """, (conversation_id,)).fetchall()

    return [dict(row) for row in rows]


def reject_proposal(proposal_id, conversation_id):
    with connect() as db:
        cursor = db.execute("""
            UPDATE file_proposals
            SET status = 'rejected', updated_at = ?
            WHERE id = ? AND conversation_id = ? AND status = 'pending'
        """, (now(), proposal_id, conversation_id))
        db.commit()

    if cursor.rowcount != 1:
        raise ValueError("Propozycja nie istnieje lub nie jest już oczekująca.")

    return {"id": proposal_id, "status": "rejected"}


def approve_proposal(proposal_id, conversation_id):
    proposal = get_proposal(proposal_id)

    if proposal is None:
        raise ValueError("Nie znaleziono propozycji.")

    if proposal["conversation_id"] != conversation_id:
        raise PermissionError("Propozycja należy do innej rozmowy.")

    if proposal["status"] != "pending":
        raise ValueError("Ta propozycja została już rozpatrzona.")

    target = _resolve_target(proposal["path"])
    current_hash = _hash_file(target)

    if current_hash != proposal["expected_hash"]:
        raise RuntimeError(
            "Plik zmienił się od przygotowania propozycji. "
            "Nie zapisano zmian. Przygotuj nową propozycję."
        )

    content = proposal["content"].encode("utf-8")
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=".agent-proposal-",
            delete=False
        ) as temporary:
            temp_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())

        if current_hash is not None:
            backup_dir = PROJECT_ROOT / "data" / "backups" / proposal_id
            backup_dir.mkdir(parents=True, exist_ok=True)

            backup_path = backup_dir / target.name
            shutil.copy2(target, backup_path)

            original_mode = stat.S_IMODE(target.stat().st_mode)
            os.chmod(temp_path, original_mode)

            if _hash_file(target) != proposal["expected_hash"]:
                raise RuntimeError("Plik zmienił się podczas zatwierdzania.")

            os.replace(temp_path, target)
            temp_path = None
            result = f"Zmieniono plik. Kopia zapasowa: {backup_path.relative_to(PROJECT_ROOT)}"

        else:
            os.chmod(temp_path, 0o644)

            try:
                os.link(temp_path, target)
            except FileExistsError:
                raise RuntimeError("Plik pojawił się w międzyczasie. Nie nadpisano go.")

            result = "Utworzono nowy plik."

        with connect() as db:
            cursor = db.execute("""
                UPDATE file_proposals
                SET status = 'approved', result = ?, updated_at = ?
                WHERE id = ? AND conversation_id = ? AND status = 'pending'
            """, (result, now(), proposal_id, conversation_id))
            db.commit()

        if cursor.rowcount != 1:
            raise RuntimeError("Nie udało się zaktualizować statusu propozycji.")

        return {
            "id": proposal_id,
            "status": "approved",
            "path": proposal["path"],
            "result": result
        }

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
