import json
import uuid

from core import memory


BROWSER_STEP_SEMANTIC_ACTION_TOOLS = {
    "browser_click_by_name",
    "browser_fill_by_label",
    "browser_select_by_label",
    "browser_set_checkable_by_label",
}

BROWSER_STEP_CORE_TOOLS = {
    "browser_observe",
    "browser_read",
    "browser_inspect",
    "browser_accessibility",
    "browser_links",
    "browser_tabs",
}

TASK_STEP_CONTROL_TOOLS = {
    "task_get",
    "task_submit_verification",
    "task_fail_step",
}


def _allowed_tools_for_step(step, all_tools):
    """Keep browser-step model context small while retaining explicit capabilities."""
    if not isinstance(step, dict):
        return set(all_tools)

    description = " ".join(
        str(step.get(key, "")) for key in ("title", "description")
    ).lower()
    browser_names = {name for name in all_tools if name.startswith("browser_")}
    explicitly_named = {
        name for name in browser_names
        if name.lower() in description
    }
    browser_intent = (
        bool(explicitly_named)
        or any(term in description for term in (
            "przeglądark", "stron", "kart", "witryn", "browser",
            "wikipedia", "formularz", "pole wyszukiwania",
        ))
    )
    if not browser_intent:
        return set(all_tools)

    selected = (
        BROWSER_STEP_CORE_TOOLS
        | BROWSER_STEP_SEMANTIC_ACTION_TOOLS
        | explicitly_named
        | TASK_STEP_CONTROL_TOOLS
    )
    return selected & set(all_tools)


JOB_STATUSES = {
    "queued",
    "running",
    "completed",
    "failed",
    "needs_review",
}


def _validate_id(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Nieprawidłowy {label}.")
    return value.strip()


def _decode_job(row):
    if row is None:
        return None
    job = dict(row)
    job["result"] = json.loads(job["result"])
    return job


def get_job(job_id, conversation_id):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    with memory.connect() as db:
        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE id = ? AND conversation_id = ?
            """,
            (job_id, conversation_id),
        ).fetchone()
        return _decode_job(row)


def enqueue_job(task_id, step_index, conversation_id):
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or step_index < 0
    ):
        raise ValueError("Nieprawidłowy numer etapu.")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        task_row = db.execute(
            """
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
            """,
            (task_id, conversation_id),
        ).fetchone()

        if task_row is None:
            raise ValueError("Nie znaleziono zadania.")

        task = dict(task_row)
        plan = json.loads(task["plan"])

        if step_index >= len(plan):
            raise ValueError("Etap nie istnieje.")

        if step_index != task["current_step"]:
            raise ValueError("Można uruchomić wyłącznie bieżący etap.")

        if task["status"] not in {"planned", "in_progress"}:
            raise ValueError("Zadanie nie jest gotowe do uruchomienia.")

        if plan[step_index].get("status", "pending") != "pending":
            raise ValueError("Etap nie ma statusu pending.")

        existing = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND step_index = ?
            """,
            (task_id, step_index),
        ).fetchone()

        if existing is not None:
            job = _decode_job(existing)
            if job["status"] == "queued":
                return job
            raise ValueError(
                "Dla tego etapu istnieje już zlecenie "
                f"ze statusem: {job['status']}. "
                "Ponowienie wymaga osobnej, jawnej decyzji."
            )

        timestamp = memory.now()
        job_id = str(uuid.uuid4())

        db.execute(
            """
            INSERT INTO task_runner_jobs (
                id, task_id, conversation_id, step_index,
                status, attempts, result, error,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'queued', 0, '{}', '', ?, ?)
            """,
            (
                job_id,
                task_id,
                conversation_id,
                step_index,
                timestamp,
                timestamp,
            ),
        )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()

        db.commit()
        return _decode_job(row)



def requeue_authorized_job(task_id, step_index, conversation_id):
    """Ponownie kolejkuje etap wyłącznie po jawnej autoryzacji w audycie."""
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or step_index < 0
    ):
        raise ValueError("Nieprawidłowy numer etapu.")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        task_row = db.execute(
            """
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
            """,
            (task_id, conversation_id),
        ).fetchone()

        if task_row is None:
            raise ValueError("Nie znaleziono zadania.")

        task = dict(task_row)
        plan = json.loads(task["plan"])

        if task["status"] != "paused":
            raise ValueError("Ponowienie wymaga wstrzymanego zadania.")

        if task["current_step"] != step_index:
            raise ValueError("Można ponowić wyłącznie bieżący etap.")

        if step_index >= len(plan):
            raise ValueError("Etap nie istnieje.")

        if plan[step_index].get("status", "pending") != "pending":
            raise ValueError("Etap nie ma statusu pending.")

        event_row = db.execute(
            """
            SELECT event_type, event_data
            FROM task_events
            WHERE task_id = ? AND conversation_id = ?
            ORDER BY task_version DESC, created_at DESC
            LIMIT 1
            """,
            (task_id, conversation_id),
        ).fetchone()

        if event_row is None or event_row["event_type"] != "step_retry_authorized":
            raise ValueError("Brak aktualnej autoryzacji ponowienia w audycie.")

        event_data = json.loads(event_row["event_data"])

        if (
            event_data.get("step_index") != step_index
            or event_data.get("decision") != "authorize_retry"
            or event_data.get("source") != "dashboard_ui"
        ):
            raise ValueError("Autoryzacja nie dotyczy tego etapu.")

        existing = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ? AND step_index = ?
            """,
            (task_id, conversation_id, step_index),
        ).fetchone()

        timestamp = memory.now()

        if existing is None:
            job_id = str(uuid.uuid4())
            db.execute(
                """
                INSERT INTO task_runner_jobs (
                    id, task_id, conversation_id, step_index,
                    status, attempts, result, error,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'queued', 0, '{}', '', ?, ?)
                """,
                (
                    job_id, task_id, conversation_id,
                    step_index, timestamp, timestamp,
                ),
            )
        else:
            job = _decode_job(existing)

            if job["status"] == "queued":
                db.commit()
                return job

            if job["status"] == "running":
                raise ValueError("Etap jest już wykonywany przez workera.")

            db.execute(
                """
                UPDATE task_runner_jobs
                SET status = 'queued',
                    worker_id = NULL,
                    result = '{}',
                    error = '',
                    started_at = NULL,
                    finished_at = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (timestamp, job["id"]),
            )

        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ? AND step_index = ?
            """,
            (task_id, conversation_id, step_index),
        ).fetchone()

        db.commit()
        return _decode_job(row)


def claim_next_job(worker_id):
    worker_id = _validate_id(worker_id, "identyfikator workera")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        rows = db.execute(
            """
            SELECT
                j.id,
                j.task_id,
                j.conversation_id,
                j.step_index,
                t.status AS task_status,
                t.current_step,
                t.plan
            FROM task_runner_jobs AS j
            LEFT JOIN tasks AS t
                ON t.id = j.task_id
               AND t.conversation_id = j.conversation_id
            WHERE j.status = 'queued'
            ORDER BY j.created_at ASC, j.id ASC
            """
        ).fetchall()

        selected = None

        for row in rows:
            if row["task_status"] not in {"planned", "in_progress", "paused"}:
                continue
            if row["task_status"] == "paused":
                authorization = db.execute(
                    """
                    SELECT event_type, event_data
                    FROM task_events
                    WHERE task_id = ? AND conversation_id = ?
                    ORDER BY task_version DESC, created_at DESC
                    LIMIT 1
                    """,
                    (row["task_id"], row["conversation_id"]),
                ).fetchone()
                if authorization is None or authorization["event_type"] != "step_retry_authorized":
                    continue
                try:
                    authorization_data = json.loads(authorization["event_data"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if (
                    authorization_data.get("step_index") != row["step_index"]
                    or authorization_data.get("decision") != "authorize_retry"
                    or authorization_data.get("source") != "dashboard_ui"
                ):
                    continue

            if row["current_step"] != row["step_index"]:
                continue

            try:
                plan = json.loads(row["plan"])
            except (TypeError, json.JSONDecodeError):
                continue

            if row["step_index"] >= len(plan):
                continue

            if plan[row["step_index"]].get("status", "pending") != "pending":
                continue

            selected = row
            break

        if selected is None:
            db.commit()
            return None

        timestamp = memory.now()
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'running',
                worker_id = ?,
                attempts = attempts + 1,
                started_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'queued'
            """,
            (worker_id, timestamp, timestamp, selected["id"]),
        )

        if cursor.rowcount != 1:
            db.commit()
            return None

        claimed = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (selected["id"],),
        ).fetchone()

        db.commit()
        return _decode_job(claimed)


def complete_job(job_id, worker_id, result):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(result, dict):
        raise ValueError("Wynik musi być obiektem.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'completed',
                result = ?,
                error = '',
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (
                json.dumps(result, ensure_ascii=False),
                timestamp,
                timestamp,
                job_id,
                worker_id,
            ),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można zakończyć zlecenia: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def fail_job(job_id, worker_id, error):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(error, str) or not error.strip():
        raise ValueError("Opis błędu nie może być pusty.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'failed',
                error = ?,
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (error.strip()[:5000], timestamp, timestamp, job_id, worker_id),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można oznaczyć zlecenia jako nieudanego: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def recover_interrupted_jobs():
    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            """
            SELECT id
            FROM task_runner_jobs
            WHERE status = 'running'
            """
        ).fetchall()

        if rows:
            db.execute(
                """
                UPDATE task_runner_jobs
                SET status = 'needs_review',
                    error = 'Proces został przerwany. Wymagana ręczna weryfikacja.',
                    updated_at = ?,
                    finished_at = ?
                WHERE status = 'running'
                """,
                (timestamp, timestamp),
            )

        db.commit()
        return [row["id"] for row in rows]



def mark_job_needs_review(job_id, worker_id, error, result=None):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(error, str) or not error.strip():
        raise ValueError("Opis przyczyny nie może być pusty.")

    if result is None:
        result = {}
    if not isinstance(result, dict):
        raise ValueError("Wynik musi być obiektem.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'needs_review',
                error = ?,
                result = ?,
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (
                error.strip()[:5000],
                json.dumps(result, ensure_ascii=False, default=str),
                timestamp,
                timestamp,
                job_id,
                worker_id,
            ),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można skierować zlecenia do weryfikacji: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def _build_task_step_instruction():
    return (
        "Wykonaj dokładnie jeden wskazany etap zadania. "
        "Najpierw odczytaj zadanie przez task_get i porównaj je z kontekstem. "
        "Przeczytaj opis celu całego zadania i opis bieżącego etapu. "
        "Wykonaj konkretne czynności opisane w etapie, używając odpowiednich narzędzi. "
        "Zbieraj rzeczywiste wyniki i dowody. Samo task_get ani odczyt pliku "
        "nie oznacza wykonania etapu. "
        "Nie rozszerzaj zakresu i nie powtarzaj bez powodu tych samych operacji. "
        "Jeśli etap wymaga konkretnej sekcji, pola, elementu lub wyniku, którego "
        "nie ma w źródle, nie uznawaj tego automatycznie za błąd. Sprawdź, czy cel "
        "etapu można osiągnąć na podstawie najbliższej merytorycznej części tego "
        "samego źródła i w granicach opisu zadania. "
        "Jeśli użyjesz takiej alternatywy, wyraźnie wskaż, czego nie było, z jakiej "
        "części źródła skorzystałeś i jakie ograniczenie to powoduje. "
        "Jeśli źródło nie uzasadnia wymaganej liczby faktów, podaj tylko fakty "
        "potwierdzone — nie dopisuj domysłów, nie powielaj informacji i nie "
        "uzupełniaj liczby na siłę. Nie korzystaj z zewnętrznych źródeł, chyba że "
        "użytkownik lub opis celu wyraźnie na to pozwala. "
        "Użyj task_fail_step dopiero wtedy, gdy po sprawdzeniu bezpiecznej, "
        "merytorycznie równoważnej alternatywy nie da się wykonać etapu. "
        "Po wykonaniu zgłoś etap przez task_submit_verification, podając konkretne "
        "podsumowanie, metodę weryfikacji i dowody z wyników narzędzi. "
        "Nie zatwierdzaj samodzielnie etapu ani nie rozpoczynaj kolejnego."
    )


def process_next_job(worker_id):
    """Wykonuje dokładnie jeden etap kolejki; nie ponawia niepewnych operacji."""
    import logging

    from core import task_manager
    from core.agent import AGENT_EXECUTION_LOCK, run_agent
    from core.tools import TOOLS

    job = claim_next_job(worker_id)
    if job is None:
        return None

    job_id = job["id"]
    task_id = job["task_id"]
    step_index = job["step_index"]
    conversation_id = job["conversation_id"]

    result = None

    try:
        with AGENT_EXECUTION_LOCK:
            task_manager.start_step(
                task_id,
                step_index,
                conversation_id=conversation_id,
            )

            task = task_manager.get_task(
                task_id,
                conversation_id=conversation_id,
            )

            step = task["plan"][step_index]

            task_context = {
                "task_id": task_id,
                "task_title": task.get("title", ""),
                "task_description": task.get("description", ""),
                "step_index": step_index,
                "step_count": len(task.get("plan", [])),
                "title": step["title"],
                "description": step.get("description", ""),
            }

            forbidden_task_tools = {
                "task_create",
                "task_update",
                "task_list",
                "task_start_step",
                "task_resume",
                "task_events",
            }

            allowed_tools = (
                _allowed_tools_for_step(step, set(TOOLS))
                - forbidden_task_tools
            )

            instruction = _build_task_step_instruction()

            result = run_agent(
                user_input=instruction,
                history=[],
                conversation_id=conversation_id,
                execution_mode="task_step",
                task_context=task_context,
                allowed_tool_names=allowed_tools,
            )

            if not isinstance(result, dict):
                raise RuntimeError("Agent zwrócił nieprawidłowy wynik.")

            verification_calls = [
                item for item in result.get("tools", [])
                if item.get("name") == "task_submit_verification"
                and item.get("success") is True
            ]

            fresh_task = task_manager.get_task(
                task_id,
                conversation_id=conversation_id,
            )

            fresh_step = fresh_task["plan"][step_index]
            verification = fresh_step.get("verification")

            verified_state = (
                fresh_task["status"] == "awaiting_verification"
                and fresh_task["current_step"] == step_index
                and fresh_step.get("status") == "awaiting_verification"
                and isinstance(verification, dict)
                and all(
                    isinstance(verification.get(key), str)
                    and verification[key].strip()
                    for key in ("summary", "method", "evidence")
                )
            )

            if not verification_calls or not verified_state:
                raise RuntimeError(
                    "Agent nie doprowadził etapu do prawidłowego stanu "
                    "oczekującego na weryfikację."
                )

            return complete_job(
                job_id,
                worker_id,
                {
                    "answer": result.get("answer", ""),
                    "verification": verification,
                    "agent_success": bool(result.get("success")),
                    "tools": result.get("tools", []),
                },
            )

    except Exception as error:
        logging.exception("Błąd wykonywania zadania Runnera: %s", job_id)

        try:
            return mark_job_needs_review(
                job_id,
                worker_id,
                str(error),
                result={
                    "task_id": task_id,
                    "step_index": step_index,
                    "error_type": type(error).__name__,
                    "agent_success": (
                        bool(result.get("success"))
                        if isinstance(result, dict) else None
                    ),
                    "tool_calls": [
                        {
                            "name": item.get("name"),
                            "success": item.get("success"),
                            "error": item.get("error"),
                        }
                        for item in (
                            result.get("tools", [])
                            if isinstance(result, dict) else []
                        )
                        if isinstance(item, dict)
                    ],
                    "verification_call_succeeded": any(
                        item.get("name") == "task_submit_verification"
                        and item.get("success") is True
                        for item in (
                            result.get("tools", [])
                            if isinstance(result, dict) else []
                        )
                        if isinstance(item, dict)
                    ),
                },
            )
        except Exception:
            logging.exception(
                "Nie udało się oznaczyć zlecenia needs_review: %s",
                job_id,
            )
            raise


def get_job_for_task(task_id, conversation_id):
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(
        conversation_id, "identyfikator rozmowy"
    )

    with memory.connect() as db:
        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ?
            ORDER BY updated_at DESC, created_at DESC
            LIMIT 1
            """,
            (task_id, conversation_id),
        ).fetchone()

        return _decode_job(row)
    "browser_observe",
    "browser_read",
    "browser_inspect",
    "browser_accessibility",
    "browser_links",
    "browser_tabs",
}

TASK_STEP_CONTROL_TOOLS = {
    "task_get",
    "task_submit_verification",
    "task_fail_step",
}


def _allowed_tools_for_step(step, all_tools):
    """Keep browser-step model context small while retaining explicit capabilities."""
    if not isinstance(step, dict):
        return set(all_tools)

    description = " ".join(
        str(step.get(key, "")) for key in ("title", "description")
    ).lower()
    browser_names = {name for name in all_tools if name.startswith("browser_")}
    explicitly_named = {
        name for name in browser_names
        if name.lower() in description
    }
    browser_intent = (
        bool(explicitly_named)
        or any(term in description for term in (
            "przeglądark", "stron", "kart", "witryn", "browser",
            "wikipedia", "formularz", "pole wyszukiwania",
        ))
    )
    if not browser_intent:
        return set(all_tools)

    selected = (
        BROWSER_STEP_CORE_TOOLS
        | explicitly_named
        | TASK_STEP_CONTROL_TOOLS
    )
    return selected & set(all_tools)


JOB_STATUSES = {
    "queued",
    "running",
    "completed",
    "failed",
    "needs_review",
}


def _validate_id(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Nieprawidłowy {label}.")
    return value.strip()


def _decode_job(row):
    if row is None:
        return None
    job = dict(row)
    job["result"] = json.loads(job["result"])
    return job


def get_job(job_id, conversation_id):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    with memory.connect() as db:
        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE id = ? AND conversation_id = ?
            """,
            (job_id, conversation_id),
        ).fetchone()
        return _decode_job(row)


def enqueue_job(task_id, step_index, conversation_id):
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or step_index < 0
    ):
        raise ValueError("Nieprawidłowy numer etapu.")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        task_row = db.execute(
            """
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
            """,
            (task_id, conversation_id),
        ).fetchone()

        if task_row is None:
            raise ValueError("Nie znaleziono zadania.")

        task = dict(task_row)
        plan = json.loads(task["plan"])

        if step_index >= len(plan):
            raise ValueError("Etap nie istnieje.")

        if step_index != task["current_step"]:
            raise ValueError("Można uruchomić wyłącznie bieżący etap.")

        if task["status"] not in {"planned", "in_progress"}:
            raise ValueError("Zadanie nie jest gotowe do uruchomienia.")

        if plan[step_index].get("status", "pending") != "pending":
            raise ValueError("Etap nie ma statusu pending.")

        existing = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND step_index = ?
            """,
            (task_id, step_index),
        ).fetchone()

        if existing is not None:
            job = _decode_job(existing)
            if job["status"] == "queued":
                return job
            raise ValueError(
                "Dla tego etapu istnieje już zlecenie "
                f"ze statusem: {job['status']}. "
                "Ponowienie wymaga osobnej, jawnej decyzji."
            )

        timestamp = memory.now()
        job_id = str(uuid.uuid4())

        db.execute(
            """
            INSERT INTO task_runner_jobs (
                id, task_id, conversation_id, step_index,
                status, attempts, result, error,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'queued', 0, '{}', '', ?, ?)
            """,
            (
                job_id,
                task_id,
                conversation_id,
                step_index,
                timestamp,
                timestamp,
            ),
        )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()

        db.commit()
        return _decode_job(row)



def requeue_authorized_job(task_id, step_index, conversation_id):
    """Ponownie kolejkuje etap wyłącznie po jawnej autoryzacji w audycie."""
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(conversation_id, "identyfikator rozmowy")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or step_index < 0
    ):
        raise ValueError("Nieprawidłowy numer etapu.")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        task_row = db.execute(
            """
            SELECT *
            FROM tasks
            WHERE id = ? AND conversation_id = ?
            """,
            (task_id, conversation_id),
        ).fetchone()

        if task_row is None:
            raise ValueError("Nie znaleziono zadania.")

        task = dict(task_row)
        plan = json.loads(task["plan"])

        if task["status"] != "paused":
            raise ValueError("Ponowienie wymaga wstrzymanego zadania.")

        if task["current_step"] != step_index:
            raise ValueError("Można ponowić wyłącznie bieżący etap.")

        if step_index >= len(plan):
            raise ValueError("Etap nie istnieje.")

        if plan[step_index].get("status", "pending") != "pending":
            raise ValueError("Etap nie ma statusu pending.")

        event_row = db.execute(
            """
            SELECT event_type, event_data
            FROM task_events
            WHERE task_id = ? AND conversation_id = ?
            ORDER BY task_version DESC, created_at DESC
            LIMIT 1
            """,
            (task_id, conversation_id),
        ).fetchone()

        if event_row is None or event_row["event_type"] != "step_retry_authorized":
            raise ValueError("Brak aktualnej autoryzacji ponowienia w audycie.")

        event_data = json.loads(event_row["event_data"])

        if (
            event_data.get("step_index") != step_index
            or event_data.get("decision") != "authorize_retry"
            or event_data.get("source") != "dashboard_ui"
        ):
            raise ValueError("Autoryzacja nie dotyczy tego etapu.")

        existing = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ? AND step_index = ?
            """,
            (task_id, conversation_id, step_index),
        ).fetchone()

        timestamp = memory.now()

        if existing is None:
            job_id = str(uuid.uuid4())
            db.execute(
                """
                INSERT INTO task_runner_jobs (
                    id, task_id, conversation_id, step_index,
                    status, attempts, result, error,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'queued', 0, '{}', '', ?, ?)
                """,
                (
                    job_id, task_id, conversation_id,
                    step_index, timestamp, timestamp,
                ),
            )
        else:
            job = _decode_job(existing)

            if job["status"] == "queued":
                db.commit()
                return job

            if job["status"] == "running":
                raise ValueError("Etap jest już wykonywany przez workera.")

            db.execute(
                """
                UPDATE task_runner_jobs
                SET status = 'queued',
                    worker_id = NULL,
                    result = '{}',
                    error = '',
                    started_at = NULL,
                    finished_at = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (timestamp, job["id"]),
            )

        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ? AND step_index = ?
            """,
            (task_id, conversation_id, step_index),
        ).fetchone()

        db.commit()
        return _decode_job(row)


def claim_next_job(worker_id):
    worker_id = _validate_id(worker_id, "identyfikator workera")

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")

        rows = db.execute(
            """
            SELECT
                j.id,
                j.task_id,
                j.conversation_id,
                j.step_index,
                t.status AS task_status,
                t.current_step,
                t.plan
            FROM task_runner_jobs AS j
            LEFT JOIN tasks AS t
                ON t.id = j.task_id
               AND t.conversation_id = j.conversation_id
            WHERE j.status = 'queued'
            ORDER BY j.created_at ASC, j.id ASC
            """
        ).fetchall()

        selected = None

        for row in rows:
            if row["task_status"] not in {"planned", "in_progress", "paused"}:
                continue
            if row["task_status"] == "paused":
                authorization = db.execute(
                    """
                    SELECT event_type, event_data
                    FROM task_events
                    WHERE task_id = ? AND conversation_id = ?
                    ORDER BY task_version DESC, created_at DESC
                    LIMIT 1
                    """,
                    (row["task_id"], row["conversation_id"]),
                ).fetchone()
                if authorization is None or authorization["event_type"] != "step_retry_authorized":
                    continue
                try:
                    authorization_data = json.loads(authorization["event_data"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if (
                    authorization_data.get("step_index") != row["step_index"]
                    or authorization_data.get("decision") != "authorize_retry"
                    or authorization_data.get("source") != "dashboard_ui"
                ):
                    continue

            if row["current_step"] != row["step_index"]:
                continue

            try:
                plan = json.loads(row["plan"])
            except (TypeError, json.JSONDecodeError):
                continue

            if row["step_index"] >= len(plan):
                continue

            if plan[row["step_index"]].get("status", "pending") != "pending":
                continue

            selected = row
            break

        if selected is None:
            db.commit()
            return None

        timestamp = memory.now()
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'running',
                worker_id = ?,
                attempts = attempts + 1,
                started_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'queued'
            """,
            (worker_id, timestamp, timestamp, selected["id"]),
        )

        if cursor.rowcount != 1:
            db.commit()
            return None

        claimed = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (selected["id"],),
        ).fetchone()

        db.commit()
        return _decode_job(claimed)


def complete_job(job_id, worker_id, result):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(result, dict):
        raise ValueError("Wynik musi być obiektem.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'completed',
                result = ?,
                error = '',
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (
                json.dumps(result, ensure_ascii=False),
                timestamp,
                timestamp,
                job_id,
                worker_id,
            ),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można zakończyć zlecenia: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def fail_job(job_id, worker_id, error):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(error, str) or not error.strip():
        raise ValueError("Opis błędu nie może być pusty.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'failed',
                error = ?,
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (error.strip()[:5000], timestamp, timestamp, job_id, worker_id),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można oznaczyć zlecenia jako nieudanego: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def recover_interrupted_jobs():
    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            """
            SELECT id
            FROM task_runner_jobs
            WHERE status = 'running'
            """
        ).fetchall()

        if rows:
            db.execute(
                """
                UPDATE task_runner_jobs
                SET status = 'needs_review',
                    error = 'Proces został przerwany. Wymagana ręczna weryfikacja.',
                    updated_at = ?,
                    finished_at = ?
                WHERE status = 'running'
                """,
                (timestamp, timestamp),
            )

        db.commit()
        return [row["id"] for row in rows]



def mark_job_needs_review(job_id, worker_id, error, result=None):
    job_id = _validate_id(job_id, "identyfikator zlecenia")
    worker_id = _validate_id(worker_id, "identyfikator workera")

    if not isinstance(error, str) or not error.strip():
        raise ValueError("Opis przyczyny nie może być pusty.")

    if result is None:
        result = {}
    if not isinstance(result, dict):
        raise ValueError("Wynik musi być obiektem.")

    timestamp = memory.now()

    with memory.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE task_runner_jobs
            SET status = 'needs_review',
                error = ?,
                result = ?,
                updated_at = ?,
                finished_at = ?
            WHERE id = ?
              AND worker_id = ?
              AND status = 'running'
            """,
            (
                error.strip()[:5000],
                json.dumps(result, ensure_ascii=False, default=str),
                timestamp,
                timestamp,
                job_id,
                worker_id,
            ),
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Nie można skierować zlecenia do weryfikacji: "
                "nie jest aktywne dla tego workera."
            )

        row = db.execute(
            "SELECT * FROM task_runner_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        db.commit()
        return _decode_job(row)


def _build_task_step_instruction():
    return (
        "Wykonaj dokładnie jeden wskazany etap zadania. "
        "Najpierw odczytaj zadanie przez task_get i porównaj je z kontekstem. "
        "Przeczytaj opis celu całego zadania i opis bieżącego etapu. "
        "Wykonaj konkretne czynności opisane w etapie, używając odpowiednich narzędzi. "
        "Zbieraj rzeczywiste wyniki i dowody. Samo task_get ani odczyt pliku "
        "nie oznacza wykonania etapu. "
        "Nie rozszerzaj zakresu i nie powtarzaj bez powodu tych samych operacji. "
        "Jeśli etap wymaga konkretnej sekcji, pola, elementu lub wyniku, którego "
        "nie ma w źródle, nie uznawaj tego automatycznie za błąd. Sprawdź, czy cel "
        "etapu można osiągnąć na podstawie najbliższej merytorycznej części tego "
        "samego źródła i w granicach opisu zadania. "
        "Jeśli użyjesz takiej alternatywy, wyraźnie wskaż, czego nie było, z jakiej "
        "części źródła skorzystałeś i jakie ograniczenie to powoduje. "
        "Jeśli źródło nie uzasadnia wymaganej liczby faktów, podaj tylko fakty "
        "potwierdzone — nie dopisuj domysłów, nie powielaj informacji i nie "
        "uzupełniaj liczby na siłę. Nie korzystaj z zewnętrznych źródeł, chyba że "
        "użytkownik lub opis celu wyraźnie na to pozwala. "
        "Użyj task_fail_step dopiero wtedy, gdy po sprawdzeniu bezpiecznej, "
        "merytorycznie równoważnej alternatywy nie da się wykonać etapu. "
        "Po wykonaniu zgłoś etap przez task_submit_verification, podając konkretne "
        "podsumowanie, metodę weryfikacji i dowody z wyników narzędzi. "
        "Nie zatwierdzaj samodzielnie etapu ani nie rozpoczynaj kolejnego."
    )


def process_next_job(worker_id):
    """Wykonuje dokładnie jeden etap kolejki; nie ponawia niepewnych operacji."""
    import logging

    from core import task_manager
    from core.agent import AGENT_EXECUTION_LOCK, run_agent
    from core.tools import TOOLS

    job = claim_next_job(worker_id)
    if job is None:
        return None

    job_id = job["id"]
    task_id = job["task_id"]
    step_index = job["step_index"]
    conversation_id = job["conversation_id"]

    result = None

    try:
        with AGENT_EXECUTION_LOCK:
            task_manager.start_step(
                task_id,
                step_index,
                conversation_id=conversation_id,
            )

            task = task_manager.get_task(
                task_id,
                conversation_id=conversation_id,
            )

            step = task["plan"][step_index]

            task_context = {
                "task_id": task_id,
                "task_title": task.get("title", ""),
                "task_description": task.get("description", ""),
                "step_index": step_index,
                "step_count": len(task.get("plan", [])),
                "title": step["title"],
                "description": step.get("description", ""),
            }

            forbidden_task_tools = {
                "task_create",
                "task_update",
                "task_list",
                "task_start_step",
                "task_resume",
                "task_events",
            }

            allowed_tools = (
                _allowed_tools_for_step(step, set(TOOLS))
                - forbidden_task_tools
            )

            instruction = _build_task_step_instruction()

            result = run_agent(
                user_input=instruction,
                history=[],
                conversation_id=conversation_id,
                execution_mode="task_step",
                task_context=task_context,
                allowed_tool_names=allowed_tools,
            )

            if not isinstance(result, dict):
                raise RuntimeError("Agent zwrócił nieprawidłowy wynik.")

            verification_calls = [
                item for item in result.get("tools", [])
                if item.get("name") == "task_submit_verification"
                and item.get("success") is True
            ]

            fresh_task = task_manager.get_task(
                task_id,
                conversation_id=conversation_id,
            )

            fresh_step = fresh_task["plan"][step_index]
            verification = fresh_step.get("verification")

            verified_state = (
                fresh_task["status"] == "awaiting_verification"
                and fresh_task["current_step"] == step_index
                and fresh_step.get("status") == "awaiting_verification"
                and isinstance(verification, dict)
                and all(
                    isinstance(verification.get(key), str)
                    and verification[key].strip()
                    for key in ("summary", "method", "evidence")
                )
            )

            if not verification_calls or not verified_state:
                raise RuntimeError(
                    "Agent nie doprowadził etapu do prawidłowego stanu "
                    "oczekującego na weryfikację."
                )

            return complete_job(
                job_id,
                worker_id,
                {
                    "answer": result.get("answer", ""),
                    "verification": verification,
                    "agent_success": bool(result.get("success")),
                    "tools": result.get("tools", []),
                },
            )

    except Exception as error:
        logging.exception("Błąd wykonywania zadania Runnera: %s", job_id)

        try:
            return mark_job_needs_review(
                job_id,
                worker_id,
                str(error),
                result={
                    "task_id": task_id,
                    "step_index": step_index,
                    "error_type": type(error).__name__,
                    "agent_success": (
                        bool(result.get("success"))
                        if isinstance(result, dict) else None
                    ),
                    "tool_calls": [
                        {
                            "name": item.get("name"),
                            "success": item.get("success"),
                            "error": item.get("error"),
                        }
                        for item in (
                            result.get("tools", [])
                            if isinstance(result, dict) else []
                        )
                        if isinstance(item, dict)
                    ],
                    "verification_call_succeeded": any(
                        item.get("name") == "task_submit_verification"
                        and item.get("success") is True
                        for item in (
                            result.get("tools", [])
                            if isinstance(result, dict) else []
                        )
                        if isinstance(item, dict)
                    ),
                },
            )
        except Exception:
            logging.exception(
                "Nie udało się oznaczyć zlecenia needs_review: %s",
                job_id,
            )
            raise


def get_job_for_task(task_id, conversation_id):
    task_id = _validate_id(task_id, "identyfikator zadania")
    conversation_id = _validate_id(
        conversation_id, "identyfikator rozmowy"
    )

    with memory.connect() as db:
        row = db.execute(
            """
            SELECT *
            FROM task_runner_jobs
            WHERE task_id = ? AND conversation_id = ?
            ORDER BY updated_at DESC, created_at DESC
            LIMIT 1
            """,
            (task_id, conversation_id),
        ).fetchone()

        return _decode_job(row)
