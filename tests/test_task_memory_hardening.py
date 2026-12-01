import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import memory


class TaskMemoryHardeningTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_memory.db"

        self.patcher = patch.object(memory, "DB_PATH", self.db_path)
        self.patcher.start()

        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_id = "memory-hardening-test"

    def create_task(self):
        return memory.create_task(
            title="Test",
            description="Test pamięci",
            conversation_id=self.conversation_id,
            plan=[
                {"title": "Etap 1", "description": "Pierwszy etap"},
                {"title": "Etap 2", "description": "Drugi etap"},
            ]
        )

    def test_new_task_has_version_zero(self):
        task = self.create_task()
        self.assertEqual(task["version"], 0)

    def test_task_creation_is_recorded_in_event_history(self):
        task = self.create_task()

        events = memory.list_task_events(
            task["id"],
            conversation_id=self.conversation_id
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "task_created")

    def test_metadata_update_does_not_change_lifecycle(self):
        task = self.create_task()

        updated = memory.update_task(
            task_id=task["id"],
            summary="Nowe podsumowanie",
            conversation_id=self.conversation_id
        )

        self.assertEqual(updated["summary"], "Nowe podsumowanie")
        self.assertEqual(updated["status"], "planned")
        self.assertEqual(updated["current_step"], 0)
        self.assertEqual(updated["version"], 0)

    def test_metadata_update_rejects_lifecycle_fields(self):
        task = self.create_task()

        with self.assertRaises((TypeError, ValueError)):
            memory.update_task(
                task_id=task["id"],
                status="completed",
                conversation_id=self.conversation_id
            )

    def test_transition_increments_version_and_records_event(self):
        task = self.create_task()

        updated = memory.transition_task(
            task_id=task["id"],
            conversation_id=self.conversation_id,
            expected_version=0,
            status="in_progress",
            plan=[
                {"title": "Etap 1", "description": "Pierwszy etap",
                 "status": "in_progress"},
                {"title": "Etap 2", "description": "Drugi etap",
                 "status": "pending"},
            ],
            current_step=0,
            summary="Rozpoczęto etap 1",
            event_type="step_started",
            event_data={"step_index": 0}
        )

        self.assertEqual(updated["version"], 1)
        self.assertEqual(updated["status"], "in_progress")

        events = memory.list_task_events(
            task["id"],
            conversation_id=self.conversation_id
        )

        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["event_type"], "step_started")

    def test_stale_version_is_rejected(self):
        task = self.create_task()

        memory.transition_task(
            task_id=task["id"],
            conversation_id=self.conversation_id,
            expected_version=0,
            status="in_progress",
            plan=[
                {"title": "Etap 1", "description": "Pierwszy etap",
                 "status": "in_progress"},
                {"title": "Etap 2", "description": "Drugi etap",
                 "status": "pending"},
            ],
            current_step=0,
            summary="Start",
            event_type="step_started",
            event_data={"step_index": 0}
        )

        with self.assertRaises(ValueError):
            memory.transition_task(
                task_id=task["id"],
                conversation_id=self.conversation_id,
                expected_version=0,
                status="completed",
                plan=[],
                current_step=2,
                summary="Nieaktualny zapis",
                event_type="task_completed",
                event_data={}
            )

        unchanged = memory.get_task(
            task["id"],
            conversation_id=self.conversation_id
        )
        self.assertEqual(unchanged["version"], 1)
        self.assertEqual(unchanged["status"], "in_progress")

    def test_event_history_cannot_be_updated_or_deleted(self):
        task = self.create_task()

        events = memory.list_task_events(
            task["id"],
            conversation_id=self.conversation_id
        )
        event_id = events[0]["id"]

        with memory.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE task_events SET event_type = ? WHERE id = ?",
                    ("tampered", event_id)
                )

            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "DELETE FROM task_events WHERE id = ?",
                    (event_id,)
                )

    def test_events_are_scoped_to_conversation(self):
        task = self.create_task()

        self.assertEqual(
            memory.list_task_events(
                task["id"],
                conversation_id="another-conversation"
            ),
            []
        )


if __name__ == "__main__":
    unittest.main()
