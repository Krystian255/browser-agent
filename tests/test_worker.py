import unittest
from unittest.mock import patch

from core import worker


class FakeThread:
    def __init__(self, target, args, name, daemon):
        self.target = target
        self.args = args
        self.name = name
        self.daemon = daemon
        self.worker_id = None
        self.alive = False
        self.started = False

    def start(self):
        self.started = True
        self.alive = True

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        self.alive = False


class WorkerTests(unittest.TestCase):
    def setUp(self):
        worker._worker_thread = None
        worker._stop_event = None

    def tearDown(self):
        worker._worker_thread = None
        worker._stop_event = None

    @patch("core.worker.task_runner.recover_interrupted_jobs")
    @patch("core.worker.threading.Thread", FakeThread)
    def test_start_worker_recovers_jobs_and_starts_thread(self, recover):
        recover.return_value = ["job-1", "job-2"]

        result = worker.start_worker()

        self.assertTrue(result["started"])
        self.assertEqual(result["recovered_jobs"], ["job-1", "job-2"])
        self.assertTrue(worker._worker_thread.started)
        recover.assert_called_once_with()

    @patch("core.worker.task_runner.recover_interrupted_jobs")
    @patch("core.worker.threading.Thread", FakeThread)
    def test_start_worker_does_not_start_duplicate(self, recover):
        first = worker.start_worker()
        second = worker.start_worker()

        self.assertTrue(first["started"])
        self.assertFalse(second["started"])
        self.assertEqual(second["reason"], "already_running")
        recover.assert_called_once_with()

    @patch("core.worker.task_runner.recover_interrupted_jobs")
    @patch("core.worker.threading.Thread", FakeThread)
    def test_stop_worker_stops_thread(self, recover):
        worker.start_worker()

        result = worker.stop_worker(timeout=1)

        self.assertTrue(result["stopped"])
        self.assertTrue(result["was_running"])
        self.assertIsNone(worker._worker_thread)
        self.assertIsNone(worker._stop_event)

    def test_stop_worker_when_not_running(self):
        result = worker.stop_worker()

        self.assertTrue(result["stopped"])
        self.assertFalse(result["was_running"])

    def test_start_worker_rejects_invalid_interval(self):
        for value in (0, -1, "1", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    worker.start_worker(idle_interval=value)


if __name__ == "__main__":
    unittest.main()
