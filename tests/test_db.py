"""Tests for app/db.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.db import Database


class TestDatabase(unittest.TestCase):
    def test_settings_history_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            s = db.get_settings()
            self.assertEqual(s["theme"], "dark")
            s["exclusions"] = [r"C:\KeepMe"]
            db.save_settings(s)
            self.assertEqual(db.get_settings()["exclusions"], [r"C:\KeepMe"])

            rec_id = db.add_cleanup_record(
                category="Test Temp",
                mode="permanent",
                items_count=3,
                bytes_requested=1024,
                bytes_freed=1024,
                skipped_count=0,
                before_free_bytes=10000,
                after_free_bytes=11024,
                details={"deleted": ["a", "b", "c"]},
            )
            self.assertGreater(rec_id, 0)
            self.assertEqual(db.get_total_freed_bytes(), 1024)
            hist = db.get_cleanup_history()
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["details"]["deleted"], ["a", "b", "c"])

            db.save_scan_cache("C:\\Fake", 5000, 10, {"children": []})
            cached = db.load_scan_cache("c:\\fake")
            self.assertIsNotNone(cached)
            self.assertEqual(cached["total_size"], 5000)


if __name__ == "__main__":
    unittest.main()
