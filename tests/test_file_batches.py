import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import file_proposals as proposals
from core import file_batches as batches


class FileBatchTests(unittest.TestCase):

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

        self.conversation_id = "batch-conversation"

    def create_batch(self, files):
        return batches.create_batch(
            conversation_id=self.conversation_id,
            files=files,
            summary="Test pakietu"
        )

    def test_batch_does_not_modify_files_before_approval(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])

        self.assertEqual(first.read_text(), "stara 1")
        self.assertEqual(second.read_text(), "stara 2")
        self.assertEqual(batch["status"], "pending")

        pending = batches.list_pending_batches(self.conversation_id)
        self.assertEqual(len(pending), 1)

        files_by_path = {
            item["path"]: item
            for item in pending[0]["files"]
        }

        self.assertEqual(
            files_by_path["first.txt"]["original_content"], "stara 1"
        )
        self.assertEqual(
            files_by_path["second.txt"]["original_content"], "stara 2"
        )

    def test_approval_updates_all_files_and_creates_backups(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])

        result = batches.approve_batch(
            batch["batch_id"], self.conversation_id
        )

        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["file_count"], 2)
        self.assertEqual(first.read_text(), "nowa 1")
        self.assertEqual(second.read_text(), "nowa 2")

        backup_root = self.data_dir / "backups" / batch["batch_id"]
        self.assertEqual(
            (backup_root / "first.txt").read_text(), "stara 1"
        )
        self.assertEqual(
            (backup_root / "second.txt").read_text(), "stara 2"
        )

    def test_changed_file_blocks_entire_batch_before_writing(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])

        second.write_text("zmieniona zewnętrznie")

        with self.assertRaises(RuntimeError):
            batches.approve_batch(
                batch["batch_id"], self.conversation_id
            )

        self.assertEqual(first.read_text(), "stara 1")
        self.assertEqual(second.read_text(), "zmieniona zewnętrznie")

    def test_rejected_batch_cannot_be_approved(self):
        target = self.root / "first.txt"
        target.write_text("stara")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa"},
        ])

        batches.reject_batch(batch["batch_id"], self.conversation_id)

        with self.assertRaises(ValueError):
            batches.approve_batch(
                batch["batch_id"], self.conversation_id
            )

        self.assertEqual(target.read_text(), "stara")

    def test_other_conversation_cannot_approve_batch(self):
        target = self.root / "first.txt"
        target.write_text("stara")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa"},
        ])

        with self.assertRaises(ValueError):
            batches.approve_batch(batch["batch_id"], "other-conversation")

        self.assertEqual(target.read_text(), "stara")

    def test_duplicate_paths_are_rejected(self):
        with self.assertRaises(ValueError):
            self.create_batch([
                {"path": "first.txt", "content": "jeden"},
                {"path": "first.txt", "content": "dwa"},
            ])

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.create_batch([
                {"path": "../outside.txt", "content": "niedozwolone"},
            ])

    def test_new_files_are_removed_when_later_write_fails(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])

        original_fsync = batches._fsync_directory
        calls = {"count": 0}

        def failing_fsync(path):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("Symulowana awaria zapisu")
            return original_fsync(path)

        with patch.object(
            batches, "_fsync_directory", side_effect=failing_fsync
        ):
            with self.assertRaises(RuntimeError):
                batches.approve_batch(
                    batch["batch_id"], self.conversation_id
                )

        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

        with proposals.connect() as db:
            row = db.execute(
                "SELECT status FROM change_batches WHERE id = ?",
                (batch["batch_id"],)
            ).fetchone()

        self.assertEqual(row["status"], "failed")

    def test_existing_files_are_restored_when_later_write_fails(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])

        original_fsync = batches._fsync_directory
        calls = {"count": 0}

        def failing_fsync(path):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("Symulowana awaria zapisu")
            return original_fsync(path)

        with patch.object(
            batches, "_fsync_directory", side_effect=failing_fsync
        ):
            with self.assertRaises(RuntimeError):
                batches.approve_batch(
                    batch["batch_id"], self.conversation_id
                )

        self.assertEqual(first.read_text(), "stara 1")
        self.assertEqual(second.read_text(), "stara 2")

        with proposals.connect() as db:
            row = db.execute(
                "SELECT status FROM change_batches WHERE id = ?",
                (batch["batch_id"],)
            ).fetchone()

        self.assertEqual(row["status"], "failed")


    def test_undo_restores_original_files(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])
        batches.approve_batch(batch["batch_id"], self.conversation_id)

        result = batches.undo_batch(
            batch["batch_id"], self.conversation_id
        )

        self.assertEqual(result["status"], "undone")
        self.assertEqual(first.read_text(), "stara 1")
        self.assertEqual(second.read_text(), "stara 2")

    def test_undo_removes_files_created_by_batch(self):
        batch = self.create_batch([
            {"path": "new.txt", "content": "nowy plik"},
        ])
        batches.approve_batch(batch["batch_id"], self.conversation_id)

        target = self.root / "new.txt"
        self.assertTrue(target.exists())

        result = batches.undo_batch(
            batch["batch_id"], self.conversation_id
        )

        self.assertEqual(result["status"], "undone")
        self.assertFalse(target.exists())

    def test_undo_refuses_to_overwrite_externally_changed_file(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])
        batches.approve_batch(batch["batch_id"], self.conversation_id)

        second.write_text("zmiana zewnętrzna")

        with self.assertRaises(RuntimeError):
            batches.undo_batch(batch["batch_id"], self.conversation_id)

        self.assertEqual(first.read_text(), "nowa 1")
        self.assertEqual(second.read_text(), "zmiana zewnętrzna")

    def test_other_conversation_cannot_undo_batch(self):
        target = self.root / "first.txt"
        target.write_text("stara")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa"},
        ])
        batches.approve_batch(batch["batch_id"], self.conversation_id)

        with self.assertRaises(ValueError):
            batches.undo_batch(batch["batch_id"], "other-conversation")

        self.assertEqual(target.read_text(), "nowa")


    def test_undo_rolls_back_when_restore_fails_midway(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("stara 1")
        second.write_text("stara 2")

        batch = self.create_batch([
            {"path": "first.txt", "content": "nowa 1"},
            {"path": "second.txt", "content": "nowa 2"},
        ])
        batches.approve_batch(batch["batch_id"], self.conversation_id)

        real_replace = batches.os.replace
        calls = 0

        def fail_on_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Symulowana awaria przywracania")
            return real_replace(source, destination)

        with patch.object(
            batches.os, "replace", side_effect=fail_on_second_replace
        ):
            with self.assertRaisesRegex(
                RuntimeError, "Odtworzono stan sprzed próby cofania"
            ):
                batches.undo_batch(
                    batch["batch_id"], self.conversation_id
                )

        self.assertEqual(first.read_text(), "nowa 1")
        self.assertEqual(second.read_text(), "nowa 2")

        with proposals.connect() as db:
            row = db.execute(
                "SELECT status FROM change_batches WHERE id = ?",
                (batch["batch_id"],)
            ).fetchone()

        self.assertEqual(row["status"], "approved")


if __name__ == "__main__":
    unittest.main()
