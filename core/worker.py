"""Background worker for the task runner."""

import logging
import threading
import time
import uuid

from core import task_runner


logger = logging.getLogger(__name__)

_worker_lock = threading.Lock()
_worker_thread = None
_stop_event = None


def _worker_loop(worker_id, stop_event, idle_interval):
    logger.info("Task worker started: %s", worker_id)

    while not stop_event.is_set():
        try:
            job = task_runner.process_next_job(worker_id)

            if job is None:
                stop_event.wait(idle_interval)

        except Exception:
            logger.exception("Task worker loop error")
            stop_event.wait(idle_interval)

    logger.info("Task worker stopped: %s", worker_id)


def start_worker(idle_interval=1.0):
    """Recover interrupted jobs once and start one worker thread."""
    global _worker_thread, _stop_event

    if not isinstance(idle_interval, (int, float)) or idle_interval <= 0:
        raise ValueError("idle_interval musi być dodatnią liczbą.")

    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            return {
                "started": False,
                "reason": "already_running",
                "worker_id": getattr(_worker_thread, "worker_id", None),
            }

        recovered = task_runner.recover_interrupted_jobs()
        worker_id = str(uuid.uuid4())
        stop_event = threading.Event()

        thread = threading.Thread(
            target=_worker_loop,
            args=(worker_id, stop_event, float(idle_interval)),
            name="task-runner-worker",
            daemon=True,
        )
        thread.worker_id = worker_id

        _stop_event = stop_event
        _worker_thread = thread
        thread.start()

        logger.info(
            "Task worker initialized; recovered interrupted jobs: %d",
            len(recovered),
        )

        return {
            "started": True,
            "worker_id": worker_id,
            "recovered_jobs": recovered,
        }


def stop_worker(timeout=10.0):
    """Request a graceful stop and wait for the worker thread."""
    global _worker_thread, _stop_event

    with _worker_lock:
        thread = _worker_thread
        stop_event = _stop_event

        if thread is None:
            return {"stopped": True, "was_running": False}

        if stop_event is not None:
            stop_event.set()

    thread.join(timeout=timeout)

    if thread.is_alive():
        return {
            "stopped": False,
            "was_running": True,
            "reason": "timeout",
        }

    with _worker_lock:
        if _worker_thread is thread:
            _worker_thread = None
            _stop_event = None

    return {"stopped": True, "was_running": True}
