from flask import Flask, request, jsonify, render_template
from core.agent import run_agent, AGENT_EXECUTION_LOCK
from core import task_runner
from core import task_manager
from core.memory import get_history, save_history, list_conversations
from core.file_proposals import list_pending, approve_proposal, reject_proposal
from core.file_batches import (
    list_pending_batches,
    list_batch_history,
    approve_batch,
    reject_batch,
)
from core.file_batches import recover_interrupted_batches, undo_batch
import uuid

app = Flask(__name__)

_LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "[::1]", "::1"}


def _hostname(value):
    from urllib.parse import urlsplit
    try:
        return (urlsplit("//" + value).hostname or "").lower() if value else ""
    except ValueError:
        return ""


@app.before_request
def reject_foreign_host_or_origin():
    """Ochrona przed DNS rebinding i żądaniami z obcych stron do lokalnego API."""
    if _hostname(request.host) not in _LOCAL_HOSTNAMES:
        return jsonify({"error": "Niedozwolony nagłówek Host."}), 403
    origin = request.headers.get("Origin")
    if origin and _hostname(origin.split("://", 1)[-1]) not in _LOCAL_HOSTNAMES:
        return jsonify({"error": "Niedozwolone źródło żądania."}), 403

# Odzyskiwanie pakietów przerwanych podczas poprzedniego uruchomienia.
try:
    recovered_batches = recover_interrupted_batches()

    for batch in recovered_batches:
        if batch["status"] == "rollback_failed":
            app.logger.critical(
                "Pakiet %s wymaga ręcznej kontroli: %s",
                batch["id"],
                batch["result"],
            )
        else:
            app.logger.warning(
                "Odzyskano przerwany pakiet %s: %s",
                batch["id"],
                batch["result"],
            )

except Exception:
    app.logger.exception("Nie udało się wykonać odzyskiwania pakietów.")
    raise



@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}

    message = str(data.get("message", "")).strip()
    conversation_id = str(data.get("conversation_id", "")).strip()

    if not message:
        return jsonify({"error": "Wpisz wiadomość."}), 400

    try:
        conversation_id = str(uuid.UUID(conversation_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator rozmowy."}), 400

    try:
        with AGENT_EXECUTION_LOCK:
            history = get_history(conversation_id)

            result = run_agent(
                message,
                history,
                conversation_id=conversation_id,
                stop_after_task_create=True
            )

            runner_job = None
            created_task = result.get("task_created")

            if created_task:
                runner_job = task_runner.enqueue_job(
                    task_id=created_task["id"],
                    step_index=created_task["current_step"],
                    conversation_id=conversation_id
                )

            save_history(conversation_id, result["history"])

        response = {
            "answer": result["answer"],
            "conversation_id": conversation_id,
            "tools": result["tools"],
            "success": result["success"]
        }

        if created_task:
            response["task_created"] = created_task
            response["runner_job"] = runner_job

        return jsonify(response)

    except Exception as error:
        app.logger.exception("Błąd agenta")
        return jsonify({"error": str(error)}), 500




@app.route("/api/proposals", methods=["GET"])
def proposals():
    conversation_id = request.args.get("conversation_id", "").strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator rozmowy."}), 400

    return jsonify({
        "proposals": list_pending(conversation_id),
        "batches": list_pending_batches(conversation_id),
        "batch_history": list_batch_history(conversation_id),
    })


@app.route("/api/proposals/<proposal_id>/approve", methods=["POST"])
def proposal_approve(proposal_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        proposal_id = str(uuid.UUID(proposal_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        result = approve_proposal(proposal_id, conversation_id)
        return jsonify({
            "success": True,
            "proposal": result,
            "proposals": list_pending(conversation_id),
            "batches": list_pending_batches(conversation_id),
        })
    except FileNotFoundError as error:
        return jsonify({"error": str(error)}), 404
    except (ValueError, PermissionError) as error:
        return jsonify({"error": str(error)}), 400
    except Exception as error:
        app.logger.exception("Błąd zatwierdzania propozycji")
        return jsonify({"error": str(error)}), 409


@app.route("/api/proposals/<proposal_id>/reject", methods=["POST"])
def proposal_reject(proposal_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        proposal_id = str(uuid.UUID(proposal_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        result = reject_proposal(proposal_id, conversation_id)
        return jsonify({
            "success": True,
            "proposal": result,
            "proposals": list_pending(conversation_id),
            "batches": list_pending_batches(conversation_id),
        })
    except FileNotFoundError as error:
        return jsonify({"error": str(error)}), 404
    except (ValueError, PermissionError) as error:
        return jsonify({"error": str(error)}), 400
    except Exception as error:
        app.logger.exception("Błąd odrzucania propozycji")
        return jsonify({"error": str(error)}), 409



@app.route("/api/batches/<batch_id>/approve", methods=["POST"])
def batch_approve(batch_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        batch_id = str(uuid.UUID(batch_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        result = approve_batch(batch_id, conversation_id)

        return jsonify({
            "success": True,
            "batch": result,
            "proposals": list_pending(conversation_id),
            "batches": list_pending_batches(conversation_id),
        })

    except FileNotFoundError as error:
        return jsonify({"error": str(error)}), 404

    except (ValueError, PermissionError) as error:
        return jsonify({"error": str(error)}), 400

    except Exception as error:
        app.logger.exception("Błąd zatwierdzania pakietu")
        return jsonify({"error": str(error)}), 409


@app.route("/api/batches/<batch_id>/reject", methods=["POST"])
def batch_reject(batch_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        batch_id = str(uuid.UUID(batch_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        result = reject_batch(batch_id, conversation_id)

        return jsonify({
            "success": True,
            "batch": result,
            "proposals": list_pending(conversation_id),
            "batches": list_pending_batches(conversation_id),
        })

    except FileNotFoundError as error:
        return jsonify({"error": str(error)}), 404

    except (ValueError, PermissionError) as error:
        return jsonify({"error": str(error)}), 400

    except Exception as error:
        app.logger.exception("Błąd odrzucania pakietu")
        return jsonify({"error": str(error)}), 409


@app.route("/api/batches/<batch_id>/undo", methods=["POST"])
def batch_undo(batch_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        batch_id = str(uuid.UUID(batch_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        result = undo_batch(batch_id, conversation_id)

        return jsonify({
            "success": True,
            "batch": result,
            "proposals": list_pending(conversation_id),
            "batches": list_pending_batches(conversation_id),
        })

    except FileNotFoundError as error:
        return jsonify({"error": str(error)}), 404

    except (ValueError, PermissionError) as error:
        return jsonify({"error": str(error)}), 400

    except Exception as error:
        app.logger.exception("Błąd cofania pakietu")
        return jsonify({"error": str(error)}), 409


@app.route("/api/tasks", methods=["GET"])
def tasks_list_api():
    conversation_id = request.args.get("conversation_id", "").strip()
    status = request.args.get("status")

    try:
        conversation_id = str(uuid.UUID(conversation_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator rozmowy."}), 400

    try:
        tasks = task_manager.list_tasks(
            status=status,
            conversation_id=conversation_id
        )
        return jsonify({"tasks": tasks})
    except ValueError as error:
        return jsonify({"error": str(error)}), 400


@app.route("/api/tasks/<task_id>", methods=["GET"])
def task_detail_api(task_id):
    conversation_id = request.args.get("conversation_id", "").strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        task_id = str(uuid.UUID(task_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    try:
        task = task_manager.get_task(
            task_id,
            conversation_id=conversation_id
        )
    except ValueError:
        return jsonify({"error": "Nie znaleziono zadania."}), 404

    events = task_manager.list_task_events(
        task_id,
        conversation_id=conversation_id
    )

    runner_job = task_runner.get_job_for_task(
        task_id,
        conversation_id
    )

    return jsonify({
        "task": task,
        "events": events,
        "runner_job": runner_job
    })



@app.route("/api/tasks/<task_id>/approve-verification", methods=["POST"])
def task_approve_verification_api(task_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        task_id = str(uuid.UUID(task_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    step_index = data.get("step_index")
    expected_version = data.get("expected_version")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
    ):
        return jsonify({
            "error": "Numer etapu i wersja zadania muszą być liczbami całkowitymi."
        }), 400

    rationale = data.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        return jsonify({"error": "Uzasadnienie jest wymagane."}), 400

    try:
        task = task_manager.approve_step_verification(
            task_id=task_id,
            step_index=step_index,
            rationale=rationale,
            expected_version=expected_version,
            conversation_id=conversation_id
        )
        runner_job = None
        queue_error = None

        if task["status"] == "in_progress":
            try:
                runner_job = task_runner.enqueue_job(
                    task_id,
                    task["current_step"],
                    conversation_id
                )
            except Exception as error:
                queue_error = str(error)
                app.logger.exception(
                    "Etap zatwierdzony, ale nie udało się dodać kolejnego do kolejki"
                )

        return jsonify({
            "success": True,
            "task": task,
            "runner_job": runner_job,
            "queue_error": queue_error,
            "events": task_manager.list_task_events(
                task_id,
                conversation_id=conversation_id
            )
        })
    except task_manager.TaskVersionConflict as error:
        return jsonify({"error": str(error)}), 409
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except Exception:
        app.logger.exception("Błąd zatwierdzania weryfikacji zadania")
        return jsonify({"error": "Wewnętrzny błąd serwera."}), 500


@app.route("/api/tasks/<task_id>/reject-verification", methods=["POST"])
def task_reject_verification_api(task_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        task_id = str(uuid.UUID(task_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    step_index = data.get("step_index")
    expected_version = data.get("expected_version")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
    ):
        return jsonify({
            "error": "Numer etapu i wersja zadania muszą być liczbami całkowitymi."
        }), 400

    rationale = data.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        return jsonify({"error": "Uzasadnienie jest wymagane."}), 400

    try:
        task = task_manager.reject_step_verification(
            task_id=task_id,
            step_index=step_index,
            rationale=rationale,
            expected_version=expected_version,
            conversation_id=conversation_id
        )
        return jsonify({
            "success": True,
            "task": task,
            "events": task_manager.list_task_events(
                task_id,
                conversation_id=conversation_id
            )
        })
    except task_manager.TaskVersionConflict as error:
        return jsonify({"error": str(error)}), 409
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except Exception:
        app.logger.exception("Błąd odrzucania weryfikacji zadania")
        return jsonify({"error": "Wewnętrzny błąd serwera."}), 500


@app.route("/api/tasks/<task_id>/recover", methods=["POST"])
def task_recover_api(task_id):
    data = request.get_json(silent=True) or {}
    conversation_id = str(data.get("conversation_id", "")).strip()

    try:
        conversation_id = str(uuid.UUID(conversation_id))
        task_id = str(uuid.UUID(task_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator."}), 400

    step_index = data.get("step_index")
    expected_version = data.get("expected_version")

    if (
        isinstance(step_index, bool)
        or not isinstance(step_index, int)
        or isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
    ):
        return jsonify({
            "error": "Numer etapu i wersja zadania muszą być liczbami całkowitymi."
        }), 400

    try:
        task = task_manager.recover_step(
            task_id=task_id,
            step_index=step_index,
            decision=data.get("decision"),
            rationale=data.get("rationale"),
            evidence=data.get("evidence"),
            conversation_id=conversation_id,
            expected_version=expected_version
        )

        runner_job = None
        queue_error = None
        decision = data.get("decision")

        try:
            if decision == "authorize_retry":
                runner_job = task_runner.requeue_authorized_job(
                    task_id,
                    step_index,
                    conversation_id
                )
            elif decision == "confirm_completed" and task["status"] == "in_progress":
                runner_job = task_runner.enqueue_job(
                    task_id,
                    task["current_step"],
                    conversation_id
                )
        except Exception as error:
            queue_error = str(error)
            app.logger.exception(
                "Decyzja recovery zapisana, ale nie udało się zaktualizować kolejki"
            )

        return jsonify({
            "success": True,
            "task": task,
            "runner_job": runner_job,
            "queue_error": queue_error,
            "events": task_manager.list_task_events(
                task_id,
                conversation_id=conversation_id
            )
        })

    except task_manager.TaskVersionConflict as error:
        return jsonify({"error": str(error)}), 409

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    except Exception as error:
        app.logger.exception("Błąd odzyskiwania zadania")
        return jsonify({"error": str(error)}), 500


@app.route("/api/conversations")
def conversations():
    items = list_conversations()

    for item in items:
        history = get_history(item["id"])
        first_user_message = next(
            (
                message.get("content", "")
                for message in history
                if message.get("role") == "user"
                and isinstance(message.get("content"), str)
                and message.get("content", "").strip()
            ),
            ""
        )
        item["title"] = (
            first_user_message.strip().replace("\n", " ")[:72]
            or "Nowa rozmowa"
        )

    return jsonify(items)


@app.route("/api/conversations/<conversation_id>")
def conversation_detail(conversation_id):
    try:
        conversation_id = str(uuid.UUID(conversation_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": "Nieprawidłowy identyfikator rozmowy."}), 400

    if not any(
        item["id"] == conversation_id
        for item in list_conversations()
    ):
        return jsonify({"error": "Nie znaleziono rozmowy."}), 404

    return jsonify({
        "conversation_id": conversation_id,
        "history": get_history(conversation_id)
    })


if __name__ == "__main__":
    import logging
    import signal

    from core import worker

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    worker.start_worker(idle_interval=1.0)

    def shutdown_worker(signum, frame):
        logging.getLogger(__name__).info(
            "Otrzymano sygnał zatrzymania: %s", signum
        )
        worker.stop_worker(timeout=30.0)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, shutdown_worker)
    signal.signal(signal.SIGTERM, shutdown_worker)

    print("\nLokalny Agent AI: http://127.0.0.1:5001")
    app.run(host="127.0.0.1", port=5001, debug=False)
