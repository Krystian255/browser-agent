import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from core import memory, task_manager


class TaskRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "recovery.db"

        patcher = patch.object(memory, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_id = "recovery-test"

        self.task = task_manager.create_task(
            title="Test odzyskiwania",
            plan=[
                {"title": "Etap 1"},
                {"title": "Etap 2"}
            ],
            conversation_id=self.conversation_id
        )

    def start_and_fail(self):
        task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        return task_manager.fail_step(
            self.task["id"], 0, "Awaria testowa",
            conversation_id=self.conversation_id
        )

    def recover(self, decision, rationale="Zweryfikowano stan", evidence="Dowód testowy"):
        return task_manager.recover_step(
            self.task["id"],
            0,
            decision,
            rationale,
            evidence,
            conversation_id=self.conversation_id
        )

    def test_confirm_completed_advances_to_next_step(self):
        self.start_and_fail()

        result = self.recover("confirm_completed")

        self.assertEqual(result["plan"][0]["status"], "completed")
        self.assertEqual(result["current_step"], 1)
        self.assertEqual(result["status"], "in_progress")

    def test_confirm_completed_finishes_last_step(self):
        self.start_and_fail()
        self.recover("confirm_completed")

        task_manager.start_step(
            self.task["id"], 1,
            conversation_id=self.conversation_id
        )
        task_manager.fail_step(
            self.task["id"], 1, "Druga awaria",
            conversation_id=self.conversation_id
        )

        result = task_manager.recover_step(
            self.task["id"], 1, "confirm_completed",
            "Potwierdzono wykonanie",
            "Sprawdzony rezultat",
            conversation_id=self.conversation_id
        )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["current_step"], 2)

    def test_authorize_retry_returns_step_to_pending(self):
        self.start_and_fail()

        result = self.recover("authorize_retry")

        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["plan"][0]["status"], "pending")
        self.assertNotIn("error", result["plan"][0])

    def test_authorize_retry_does_not_execute_step(self):
        self.start_and_fail()
        result = self.recover("authorize_retry")

        self.assertEqual(result["plan"][0]["status"], "pending")

        started = task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        self.assertEqual(started["plan"][0]["status"], "in_progress")

    def test_keep_paused_preserves_failed_step(self):
        self.start_and_fail()

        result = self.recover("keep_paused")

        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["plan"][0]["status"], "failed")

    def test_rationale_is_required(self):
        self.start_and_fail()

        with self.assertRaises(ValueError):
            self.recover("keep_paused", rationale=" ")

    def test_evidence_is_required_for_completion(self):
        self.start_and_fail()

        with self.assertRaises(ValueError):
            self.recover("confirm_completed", evidence="")

    def test_evidence_is_required_for_retry(self):
        self.start_and_fail()

        with self.assertRaises(ValueError):
            self.recover("authorize_retry", evidence=None)

    def test_authorize_retry_after_rejected_verification(self):
        task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        submitted = task_manager.submit_step_for_verification(
            self.task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Sprawdzenie rezultatu.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )
        rejected = task_manager.reject_step_verification(
            self.task["id"],
            0,
            rationale="Wynik wymaga poprawy.",
            expected_version=submitted["version"],
            conversation_id=self.conversation_id
        )

        result = task_manager.recover_step(
            self.task["id"],
            0,
            "authorize_retry",
            "Zatwierdzam poprawienie etapu.",
            "Wskazano niezgodności do poprawienia.",
            conversation_id=self.conversation_id,
            expected_version=rejected["version"]
        )

        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["plan"][0]["status"], "pending")
        events = task_manager.list_task_events(
            self.task["id"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(events[-1]["event_type"], "step_retry_authorized")

    def test_invalid_decision_is_rejected(self):
        self.start_and_fail()

        with self.assertRaises(ValueError):
            self.recover("just_retry")

    def test_recovery_event_is_recorded(self):
        self.start_and_fail()
        self.recover("authorize_retry")

        events = task_manager.list_task_events(
            self.task["id"],
            conversation_id=self.conversation_id
        )

        self.assertEqual(events[-1]["event_type"], "step_retry_authorized")
        self.assertEqual(
            events[-1]["event_data"]["rationale"],
            "Zweryfikowano stan"
        )
        self.assertEqual(
            events[-1]["event_data"]["evidence"],
            "Dowód testowy"
        )

    def test_other_conversation_cannot_read_events(self):
        self.start_and_fail()

        events = task_manager.list_task_events(
            self.task["id"],
            conversation_id="other-conversation"
        )

        self.assertEqual(events, [])

    def test_recovery_requires_current_step(self):
        self.start_and_fail()

        with self.assertRaises(ValueError):
            task_manager.recover_step(
                self.task["id"], 1,
                "keep_paused", "Test",
                conversation_id=self.conversation_id
            )


if __name__ == "__main__":
    unittest.main()
