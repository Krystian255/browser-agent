import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import memory, task_manager


class TaskStateMachineTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_tasks.db"

        self.db_patcher = patch.object(memory, "DB_PATH", self.db_path)
        self.db_patcher.start()

        self.addCleanup(self.db_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_id = "state-machine-test"

    def valid_plan(self):
        return [
            {"title": "Etap 1", "description": "Pierwszy etap"},
            {"title": "Etap 2", "description": "Drugi etap"},
        ]

    def create_task(self, plan=None):
        return task_manager.create_task(
            title="Test zadania",
            description="Test maszyny stanów",
            plan=self.valid_plan() if plan is None else plan,
            conversation_id=self.conversation_id
        )

    def get_task(self, task_id):
        return task_manager.get_task(
            task_id,
            conversation_id=self.conversation_id
        )

    def test_create_task_starts_as_planned(self):
        task = self.create_task()

        self.assertEqual(task["status"], "planned")
        self.assertEqual(task["current_step"], 0)
        self.assertEqual(task["plan"][0]["status"], "pending")
        self.assertEqual(task["plan"][1]["status"], "pending")

    def test_empty_plan_is_rejected(self):
        with self.assertRaises(ValueError):
            self.create_task(plan=[])

    def test_plan_step_without_title_is_rejected(self):
        with self.assertRaises(ValueError):
            self.create_task(plan=[
                {"description": "Brak tytułu"}
            ])

    def test_plan_step_with_invalid_description_is_rejected(self):
        with self.assertRaises(ValueError):
            self.create_task(plan=[
                {"title": "Etap 1", "description": 123}
            ])

    def test_cannot_start_second_step_before_first(self):
        task = self.create_task()

        with self.assertRaises(ValueError):
            task_manager.start_step(
                task["id"],
                1,
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["plan"][0]["status"], "pending")
        self.assertEqual(unchanged["plan"][1]["status"], "pending")

    def test_cannot_complete_pending_step(self):
        task = self.create_task()

        with self.assertRaises(ValueError):
            task_manager.complete_step(
                task["id"],
                0,
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["plan"][0]["status"], "pending")

    def test_cannot_complete_step_out_of_order(self):
        task = self.create_task()

        task_manager.start_step(
            task["id"],
            0,
            conversation_id=self.conversation_id
        )

        with self.assertRaises(ValueError):
            task_manager.complete_step(
                task["id"],
                1,
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["plan"][0]["status"], "in_progress")
        self.assertEqual(unchanged["plan"][1]["status"], "pending")

    def test_normal_step_lifecycle(self):
        task = self.create_task()

        started = task_manager.start_step(
            task["id"],
            0,
            conversation_id=self.conversation_id
        )
        self.assertEqual(started["status"], "in_progress")
        self.assertEqual(started["plan"][0]["status"], "in_progress")

        submitted = task_manager.submit_step_for_verification(
            task["id"],
            0,
            summary="Etap pierwszy wykonany.",
            verification_method="Sprawdzenie wyniku operacji.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )
        self.assertEqual(submitted["status"], "awaiting_verification")
        self.assertEqual(
            submitted["plan"][0]["status"],
            "awaiting_verification"
        )
        self.assertEqual(submitted["current_step"], 0)

        completed = task_manager.approve_step_verification(
            task["id"],
            0,
            rationale="Potwierdzono poprawność wyniku.",
            expected_version=submitted["version"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(completed["plan"][0]["status"], "completed")
        self.assertEqual(completed["status"], "in_progress")
        self.assertEqual(completed["current_step"], 1)

        started_second = task_manager.start_step(
            task["id"],
            1,
            conversation_id=self.conversation_id
        )
        self.assertEqual(started_second["plan"][1]["status"], "in_progress")

        submitted_second = task_manager.submit_step_for_verification(
            task["id"],
            1,
            summary="Etap drugi wykonany.",
            verification_method="Kontrola końcowego rezultatu.",
            evidence="Wynik kontroli: OK.",
            conversation_id=self.conversation_id
        )

        finished = task_manager.approve_step_verification(
            task["id"],
            1,
            rationale="Końcowy rezultat został potwierdzony.",
            expected_version=submitted_second["version"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["plan"][1]["status"], "completed")

    def test_rejected_verification_preserves_audit_and_pauses_task(self):
        task = self.create_task()
        task_manager.start_step(
            task["id"], 0, conversation_id=self.conversation_id
        )
        submitted = task_manager.submit_step_for_verification(
            task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Sprawdzenie rezultatu.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )

        rejected = task_manager.reject_step_verification(
            task["id"],
            0,
            rationale="Dowody nie potwierdzają poprawności.",
            expected_version=submitted["version"],
            conversation_id=self.conversation_id
        )

        self.assertEqual(rejected["status"], "paused")
        self.assertEqual(rejected["current_step"], 0)
        self.assertEqual(rejected["plan"][0]["status"], "pending")
        self.assertNotIn("verification", rejected["plan"][0])

        events = task_manager.list_task_events(
            task["id"], conversation_id=self.conversation_id
        )
        rejection = next(
            event for event in events
            if event["event_type"] == "step_verification_rejected"
        )
        self.assertEqual(
            rejection["event_data"]["verification"]["evidence"],
            "Wynik testu: OK."
        )
        self.assertEqual(
            rejection["event_data"]["rationale"],
            "Dowody nie potwierdzają poprawności."
        )
        self.assertEqual(rejection["event_data"]["source"], "dashboard_ui")

    def test_stale_verification_version_is_rejected(self):
        task = self.create_task()
        task_manager.start_step(
            task["id"], 0, conversation_id=self.conversation_id
        )
        submitted = task_manager.submit_step_for_verification(
            task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Sprawdzenie rezultatu.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )

        with self.assertRaises(task_manager.TaskVersionConflict):
            task_manager.approve_step_verification(
                task["id"],
                0,
                rationale="Próba zatwierdzenia nieaktualnej wersji.",
                expected_version=submitted["version"] - 1,
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["status"], "awaiting_verification")
        self.assertEqual(
            unchanged["plan"][0]["status"], "awaiting_verification"
        )

    def test_awaiting_verification_task_cannot_be_resumed(self):
        task = self.create_task()
        task_manager.start_step(
            task["id"], 0, conversation_id=self.conversation_id
        )
        task_manager.submit_step_for_verification(
            task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Sprawdzenie rezultatu.",
            evidence="Wynik testu: OK.",
            conversation_id=self.conversation_id
        )

        with self.assertRaisesRegex(ValueError, "decyzję weryfikacyjną"):
            task_manager.resume_task(
                task["id"], conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["status"], "awaiting_verification")

    def test_fail_step_requires_active_step(self):
        task = self.create_task()

        with self.assertRaises(ValueError):
            task_manager.fail_step(
                task["id"],
                0,
                "Nieoczekiwany błąd",
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["plan"][0]["status"], "pending")

    def test_failed_step_is_not_blindly_resumed(self):
        task = self.create_task()

        task_manager.start_step(
            task["id"],
            0,
            conversation_id=self.conversation_id
        )

        failed = task_manager.fail_step(
            task["id"],
            0,
            "Test awarii",
            conversation_id=self.conversation_id
        )

        self.assertEqual(failed["status"], "paused")
        self.assertEqual(failed["plan"][0]["status"], "failed")

        with self.assertRaises(ValueError):
            task_manager.resume_task(
                task["id"],
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["status"], "paused")
        self.assertEqual(unchanged["plan"][0]["status"], "failed")

    def test_task_update_cannot_change_lifecycle_status(self):
        task = self.create_task()

        with self.assertRaises(ValueError):
            task_manager.update_task(
                task_id=task["id"],
                status="completed",
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(unchanged["status"], "planned")

    def test_task_update_cannot_replace_plan(self):
        task = self.create_task()

        with self.assertRaises(ValueError):
            task_manager.update_task(
                task_id=task["id"],
                plan=[],
                conversation_id=self.conversation_id
            )

        unchanged = self.get_task(task["id"])
        self.assertEqual(len(unchanged["plan"]), 2)


if __name__ == "__main__":
    unittest.main()
