"""Tests for app/scanner.py using fake temp folders."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from app.scanner import fast_folder_size, scan_directory


class TestScanner(unittest.TestCase):
    def test_scan_directory_sizes_and_top_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "small_dir").mkdir()
            (root / "big_dir" / "nested").mkdir(parents=True)

            (root / "root_file.txt").write_bytes(b"a" * 100)
            (root / "small_dir" / "s1.bin").write_bytes(b"b" * 200)
            (root / "big_dir" / "b1.iso").write_bytes(b"c" * 2000)
            (root / "big_dir" / "nested" / "b2.zip").write_bytes(b"d" * 1500)

            res = scan_directory(root, top_n_files=2, max_workers=2)
            self.assertFalse(res.cancelled)
            self.assertEqual(res.total_size, 100 + 200 + 2000 + 1500)
            self.assertEqual(res.total_files, 4)

            # Children sorted descending by size
            self.assertEqual(res.children[0].name, "big_dir")
            self.assertEqual(res.children[0].size, 3500)

            # Top 2 largest files
            self.assertEqual(len(res.largest_files), 2)
            self.assertEqual(res.largest_files[0].name, "b1.iso")
            self.assertEqual(res.largest_files[1].name, "b2.zip")

    def test_fast_folder_size_and_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keep").mkdir()
            (root / "skip").mkdir()
            (root / "keep" / "a.bin").write_bytes(b"x" * 500)
            (root / "skip" / "b.bin").write_bytes(b"y" * 1000)

            size, files, dirs, _ = fast_folder_size(root, exclusions=[str(root / "skip")])
            self.assertEqual(size, 500)
            self.assertEqual(files, 1)

    def test_cancel_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "a" / "f.bin").write_bytes(b"z" * 100)
            cancel = threading.Event()
            cancel.set()
            res = scan_directory(root, cancel_event=cancel)
            self.assertTrue(res.cancelled)


if __name__ == "__main__":
    unittest.main()
