"""Formatting and Windows OS helper utilities."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def format_size(num_bytes: int | float) -> str:
    """Format byte count into human-readable B / KB / MB / GB / TB string."""
    if num_bytes is None or num_bytes < 0:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            if value >= 100:
                return f"{value:.1f} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def format_timestamp(ts: float | None) -> str:
    """Format a POSIX timestamp into a readable local date/time string."""
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "—"


def is_admin() -> bool:
    """Return True if the current process has Windows Administrator privileges."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def open_in_explorer(path: str | Path) -> None:
    """Open a folder in Windows Explorer, or select a file in Explorer."""
    target = Path(path)
    if not target.exists():
        parent = target.parent
        if parent.exists():
            subprocess.Popen(["explorer", str(parent)])
        return
    if target.is_file():
        subprocess.Popen(["explorer", "/select,", str(target)])
    else:
        subprocess.Popen(["explorer", str(target)])


def get_recycle_bin_stats() -> tuple[int, int]:
    """Return (item_count, total_size_bytes) for the Windows Recycle Bin across all drives."""
    if sys.platform != "win32":
        return (0, 0)

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_ulong),
            ("i64Size", ctypes.c_longlong),
            ("i64NumItems", ctypes.c_longlong),
        ]

    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    try:
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if hr == 0:
            return (max(0, int(info.i64NumItems)), max(0, int(info.i64Size)))
    except Exception:
        pass
    return (0, 0)


def empty_recycle_bin(confirm_ui: bool = False) -> tuple[bool, str]:
    """Empty the Windows Recycle Bin. Returns (success, message)."""
    if sys.platform != "win32":
        return (False, "Recycle Bin is only supported on Windows.")
    # SHERB_NOCONFIRMATION = 0x1, SHERB_NOPROGRESSUI = 0x2, SHERB_NOSOUND = 0x4
    flags = 0x0 if confirm_ui else (0x1 | 0x2 | 0x4)
    try:
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
        # S_OK (0) or E_UNEXPECTED (-2147418113) when already empty on some systems
        if hr == 0:
            return (True, "Recycle Bin emptied.")
        return (False, f"Windows returned code 0x{hr & 0xFFFFFFFF:08X}.")
    except Exception as exc:
        return (False, str(exc))


def send_to_recycle_bin_native(path: str | Path) -> tuple[bool, str]:
    """Send a file or folder to the Windows Recycle Bin using send2trash or SHFileOperationW."""
    target = str(Path(path))
    try:
        from send2trash import send2trash
        send2trash(target)
        return (True, "")
    except ImportError:
        pass
    except Exception as exc:
        return (False, str(exc))

    if sys.platform != "win32":
        return (False, "send2trash not installed and not on Windows.")

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_bool),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    FO_DELETE = 0x0003
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_NOERRORUI = 0x0400
    FOF_SILENT = 0x0004

    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = target + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    try:
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0 and not op.fAnyOperationsAborted:
            return (True, "")
        return (False, f"SHFileOperationW failed with code {res}")
    except Exception as exc:
        return (False, str(exc))


def is_reparse_point(path_or_entry) -> bool:
    """Return True if the path or DirEntry is a symlink, junction, or Windows reparse point."""
    try:
        if hasattr(path_or_entry, "is_symlink") and path_or_entry.is_symlink():
            return True
        if hasattr(path_or_entry, "is_junction") and path_or_entry.is_junction():
            return True
        p = path_or_entry.path if hasattr(path_or_entry, "path") else str(path_or_entry)
        if sys.platform == "win32":
            FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
            if attrs != -1 and (attrs & FILE_ATTRIBUTE_REPARSE_POINT):
                return True
        st = os.lstat(p)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs & 0x0400:
            return True
    except OSError:
        return False
    return False
