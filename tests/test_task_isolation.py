import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import memory, task_manager, tools


class TaskIsolationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_agent.db"

        self.db_patcher = patch.object(memory, "DB_PATH", self.db_path)
        self.db_patcher.start()
        self.addCleanup(self.db_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_a = "conversation-A"
        self.conversation_b = "conversation-B"

    def create_task(self, conversation_id, title="Test task"):
        return task_manager.create_task(
            title=title,
            description="Test isolation",
            plan=[
                {"title": "Step 1", "status": "pending"},
                {"title": "Step 2", "status": "pending"},
            ],
            conversation_id=conversation_id
        )

    def test_owner_can_read_own_task(self):
        task = self.create_task(self.conversation_a)

        result = task_manager.get_task(
            task["id"],
            conversation_id=self.conversation_a
        )

        self.assertEqual(result["id"], task["id"])

    def test_other_conversation_cannot_read_task(self):
        task = self.create_task(self.conversation_a)

        result = memory.get_task(
            task["id"],
            conversation_id=self.conversation_b
        )

        self.assertIsNone(result)

        with self.assertRaises(ValueError):
            task_manager.get_task(
                task["id"],
                conversation_id=self.conversation_b
            )

    def test_other_conversation_cannot_update_task(self):
        task = self.create_task(self.conversation_a)

        with self.assertRaises(ValueError):
            task_manager.update_task(
                task_id=task["id"],
                summary="Unauthorized change",
                conversation_id=self.conversation_b
            )

        unchanged = task_manager.get_task(
            task["id"],
            conversation_id=self.conversation_a
        )
        self.assertNotEqual(unchanged["summary"], "Unauthorized change")

    def test_task_list_is_scoped_to_conversation(self):
        task_a = self.create_task(self.conversation_a, "Task A")
        task_b = self.create_task(self.conversation_b, "Task B")

        list_a = task_manager.list_tasks(
            conversation_id=self.conversation_a
        )
        list_b = task_manager.list_tasks(
            conversation_id=self.conversation_b
        )

        self.assertEqual([x["id"] for x in list_a], [task_a["id"]])
        self.assertEqual([x["id"] for x in list_b], [task_b["id"]])
        self.assertEqual(task_manager.list_tasks(), [])

    def test_task_without_owner_is_inaccessible(self):
        timestamp = "2026-11-30T00:00:00"

        with memory.connect() as db:
            db.execute(
                """
                INSERT INTO tasks (
                    id, conversation_id, title, description,
                    status, plan, current_step, summary,
                    created_at, updated_at
                )
                VALUES (?, NULL, ?, '', 'in_progress', '[]', 0, '', ?, ?)
                """,
                ("legacy-task", "Legacy task", timestamp, timestamp)
            )
            db.commit()

        self.assertIsNone(memory.get_task(
            "legacy-task",
            conversation_id=self.conversation_a
        ))

        self.assertEqual(
            task_manager.list_tasks(conversation_id=self.conversation_a),
            []
        )

        with self.assertRaises(ValueError):
            memory.update_task(
                task_id="legacy-task",
                summary="Should not work",
                conversation_id=self.conversation_a
            )

    def test_step_operations_are_scoped(self):
        task = self.create_task(self.conversation_a)

        operations = [
            lambda: task_manager.start_step(
                task["id"], 0, conversation_id=self.conversation_b
            ),
            lambda: task_manager.complete_step(
                task["id"], 0, conversation_id=self.conversation_b
            ),
            lambda: task_manager.fail_step(
                task["id"], 0, "test", conversation_id=self.conversation_b
            ),
            lambda: task_manager.resume_task(
                task["id"], conversation_id=self.conversation_b
            ),
        ]

        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaises(ValueError):
                    operation()

        unchanged = task_manager.get_task(
            task["id"],
            conversation_id=self.conversation_a
        )
        self.assertEqual(unchanged["plan"][0]["status"], "pending")

    def test_create_without_conversation_is_rejected(self):
        with self.assertRaises(ValueError):
            task_manager.create_task(title="No owner")

    def test_execute_tool_injects_trusted_context(self):
        created = tools.execute_tool(
            "task_create",
            {
                "title": "Created through tool",
                "plan": [{"title": "Step 1", "status": "pending"}]
            },
            context={"conversation_id": self.conversation_a}
        )

        self.assertTrue(created["success"])
        task_id = created["result"]["id"]

        fetched = tools.execute_tool(
            "task_get",
            {"task_id": task_id},
            context={"conversation_id": self.conversation_a}
        )

        self.assertTrue(fetched["success"])
        self.assertEqual(fetched["result"]["id"], task_id)

        with self.assertRaises(ValueError):
            tools.execute_tool(
                "task_get",
                {"task_id": task_id},
                context={"conversation_id": self.conversation_b}
            )

    def test_execute_tool_rejects_missing_context(self):
        with self.assertRaises(ValueError):
            tools.execute_tool(
                "task_list",
                {},
                context=None
            )

    def test_model_cannot_supply_conversation_id(self):
        with self.assertRaises(ValueError):
            tools.execute_tool(
                "task_get",
                {
                    "task_id": "some-task",
                    "conversation_id": self.conversation_b
                },
                context={"conversation_id": self.conversation_a}
            )

    def test_run_agent_rejects_missing_conversation_id(self):
        from core.agent import run_agent

        with self.assertRaises(ValueError):
            run_agent("Test without conversation ID")


if __name__ == "__main__":
    unittest.main()
