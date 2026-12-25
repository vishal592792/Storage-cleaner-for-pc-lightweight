"""Tests for app/cleaner.py using fake temp folders only."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.cleaner import JunkItem, execute_cleanup
from app.db import Database
from app.safety import DeleteMode, SafetyLevel


class TestCleaner(unittest.TestCase):
    def test_execute_cleanup_deletes_only_checked_and_logs_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / "clean.db")
            f_del = root / "delete_me.tmp"
            f_keep = root / "keep_me.tmp"
            f_ro = root / "ext4.vhdx"
            f_del.write_bytes(b"a" * 2048)
            f_keep.write_bytes(b"b" * 1024)
            f_ro.write_bytes(b"c" * 4096)

            items = [
                JunkItem("delete_me.tmp", str(f_del), 2048, SafetyLevel.SAFE, DeleteMode.PERMANENT, checked=True),
                JunkItem("keep_me.tmp", str(f_keep), 1024, SafetyLevel.SAFE, DeleteMode.PERMANENT, checked=False),
                JunkItem("ext4.vhdx", str(f_ro), 4096, SafetyLevel.RISKY, DeleteMode.RECYCLE, read_only=True, checked=True),
            ]

            report = execute_cleanup(items, db=db, category_label="UnitTest")
            self.assertFalse(f_del.exists())
            self.assertTrue(f_keep.exists())
            self.assertTrue(f_ro.exists())
            self.assertEqual(report.freed_bytes, 2048)
            self.assertEqual(report.deleted_count, 1)
            self.assertEqual(db.get_total_freed_bytes(), 2048)


if __name__ == "__main__":
    unittest.main()
