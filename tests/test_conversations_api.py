import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from app import app
from core import memory


class ConversationsApiTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "conversations.db"
        patcher = patch.object(memory, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.client = app.test_client()
        self.conversation_id = str(uuid.uuid4())
        self.history = [
            {"role": "user", "content": "Przeanalizuj konfigurację Home Assistant"},
            {"role": "assistant", "content": "Jasne, sprawdzę ją."}
        ]
        memory.save_history(self.conversation_id, self.history)

    def test_list_conversations_includes_title_from_first_user_message(self):
        response = self.client.get("/api/conversations")

        self.assertEqual(response.status_code, 200)
        conversations = response.get_json()
        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["id"], self.conversation_id)
        self.assertEqual(
            conversations[0]["title"],
            "Przeanalizuj konfigurację Home Assistant"
        )

    def test_get_conversation_returns_saved_history(self):
        response = self.client.get(
            f"/api/conversations/{self.conversation_id}"
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["conversation_id"], self.conversation_id)
        self.assertEqual(data["history"], self.history)

    def test_get_conversation_rejects_invalid_id(self):
        response = self.client.get("/api/conversations/not-a-uuid")

        self.assertEqual(response.status_code, 400)

    def test_get_conversation_returns_404_for_unknown_id(self):
        response = self.client.get(
            f"/api/conversations/{uuid.uuid4()}"
        )

        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
