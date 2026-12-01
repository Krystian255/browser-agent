import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from app import app
from core import file_proposals as proposals
from core import file_batches as batches


class BatchUndoApiTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.db_path = self.data_dir / "test.db"

        self.patches = [
            patch.object(proposals, "PROJECT_ROOT", self.root),
            patch.object(proposals, "DB_PATH", self.db_path),
            patch.object(batches, "PROJECT_ROOT", self.root),
            patch.object(
                batches,
                "BATCH_LOCK_PATH",
                self.data_dir / "batch_approval.lock"
            ),
        ]

        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

        self.addCleanup(self.temp_dir.cleanup)

        self.client = app.test_client()
        self.conversation_id = str(uuid.uuid4())
        self.other_conversation_id = str(uuid.uuid4())

    def create_approved_batch(self):
        target = self.root / "example.txt"
        target.write_text("stara zawartość", encoding="utf-8")

        batch = batches.create_batch(
            conversation_id=self.conversation_id,
            files=[
                {"path": "example.txt", "content": "nowa zawartość"}
            ],
            summary="Test cofania przez API"
        )

        batches.approve_batch(
            batch["batch_id"],
            self.conversation_id
        )

        return batch, target

    def test_undo_api_restores_files(self):
        batch, target = self.create_approved_batch()

        response = self.client.post(
            f"/api/batches/{batch['batch_id']}/undo",
            json={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()

        self.assertTrue(data["success"])
        self.assertEqual(data["batch"]["status"], "undone")
        self.assertEqual(target.read_text(encoding="utf-8"), "stara zawartość")

    def test_undo_api_rejects_invalid_uuid(self):
        response = self.client.post(
            "/api/batches/not-a-uuid/undo",
            json={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 400)

    def test_other_conversation_cannot_undo_batch(self):
        batch, target = self.create_approved_batch()

        response = self.client.post(
            f"/api/batches/{batch['batch_id']}/undo",
            json={"conversation_id": self.other_conversation_id}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(target.read_text(encoding="utf-8"), "nowa zawartość")


    def test_proposals_api_returns_scoped_batch_history(self):
        batch, target = self.create_approved_batch()

        response = self.client.get(
            "/api/proposals",
            query_string={"conversation_id": self.conversation_id}
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()

        self.assertIn("batch_history", data)
        self.assertEqual(len(data["batch_history"]), 1)

        history = data["batch_history"][0]
        self.assertEqual(history["id"], batch["batch_id"])
        self.assertEqual(history["status"], "approved")
        self.assertEqual(history["file_count"], 1)
        self.assertEqual(history["files"][0]["path"], "example.txt")
        self.assertNotIn("content", history["files"][0])

        other_response = self.client.get(
            "/api/proposals",
            query_string={"conversation_id": self.other_conversation_id}
        )

        self.assertEqual(other_response.status_code, 200)
        self.assertEqual(
            other_response.get_json()["batch_history"], []
        )


if __name__ == "__main__":
    unittest.main()
