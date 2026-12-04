import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from app import app
from core import memory, task_manager, task_runner


class TaskApiTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "api.db"

        patcher = patch.object(memory, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.client = app.test_client()
        self.conversation_id = str(uuid.uuid4())
        self.other_conversation_id = str(uuid.uuid4())

        self.task = task_manager.create_task(
            title="Zadanie API",
            description="Test API",
            plan=[
                {"title": "Etap pierwszy"},
                {"title": "Etap drugi"}
            ],
            conversation_id=self.conversation_id
        )

    def fail_current_step(self):
        task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        return task_manager.fail_step(
            self.task["id"], 0, "Błąd testowy",
            conversation_id=self.conversation_id
        )

    def submit_current_step_for_verification(self):
        task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        return task_manager.submit_step_for_verification(
            self.task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Sprawdzenie rezultatu.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )

    def test_list_tasks_is_scoped_to_conversation(self):
        response = self.client.get(
            "/api/tasks",
            query_string={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(data["tasks"][0]["id"], self.task["id"])

    def test_other_conversation_cannot_list_task(self):
        response = self.client.get(
            "/api/tasks",
            query_string={"conversation_id": self.other_conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["tasks"], [])

    def test_other_conversation_gets_404_for_task(self):
        response = self.client.get(
            f"/api/tasks/{self.task['id']}",
            query_string={"conversation_id": self.other_conversation_id}
        )

        self.assertEqual(response.status_code, 404)

    def test_task_detail_contains_events_and_version(self):
        response = self.client.get(
            f"/api/tasks/{self.task['id']}",
            query_string={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["task"]["id"], self.task["id"])
        self.assertEqual(data["task"]["version"], 0)
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0]["event_type"], "task_created")

    def test_task_detail_returns_null_when_runner_job_is_missing(self):
        response = self.client.get(
            f"/api/tasks/{self.task['id']}",
            query_string={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.get_json()["runner_job"])

    def test_task_detail_returns_runner_job_scoped_to_conversation(self):
        job_id = task_runner.enqueue_job(
            self.task["id"],
            0,
            self.conversation_id
        )

        response = self.client.get(
            f"/api/tasks/{self.task['id']}",
            query_string={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        job = response.get_json()["runner_job"]
        self.assertEqual(job["id"], job_id["id"])
        self.assertEqual(job["task_id"], self.task["id"])
        self.assertEqual(job["conversation_id"], self.conversation_id)
        self.assertEqual(job["status"], "queued")

        self.assertIsNone(
            task_runner.get_job_for_task(
                self.task["id"],
                self.other_conversation_id
            )
        )

    def test_invalid_conversation_id_is_rejected(self):
        response = self.client.get(
            "/api/tasks",
            query_string={"conversation_id": "not-a-uuid"}
        )

        self.assertEqual(response.status_code, 400)

    def test_approve_verification_api(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/approve-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "rationale": "Potwierdzono poprawność rezultatu."
            }
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["task"]["status"], "in_progress")
        self.assertEqual(data["task"]["plan"][0]["status"], "completed")
        self.assertEqual(data["task"]["current_step"], 1)
        self.assertEqual(
            data["events"][-1]["event_type"],
            "step_verification_approved"
        )
        self.assertEqual(
            data["events"][-1]["event_data"]["source"],
            "dashboard_ui"
        )

    def test_reject_verification_api_preserves_audit(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/reject-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "rationale": "Dowody są niewystarczające."
            }
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["task"]["status"], "paused")
        self.assertEqual(data["task"]["plan"][0]["status"], "pending")

        event = data["events"][-1]
        self.assertEqual(
            event["event_type"], "step_verification_rejected"
        )
        self.assertEqual(
            event["event_data"]["verification"]["evidence"],
            "Wynik testu: OK."
        )
        self.assertEqual(
            event["event_data"]["rationale"],
            "Dowody są niewystarczające."
        )
        self.assertEqual(event["event_data"]["source"], "dashboard_ui")

    def test_verification_api_rejects_stale_version(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/approve-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"] - 1,
                "rationale": "Próba zatwierdzenia."
            }
        )

        self.assertEqual(response.status_code, 409)
        current = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(current["status"], "awaiting_verification")
        self.assertEqual(
            current["plan"][0]["status"], "awaiting_verification"
        )

    def test_verification_api_requires_rationale(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/reject-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "rationale": "   "
            }
        )

        self.assertEqual(response.status_code, 400)
        current = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(current["status"], "awaiting_verification")

    def test_stale_version_is_rejected(self):
        task = self.fail_current_step()

        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"] - 1,
                "decision": "authorize_retry",
                "rationale": "Sprawdzono",
                "evidence": "Operacja nie została wykonana"
            }
        )

        self.assertEqual(response.status_code, 409)

        current = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(current["plan"][0]["status"], "failed")

    def test_retry_authorization_does_not_execute_step(self):
        task = self.fail_current_step()

        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "authorize_retry",
                "rationale": "Sprawdzono stan systemu",
                "evidence": "Operacja nie została wykonana"
            }
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()

        self.assertTrue(data["success"])
        self.assertEqual(data["task"]["status"], "paused")
        self.assertEqual(data["task"]["plan"][0]["status"], "pending")

        event = data["events"][-1]
        self.assertEqual(event["event_data"]["source"], "dashboard_ui")
        self.assertEqual(
            event["event_type"],
            "step_retry_authorized"
        )

    def test_missing_evidence_is_rejected(self):
        task = self.fail_current_step()

        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "confirm_completed",
                "rationale": "Sprawdzono"
            }
        )

        self.assertEqual(response.status_code, 400)

    def test_other_conversation_cannot_recover_task(self):
        task = self.fail_current_step()

        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.other_conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "authorize_retry",
                "rationale": "Test",
                "evidence": "Test"
            }
        )

        self.assertEqual(response.status_code, 400)


    def test_approve_verification_queues_next_step(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/approve-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "rationale": "Etap sprawdzony."
            }
        )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(data["success"])
        self.assertEqual(data["runner_job"]["status"], "queued")
        self.assertEqual(data["runner_job"]["step_index"], 1)
        self.assertIsNone(data["queue_error"])

    def test_approve_final_step_does_not_queue_another_job(self):
        task = task_manager.create_task(
            title="Jednoetapowe",
            description="Test końcowego etapu",
            plan=[{"title": "Ostatni etap"}],
            conversation_id=self.conversation_id
        )
        task_manager.start_step(task["id"], 0, conversation_id=self.conversation_id)
        waiting = task_manager.submit_step_for_verification(
            task["id"], 0, summary="Gotowe",
            verification_method="Test", evidence="OK",
            conversation_id=self.conversation_id
        )
        response = self.client.post(
            f"/api/tasks/{task['id']}/approve-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": waiting["version"],
                "rationale": "Potwierdzono."
            }
        )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["task"]["status"], "completed")
        self.assertIsNone(data["runner_job"])
        self.assertIsNone(data["queue_error"])

    def test_authorize_retry_queues_current_step(self):
        task = self.fail_current_step()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "authorize_retry",
                "rationale": "Można bezpiecznie ponowić.",
                "evidence": "Operacja nie została wykonana."
            }
        )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["runner_job"]["status"], "queued")
        self.assertEqual(data["runner_job"]["step_index"], 0)
        self.assertIsNone(data["queue_error"])

    def test_confirm_completed_queues_next_step(self):
        task = self.fail_current_step()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "confirm_completed",
                "rationale": "Wynik potwierdzony.",
                "evidence": "Stan systemu potwierdza wykonanie."
            }
        )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["task"]["status"], "in_progress")
        self.assertEqual(data["task"]["current_step"], 1)
        self.assertEqual(data["runner_job"]["status"], "queued")
        self.assertEqual(data["runner_job"]["step_index"], 1)

    def test_keep_paused_does_not_queue_job(self):
        task = self.fail_current_step()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/recover",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "decision": "keep_paused",
                "rationale": "Wymaga ręcznej analizy."
            }
        )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["task"]["status"], "paused")
        self.assertIsNone(data["runner_job"])
        self.assertIsNone(data["queue_error"])

    def test_reject_verification_does_not_queue_job(self):
        task = self.submit_current_step_for_verification()
        response = self.client.post(
            f"/api/tasks/{self.task['id']}/reject-verification",
            json={
                "conversation_id": self.conversation_id,
                "step_index": 0,
                "expected_version": task["version"],
                "rationale": "Dowody wymagają uzupełnienia."
            }
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(task_runner.get_job_for_task(
            self.task["id"], self.conversation_id
        ))

    def test_queue_failure_does_not_undo_approval(self):
        task = self.submit_current_step_for_verification()
        with patch.object(task_runner, "enqueue_job",
                          side_effect=RuntimeError("queue offline")):
            response = self.client.post(
                f"/api/tasks/{self.task['id']}/approve-verification",
                json={
                    "conversation_id": self.conversation_id,
                    "step_index": 0,
                    "expected_version": task["version"],
                    "rationale": "Zatwierdzono."
                }
            )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(data["success"])
        self.assertEqual(data["task"]["status"], "in_progress")
        self.assertEqual(data["task"]["current_step"], 1)
        self.assertIsNone(data["runner_job"])
        self.assertIn("queue offline", data["queue_error"])

    def test_queue_failure_does_not_undo_retry_authorization(self):
        task = self.fail_current_step()
        with patch.object(task_runner, "requeue_authorized_job",
                          side_effect=RuntimeError("queue offline")):
            response = self.client.post(
                f"/api/tasks/{self.task['id']}/recover",
                json={
                    "conversation_id": self.conversation_id,
                    "step_index": 0,
                    "expected_version": task["version"],
                    "decision": "authorize_retry",
                    "rationale": "Ponowienie zatwierdzone.",
                    "evidence": "Operacja nie została wykonana."
                }
            )
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(data["success"])
        self.assertEqual(data["task"]["status"], "paused")
        self.assertEqual(data["task"]["plan"][0]["status"], "pending")
        self.assertIsNone(data["runner_job"])
        self.assertIn("queue offline", data["queue_error"])


if __name__ == "__main__":
    unittest.main()
