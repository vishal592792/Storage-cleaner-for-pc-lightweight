"""Tests for app/safety.py central safety guard."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app.safety import DeleteMode, validate_delete_path


class TestSafetyGuard(unittest.TestCase):
    def test_blocks_drive_roots(self) -> None:
        for root in (r"C:\\", r"D:\\", "C:/"):
            res = validate_delete_path(root)
            self.assertFalse(res.allowed, f"Should block drive root: {root}")

    def test_blocks_windows_and_system32(self) -> None:
        for p in (
            r"C:\Windows",
            r"C:\Windows\System32",
            r"C:\Windows\System32\kernel32.dll",
            r"C:\Windows\SysWOW64",
            r"C:\Windows\WinSxS",
        ):
            res = validate_delete_path(p, allow_windows_cache=True)
            self.assertFalse(res.allowed, f"Should block Windows path: {p}")

    def test_allows_only_windows_cache_contents_when_flagged(self) -> None:
        # Root of Windows\Temp itself must still be blocked
        self.assertFalse(validate_delete_path(r"C:\Windows\Temp", allow_windows_cache=True).allowed)
        # File inside Windows\Temp blocked without flag, allowed with flag
        sample = r"C:\Windows\Temp\test_junk.tmp"
        self.assertFalse(validate_delete_path(sample, allow_windows_cache=False).allowed)
        self.assertTrue(validate_delete_path(sample, allow_windows_cache=True).allowed)

    def test_blocks_system_files_and_sysvol(self) -> None:
        for p in (
            r"C:\pagefile.sys",
            r"C:\hiberfil.sys",
            r"C:\swapfile.sys",
            r"C:\System Volume Information",
            r"C:\System Volume Information\foo",
            r"C:\$Recycle.Bin",
        ):
            res = validate_delete_path(p)
            self.assertFalse(res.allowed, f"Should block system path: {p}")

    def test_blocks_vhdx_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vhdx = Path(tmp) / "ext4.vhdx"
            vhdx.write_bytes(b"fake")
            res = validate_delete_path(vhdx)
            self.assertFalse(res.allowed)
            self.assertIn("vhdx", res.reason.lower())

    def test_blocks_program_files(self) -> None:
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        self.assertFalse(validate_delete_path(pf).allowed)
        self.assertFalse(validate_delete_path(pf86).allowed)
        self.assertFalse(validate_delete_path(os.path.join(pf, "SomeApp", "app.exe")).allowed)
        # Protected vendor folder blocked even with leftover flag
        self.assertFalse(
            validate_delete_path(
                os.path.join(pf, "Microsoft"),
                mode=DeleteMode.RECYCLE,
                allow_program_files_leftover=True,
            ).allowed
        )
        # Non-protected leftover folder in Program Files allowed only in RECYCLE mode with explicit flag
        self.assertTrue(
            validate_delete_path(
                os.path.join(pf, "FakeUninstalledPaperclip"),
                mode=DeleteMode.RECYCLE,
                allow_program_files_leftover=True,
                is_auto_clean=False,
            ).allowed
        )
        self.assertFalse(
            validate_delete_path(
                os.path.join(pf, "FakeUninstalledPaperclip"),
                mode=DeleteMode.PERMANENT,
                allow_program_files_leftover=True,
                is_auto_clean=False,
            ).allowed
        )

    def test_blocks_personal_roots_and_auto_clean(self) -> None:
        home = Path.home()
        self.assertFalse(validate_delete_path(home).allowed)
        for folder in ("Desktop", "Documents", "Pictures", "Videos", "Music", "Downloads"):
            p = home / folder
            self.assertFalse(validate_delete_path(p).allowed)
            inside = p / "old_installer.exe"
            # Blocked for auto-clean and permanent delete
            self.assertFalse(validate_delete_path(inside, is_auto_clean=True).allowed)
            self.assertFalse(
                validate_delete_path(
                    inside,
                    mode=DeleteMode.PERMANENT,
                    allow_personal_file_recycle=True,
                ).allowed
            )
            # Allowed for explicit user-confirmed recycle
            self.assertTrue(
                validate_delete_path(
                    inside,
                    mode=DeleteMode.RECYCLE,
                    allow_personal_file_recycle=True,
                    is_auto_clean=False,
                ).allowed
            )

    def test_respects_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "keep_me" / "cache.bin"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"123")
            res = validate_delete_path(target, exclusions=[str(target.parent)])
            self.assertFalse(res.allowed)
            self.assertIn("exclusion", res.reason.lower())

    def test_allows_safe_temp_file_in_fake_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "junk.tmp"
            f.write_bytes(b"abc")
            res = validate_delete_path(f, mode=DeleteMode.PERMANENT)
            self.assertTrue(res.allowed)


if __name__ == "__main__":
    unittest.main()
