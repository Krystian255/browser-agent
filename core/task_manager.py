from core import memory


class TaskVersionConflict(ValueError):
    """Decyzja dotyczy nieaktualnej wersji zadania."""


def _validate_plan(plan):
    if not isinstance(plan, list) or not plan:
        raise ValueError("Plan zadania musi zawierać co najmniej jeden etap.")

    validated = []

    for number, step in enumerate(plan, start=1):
        if not isinstance(step, dict):
            raise ValueError(f"Etap {number} musi być obiektem.")

        title = step.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Etap {number} musi mieć niepusty tytuł.")

        description = step.get("description", "")
        if not isinstance(description, str):
            raise ValueError(f"Opis etapu {number} musi być tekstem.")

        status = step.get("status", "pending")
        if status != "pending":
            raise ValueError(
                f"Etap {number} musi rozpoczynać się ze statusem pending."
            )

        normalized = dict(step)
        normalized["title"] = title.strip()
        normalized["description"] = description
        normalized["status"] = "pending"
        validated.append(normalized)

    return validated


def create_task(
    title, description="", plan=None, conversation_id=None,
    approval_mode="supervised"
):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Tytuł zadania musi być niepustym tekstem.")

    if not isinstance(description, str):
        raise ValueError("Opis zadania musi być tekstem.")

    validated_plan = _validate_plan(plan)

    return memory.create_task(
        title=title.strip(),
        description=description,
        plan=validated_plan,
        conversation_id=conversation_id,
        approval_mode=approval_mode
    )


def get_task(task_id, conversation_id=None):
    task = memory.get_task(task_id, conversation_id=conversation_id)
    if task is None:
        raise ValueError("Nie znaleziono zadania.")
    return task


def update_task(
    task_id,
    status=None,
    plan=None,
    current_step=None,
    summary=None,
    conversation_id=None
):
    if status is not None or plan is not None or current_step is not None:
        raise ValueError(
            "Nie można zmieniać statusu, planu ani bieżącego etapu "
            "przez task_update."
        )

    if summary is not None and not isinstance(summary, str):
        raise ValueError("Podsumowanie musi być tekstem.")

    if summary is None:
        return get_task(task_id, conversation_id=conversation_id)

    return memory.update_task(
        task_id=task_id,
        summary=summary,
        conversation_id=conversation_id
    )


def list_tasks(status=None, conversation_id=None):
    return memory.list_tasks(
        status=status,
        conversation_id=conversation_id
    )


def _load_task_for_step(task_id, conversation_id):
    task = get_task(task_id, conversation_id=conversation_id)

    if not isinstance(task.get("plan"), list) or not task["plan"]:
        raise ValueError("Plan zadania jest nieprawidłowy lub pusty.")

    for step in task["plan"]:
        if not isinstance(step, dict):
            raise ValueError("Etap planu musi być obiektem.")

    return task


def _validate_step(task, step_index):
    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or step_index < 0
        or step_index >= len(task["plan"])
    ):
        raise ValueError("Nieprawidłowy numer etapu.")

    return task["plan"][step_index]


def _transition(task, status, plan, current_step, summary,
                event_type, event_data, conversation_id):
    return memory.transition_task(
        task_id=task["id"],
        conversation_id=conversation_id,
        expected_version=task["version"],
        status=status,
        plan=plan,
        current_step=current_step,
        summary=summary,
        event_type=event_type,
        event_data=event_data
    )


def start_step(task_id, step_index, conversation_id=None):
    task = _load_task_for_step(task_id, conversation_id)
    step = _validate_step(task, step_index)

    if task["status"] not in ("planned", "in_progress", "paused"):
        raise ValueError("Zadanie nie pozwala na rozpoczęcie kolejnego etapu.")

    if task["current_step"] != step_index:
        raise ValueError("Można rozpocząć wyłącznie bieżący etap zadania.")

    if step.get("status", "pending") != "pending":
        raise ValueError("Etap nie ma statusu pending.")

    for previous in task["plan"][:step_index]:
        if previous.get("status", "pending") not in ("completed", "skipped"):
            raise ValueError("Nie można pominąć niezakończonego wcześniejszego etapu.")

    if any(
        item.get("status") in ("in_progress", "failed")
        for item in task["plan"]
    ):
        raise ValueError(
            "Plan zawiera aktywny lub nieudany etap wymagający weryfikacji."
        )

    plan = [dict(item) for item in task["plan"]]
    plan[step_index]["status"] = "in_progress"

    return _transition(
        task,
        "in_progress",
        plan,
        step_index,
        f"Rozpoczęto etap: {step['title']}",
        "step_started",
        {"step_index": step_index, "step_title": step["title"]},
        conversation_id
    )


def complete_step(task_id, step_index, summary=None, conversation_id=None):
    raise ValueError(
        "Bezpośrednie kończenie etapu jest wyłączone. "
        "Zgłoś etap do weryfikacji przez submit_step_for_verification."
    )


def submit_step_for_verification(
    task_id,
    step_index,
    summary,
    verification_method,
    evidence,
    conversation_id=None
):
    task = _load_task_for_step(task_id, conversation_id)
    step = _validate_step(task, step_index)

    if task["status"] != "in_progress":
        raise ValueError("Zadanie nie jest w trakcie realizacji.")
    if task["current_step"] != step_index:
        raise ValueError("Można zgłosić wyłącznie bieżący etap.")
    if step.get("status") != "in_progress":
        raise ValueError("Do weryfikacji można zgłosić wyłącznie rozpoczęty etap.")

    for name, value in (
        ("Podsumowanie", summary),
        ("Metoda weryfikacji", verification_method),
        ("Dowody", evidence)
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} muszą być niepustym tekstem.")

    verification = {
        "summary": summary.strip(),
        "method": verification_method.strip(),
        "evidence": evidence.strip()
    }

    plan = [dict(item) for item in task["plan"]]
    plan[step_index]["status"] = "awaiting_verification"
    plan[step_index]["verification"] = verification

    return _transition(
        task,
        "awaiting_verification",
        plan,
        step_index,
        f"Etap zgłoszony do weryfikacji: {step['title']}",
        "step_submitted_for_verification",
        {
            "step_index": step_index,
            "step_title": step["title"],
            "verification": verification,
            "source": "agent_tool"
        },
        conversation_id
    )


def _validate_verification_decision(task, step_index, expected_version):
    if (
        isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
        or expected_version < 0
    ):
        raise ValueError("Nieprawidłowa wersja zadania.")

    if task["version"] != expected_version:
        raise TaskVersionConflict(
            "Wersja zadania jest nieaktualna. Odśwież jego stan."
        )

    step = _validate_step(task, step_index)

    if task["status"] != "awaiting_verification":
        raise ValueError("Zadanie nie oczekuje na weryfikację.")
    if task["current_step"] != step_index:
        raise ValueError("Można zweryfikować wyłącznie bieżący etap.")
    if step.get("status") != "awaiting_verification":
        raise ValueError("Etap nie oczekuje na weryfikację.")

    verification = step.get("verification")
    if not isinstance(verification, dict):
        raise ValueError("Brakuje danych zgłoszenia do weryfikacji.")

    return step, verification


def approve_step_verification(
    task_id,
    step_index,
    rationale,
    expected_version,
    conversation_id=None,
    source="dashboard_ui",
):
    task = _load_task_for_step(task_id, conversation_id)

    if source not in {"dashboard_ui", "runner_auto"}:
        raise ValueError("Nieprawidłowe źródło zatwierdzenia.")

    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("Uzasadnienie zatwierdzenia jest wymagane.")

    step, verification = _validate_verification_decision(
        task, step_index, expected_version
    )

    plan = [dict(item) for item in task["plan"]]
    plan[step_index]["status"] = "completed"
    plan[step_index].pop("verification", None)

    remaining = [
        i for i, item in enumerate(plan)
        if item.get("status", "pending") not in ("completed", "skipped")
    ]

    if remaining:
        next_step = remaining[0]
        task_status = "in_progress"
        summary = (
            f"Zatwierdzono etap: {step['title']}. "
            f"Następny etap: {plan[next_step]['title']}."
        )
    else:
        next_step = len(plan)
        task_status = "completed"
        summary = "Wszystkie etapy zadania zostały zatwierdzone."

    return _transition(
        task,
        task_status,
        plan,
        next_step,
        summary,
        "step_verification_approved",
        {
            "step_index": step_index,
            "step_title": step["title"],
            "verification": verification,
            "rationale": rationale.strip(),
            "source": source
        },
        conversation_id
    )


def reject_step_verification(
    task_id,
    step_index,
    rationale,
    expected_version,
    conversation_id=None
):
    task = _load_task_for_step(task_id, conversation_id)

    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("Uzasadnienie odrzucenia jest wymagane.")

    step, verification = _validate_verification_decision(
        task, step_index, expected_version
    )

    plan = [dict(item) for item in task["plan"]]
    plan[step_index]["status"] = "pending"
    plan[step_index].pop("verification", None)

    return _transition(
        task,
        "paused",
        plan,
        step_index,
        f"Odrzucono weryfikację etapu: {step['title']}",
        "step_verification_rejected",
        {
            "step_index": step_index,
            "step_title": step["title"],
            "verification": verification,
            "rationale": rationale.strip(),
            "source": "dashboard_ui"
        },
        conversation_id
    )


def fail_step(task_id, step_index, error, conversation_id=None):
    task = _load_task_for_step(task_id, conversation_id)
    _validate_step(task, step_index)

    if task["status"] != "in_progress":
        raise ValueError("Nie można zgłosić błędu: zadanie nie jest aktywne.")

    if task["current_step"] != step_index:
        raise ValueError("Błąd można zgłosić wyłącznie dla bieżącego etapu.")

    if task["plan"][step_index].get("status") != "in_progress":
        raise ValueError("Można zgłosić błąd wyłącznie aktywnego etapu.")

    if not isinstance(error, str) or not error.strip():
        raise ValueError("Opis błędu musi być niepustym tekstem.")

    plan = [dict(item) for item in task["plan"]]
    plan[step_index]["status"] = "failed"
    plan[step_index]["error"] = error.strip()

    return _transition(
        task,
        "paused",
        plan,
        step_index,
        f"Etap {step_index + 1} nie powiódł się: {error.strip()}",
        "step_failed",
        {
            "step_index": step_index,
            "step_title": plan[step_index]["title"],
            "error": error.strip()
        },
        conversation_id
    )



def recover_step(
    task_id,
    step_index,
    decision,
    rationale,
    evidence=None,
    conversation_id=None,
    expected_version=None
):
    task = _load_task_for_step(task_id, conversation_id)

    if expected_version is not None:
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 0
        ):
            raise ValueError("Nieprawidłowa wersja zadania.")

        if task["version"] != expected_version:
            raise TaskVersionConflict(
                "Zadanie zostało zmienione. Odśwież jego stan przed decyzją."
            )

    step = _validate_step(task, step_index)

    if task["status"] not in ("in_progress", "paused"):
        raise ValueError("Zadanie nie jest aktywne ani wstrzymane.")

    if task["current_step"] != step_index:
        raise ValueError("Można odzyskać wyłącznie bieżący etap.")

    step_status = step.get("status")
    rejected_verification_can_retry = False

    if (
        step_status == "pending"
        and task["status"] == "paused"
        and decision == "authorize_retry"
    ):
        events = memory.list_task_events(
            task_id,
            conversation_id=conversation_id
        )
        step_events = [
            event for event in events
            if event.get("event_data", {}).get("step_index") == step_index
        ]
        rejected_verification_can_retry = (
            bool(step_events)
            and step_events[-1].get("event_type")
            == "step_verification_rejected"
        )

    if step_status not in ("in_progress", "failed"):
        if not rejected_verification_can_retry:
            raise ValueError(
                "Odzyskiwanie wymaga etapu in_progress albo failed, "
                "lub jawnie odrzuconej weryfikacji przed autoryzacją ponowienia."
            )

    if decision not in (
        "confirm_completed",
        "authorize_retry",
        "keep_paused"
    ):
        raise ValueError("Nieznana decyzja odzyskiwania.")

    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("Uzasadnienie decyzji jest wymagane.")

    if decision in ("confirm_completed", "authorize_retry"):
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("Wymagany jest dowód weryfikacji.")
    elif evidence is not None and not isinstance(evidence, str):
        raise ValueError("Dowód weryfikacji musi być tekstem.")

    plan = [dict(item) for item in task["plan"]]
    current = plan[step_index]

    event_data = {
        "step_index": step_index,
        "step_title": current["title"],
        "previous_step_status": current["status"],
        "decision": decision,
        "source": "dashboard_ui",
        "rationale": rationale.strip(),
        "evidence": evidence.strip() if isinstance(evidence, str) else None
    }

    if decision == "keep_paused":
        new_status = "paused"
        next_step = step_index
        summary = (
            f"Etap {step_index + 1} pozostaje wstrzymany. "
            f"Uzasadnienie: {rationale.strip()}"
        )
        event_type = "step_recovery_kept_paused"

    elif decision == "authorize_retry":
        current["status"] = "pending"
        current.pop("error", None)

        new_status = "paused"
        next_step = step_index
        summary = (
            f"Ponowienie etapu {step_index + 1} zostało autoryzowane. "
            "Etap oczekuje na osobne rozpoczęcie."
        )
        event_type = "step_retry_authorized"

    else:
        current["status"] = "completed"
        current.pop("error", None)

        remaining = [
            i for i, item in enumerate(plan)
            if item.get("status", "pending") not in ("completed", "skipped")
        ]

        if remaining:
            next_step = remaining[0]
            new_status = "in_progress"
            summary = (
                f"Po weryfikacji potwierdzono ukończenie etapu "
                f"{step_index + 1}. Następny etap: "
                f"{plan[next_step]['title']}."
            )
        else:
            next_step = len(plan)
            new_status = "completed"
            summary = "Wszystkie etapy zadania zostały ukończone."

        event_type = "step_recovery_confirmed_completed"

    return _transition(
        task,
        new_status,
        plan,
        next_step,
        summary,
        event_type,
        event_data,
        conversation_id
    )


def list_task_events(task_id, conversation_id=None):
    return memory.list_task_events(
        task_id,
        conversation_id=conversation_id
    )


def resume_task(task_id, conversation_id=None):
    task = _load_task_for_step(task_id, conversation_id)

    if task["status"] == "completed":
        raise ValueError("Zadanie jest już ukończone.")
    if task["status"] == "awaiting_verification":
        raise ValueError(
            "Zadanie oczekuje na decyzję weryfikacyjną w panelu."
        )

    for index, step in enumerate(task["plan"]):
        status = step.get("status", "pending")
        if status in ("in_progress", "failed"):
            raise ValueError(
                f"Etap {index + 1} ma status {status}. "
                "Najpierw zweryfikuj, czy jego operacje zostały wykonane. "
                "Automatyczne ponowienie jest zablokowane."
            )

    if task["status"] == "planned":
        return task

    if task["status"] == "in_progress":
        return task

    if task["status"] == "paused":
        if task["plan"][task["current_step"]].get("status") == "pending":
            return task

        raise ValueError(
            "Zadanie jest wstrzymane. Wymaga jawnej weryfikacji "
            "przed wznowieniem."
        )

    if task["status"] == "failed":
        raise ValueError("Zadanie zakończyło się błędem i wymaga weryfikacji.")

    raise ValueError("Nieobsługiwany stan zadania.")
