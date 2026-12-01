import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import file_proposals as proposals


class FileProposalTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "data" / "test.db"

        self.root.joinpath("data").mkdir()

        self.root_patcher = patch.object(
            proposals, "PROJECT_ROOT", self.root
        )
        self.db_patcher = patch.object(
            proposals, "DB_PATH", self.db_path
        )

        self.root_patcher.start()
        self.db_patcher.start()

        self.addCleanup(self.root_patcher.stop)
        self.addCleanup(self.db_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_id = "conversation-A"

    def create(self, path, content):
        return proposals.create_proposal(
            conversation_id=self.conversation_id,
            path=path,
            content=content,
            summary="Test zmiany"
        )

    def test_proposal_does_not_modify_file_before_approval(self):
        target = self.root / "example.txt"
        target.write_text("stara treść")

        proposal = self.create("example.txt", "nowa treść")

        self.assertEqual(target.read_text(), "stara treść")
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(proposal["original_content"], "stara treść")

    def test_approval_updates_existing_file_and_creates_backup(self):
        target = self.root / "example.txt"
        target.write_text("stara treść")

        proposal = self.create("example.txt", "nowa treść")
        result = proposals.approve_proposal(
            proposal["id"], self.conversation_id
        )

        self.assertEqual(target.read_text(), "nowa treść")
        self.assertEqual(result["status"], "approved")

        backup = (
            self.root / "data" / "backups"
            / proposal["id"] / "example.txt"
        )
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_text(), "stara treść")

    def test_approval_creates_new_file(self):
        target = self.root / "new_file.txt"

        proposal = self.create("new_file.txt", "nowa treść")

        self.assertFalse(target.exists())

        result = proposals.approve_proposal(
            proposal["id"], self.conversation_id
        )

        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(), "nowa treść")
        self.assertEqual(result["status"], "approved")

    def test_changed_file_blocks_approval(self):
        target = self.root / "example.txt"
        target.write_text("pierwotna treść")

        proposal = self.create("example.txt", "proponowana treść")
        target.write_text("zmieniona treść")

        with self.assertRaises(RuntimeError):
            proposals.approve_proposal(
                proposal["id"], self.conversation_id
            )

        self.assertEqual(target.read_text(), "zmieniona treść")

    def test_other_conversation_cannot_approve_proposal(self):
        target = self.root / "example.txt"
        target.write_text("stara treść")

        proposal = self.create("example.txt", "nowa treść")

        with self.assertRaises(PermissionError):
            proposals.approve_proposal(
                proposal["id"], "conversation-B"
            )

        self.assertEqual(target.read_text(), "stara treść")

    def test_rejected_proposal_cannot_be_approved(self):
        target = self.root / "example.txt"
        target.write_text("stara treść")

        proposal = self.create("example.txt", "nowa treść")

        proposals.reject_proposal(
            proposal["id"], self.conversation_id
        )

        with self.assertRaises(ValueError):
            proposals.approve_proposal(
                proposal["id"], self.conversation_id
            )

        self.assertEqual(target.read_text(), "stara treść")

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.create("../outside.txt", "niedozwolona treść")

    def test_protected_database_path_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.create("data/agent.db", "niedozwolona treść")


if __name__ == "__main__":
    unittest.main()
