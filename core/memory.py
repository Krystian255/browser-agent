import json
import sqlite3
import uuid

from pathlib import Path
from datetime import datetime, timezone


DB_PATH = Path(__file__).resolve().parent.parent / "data" / "agent.db"

TASK_STATUSES = {"planned", "in_progress", "awaiting_verification", "paused", "completed", "failed"}
STEP_STATUSES = {"pending", "in_progress", "awaiting_verification", "completed", "failed", "skipped"}


def now():
    return datetime.now(timezone.utc).isoformat()


def _valid_conversation_id(conversation_id):
    return (
        isinstance(conversation_id, str)
        and bool(conversation_id.strip())
    )


def _decode_task(row):
    if row is None:
        return None

    task = dict(row)
    task["plan"] = json.loads(task["plan"])
    return task


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row

    db.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            history TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            conversation_id TEXT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            plan TEXT NOT NULL DEFAULT '[]',
            current_step INTEGER NOT NULL DEFAULT 0,
            summary TEXT NOT NULL DEFAULT '',
            approval_mode TEXT NOT NULL DEFAULT 'supervised',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    # Migracja istniejącej bazy bez usuwania danych.
    task_columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(tasks)").fetchall()
    }

    if "version" not in task_columns:
        db.execute("""
            ALTER TABLE tasks
            ADD COLUMN version INTEGER NOT NULL DEFAULT 0
        """)

    if "approval_mode" not in task_columns:
        # Keep pre-existing tasks in the old manual-review behavior.
        # New tasks receive supervised explicitly from create_task().
        db.execute("""
            ALTER TABLE tasks
            ADD COLUMN approval_mode TEXT NOT NULL DEFAULT 'manual'
        """)

    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_tasks_updated
        ON tasks(updated_at DESC)
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS task_runner_jobs (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            worker_id TEXT,
            result TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            FOREIGN KEY(task_id) REFERENCES tasks(id),
            UNIQUE(task_id, step_index)
        )
    """)

    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_task_runner_jobs_status
        ON task_runner_jobs(status, created_at)
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS task_events (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            task_version INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            event_data TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES tasks(id)
        )
    """)

    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_task_events_task
        ON task_events(task_id, conversation_id, task_version)
    """)

    # Historia zdarzeń jest niezmienna.
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS prevent_task_event_update
        BEFORE UPDATE ON task_events
        BEGIN
            SELECT RAISE(ABORT, 'Task events are immutable');
        END
    """)

    db.execute("""
        CREATE TRIGGER IF NOT EXISTS prevent_task_event_delete
        BEFORE DELETE ON task_events
        BEGIN
            SELECT RAISE(ABORT, 'Task events are immutable');
        END
    """)

    db.commit()
    return db


# HISTORIA ROZMÓW

def get_history(conversation_id):
    with connect() as db:
        row = db.execute(
            "SELECT history FROM conversations WHERE id = ?",
            (conversation_id,)
        ).fetchone()

        if row is None:
            return []

        return json.loads(row["history"])


def save_history(conversation_id, history):
    timestamp = now()
    serialized = json.dumps(history, ensure_ascii=False)

    with connect() as db:
        db.execute("""
            INSERT INTO conversations (id, history, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                history = excluded.history,
                updated_at = excluded.updated_at
        """, (conversation_id, serialized, timestamp, timestamp))

        db.commit()


def list_conversations():
    with connect() as db:
        rows = db.execute("""
            SELECT id, created_at, updated_at
            FROM conversations
            ORDER BY updated_at DESC
        """).fetchall()

        return [dict(row) for row in rows]


# PAMIĘĆ ZADAŃ

def create_task(
    title, description="", conversation_id=None, plan=None,
    approval_mode="supervised"
):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Tytuł zadania nie może być pusty.")

    if not isinstance(description, str):
        raise ValueError("Opis zadania musi być tekstem.")

    if not _valid_conversation_id(conversation_id):
        raise ValueError("Brak prawidłowego identyfikatora rozmowy.")

    if plan is None:
        plan = []

    if not isinstance(plan, list):
        raise ValueError("Plan musi być listą kroków.")

    for step in plan:
        if not isinstance(step, dict):
            raise ValueError("Każdy krok planu musi być obiektem.")

        if step.get("status", "pending") not in STEP_STATUSES:
            raise ValueError("Nieprawidłowy status kroku.")

    if (
        not isinstance(approval_mode, str)
        or approval_mode not in {"manual", "supervised", "autonomous"}
    ):
        raise ValueError("Nieprawidłowy tryb zatwierdzania zadania.")

    timestamp = now()
    task_id = str(uuid.uuid4())

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        db.execute("""
            INSERT INTO tasks (
                id, conversation_id, title, description,
                status, plan, current_step, summary, approval_mode,
                created_at, updated_at, version
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """, (
            task_id,
            conversation_id,
            title.strip(),
            description,
            "planned",
            json.dumps(plan, ensure_ascii=False),
            0,
            "",
            approval_mode,
            timestamp,
            timestamp
        ))

        db.execute("""
            INSERT INTO task_events (
                id, task_id, conversation_id, task_version,
                event_type, event_data, created_at
            )
            VALUES (?, ?, ?, 0, ?, ?, ?)
        """, (
            str(uuid.uuid4()),
            task_id,
            conversation_id,
            "task_created",
            json.dumps({
                "title": title.strip(),
                "plan_steps": len(plan),
                "approval_mode": approval_mode
            }, ensure_ascii=False),
            timestamp
        ))

        db.commit()

    return get_task(task_id, conversation_id)


def get_task(task_id, conversation_id=None):
    if not _valid_conversation_id(conversation_id):
        return None

    with connect() as db:
        row = db.execute("""
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
        """, (task_id, conversation_id)).fetchone()

        return _decode_task(row)


def update_task(task_id, summary=None, conversation_id=None):
    """
    Aktualizuje wyłącznie podsumowanie.
    Nie pozwala zmieniać statusu, planu ani numeru etapu.
    """
    if not _valid_conversation_id(conversation_id):
        raise ValueError("Nie znaleziono zadania.")

    if not isinstance(summary, str):
        raise ValueError("Podsumowanie musi być tekstem.")

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        cursor = db.execute("""
            UPDATE tasks
            SET summary = ?, updated_at = ?
            WHERE id = ? AND conversation_id = ?
        """, (summary, now(), task_id, conversation_id))

        if cursor.rowcount != 1:
            raise ValueError("Nie znaleziono zadania.")

        row = db.execute("""
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
        """, (task_id, conversation_id)).fetchone()

        db.commit()
        return _decode_task(row)


def transition_task(
    task_id,
    conversation_id,
    expected_version,
    status,
    plan,
    current_step,
    summary,
    event_type,
    event_data
):
    """
    Atomowa zmiana cyklu życia zadania:
    - kontrola wersji,
    - aktualizacja zadania,
    - zapis niezmiennego zdarzenia.
    Wszystko w jednej transakcji SQLite.
    """
    if not _valid_conversation_id(conversation_id):
        raise ValueError("Nie znaleziono zadania.")

    if (
        isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
        or expected_version < 0
    ):
        raise ValueError("Nieprawidłowa wersja zadania.")

    if status not in TASK_STATUSES:
        raise ValueError("Nieprawidłowy status zadania.")

    if not isinstance(plan, list):
        raise ValueError("Plan musi być listą kroków.")

    for step in plan:
        if not isinstance(step, dict):
            raise ValueError("Każdy krok planu musi być obiektem.")

        if step.get("status", "pending") not in STEP_STATUSES:
            raise ValueError("Nieprawidłowy status kroku.")

    if (
        isinstance(current_step, bool)
        or not isinstance(current_step, int)
        or current_step < 0
    ):
        raise ValueError("Nieprawidłowy numer aktualnego kroku.")

    if not isinstance(summary, str):
        raise ValueError("Podsumowanie musi być tekstem.")

    if not isinstance(event_type, str) or not event_type.strip():
        raise ValueError("Typ zdarzenia nie może być pusty.")

    if not isinstance(event_data, dict):
        raise ValueError("Dane zdarzenia muszą być obiektem.")

    timestamp = now()
    new_version = expected_version + 1

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        cursor = db.execute("""
            UPDATE tasks
            SET status = ?,
                plan = ?,
                current_step = ?,
                summary = ?,
                version = version + 1,
                updated_at = ?
            WHERE id = ?
              AND conversation_id = ?
              AND version = ?
        """, (
            status,
            json.dumps(plan, ensure_ascii=False),
            current_step,
            summary,
            timestamp,
            task_id,
            conversation_id,
            expected_version
        ))

        if cursor.rowcount != 1:
            exists = db.execute("""
                SELECT version
                FROM tasks
                WHERE id = ? AND conversation_id = ?
            """, (task_id, conversation_id)).fetchone()

            if exists is None:
                raise ValueError("Nie znaleziono zadania.")

            raise ValueError(
                "Wersja zadania jest nieaktualna. "
                "Zadanie zostało zmienione przez inny proces. "
                "Odczytaj jego aktualny stan przed kontynuacją."
            )

        db.execute("""
            INSERT INTO task_events (
                id, task_id, conversation_id, task_version,
                event_type, event_data, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            str(uuid.uuid4()),
            task_id,
            conversation_id,
            new_version,
            event_type.strip(),
            json.dumps(event_data, ensure_ascii=False),
            timestamp
        ))

        row = db.execute("""
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
        """, (task_id, conversation_id)).fetchone()

        db.commit()
        return _decode_task(row)


def list_task_events(task_id, conversation_id=None):
    if not _valid_conversation_id(conversation_id):
        return []

    with connect() as db:
        rows = db.execute("""
            SELECT id, task_id, conversation_id, task_version,
                   event_type, event_data, created_at
            FROM task_events
            WHERE task_id = ? AND conversation_id = ?
            ORDER BY task_version ASC, created_at ASC
        """, (task_id, conversation_id)).fetchall()

        events = []

        for row in rows:
            event = dict(row)
            event["event_data"] = json.loads(event["event_data"])
            events.append(event)

        return events


def list_tasks(status=None, conversation_id=None):
    if not _valid_conversation_id(conversation_id):
        return []

    if status is not None and status not in TASK_STATUSES:
        raise ValueError("Nieprawidłowy status zadania.")

    query = """
        SELECT *
        FROM tasks
        WHERE conversation_id = ?
    """
    parameters = [conversation_id]

    if status is not None:
        query += " AND status = ?"
        parameters.append(status)

    query += " ORDER BY updated_at DESC"

    with connect() as db:
        rows = db.execute(query, parameters).fetchall()
        return [_decode_task(row) for row in rows]
