"""Orphaned leftover finder, targeted name search (e.g. 'paperclip'), and safe .reg backup."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from app.apps import _tokenize, read_installed_apps_registry
from app.db import get_app_data_dir
from app.safety import DeleteMode, SafetyLevel, validate_delete_path
from app.scanner import fast_folder_size
from app.utils import is_reparse_point, send_to_recycle_bin_native

# Shared/system vendor folders that must be marked RISKY and never pre-selected
SHARED_VENDOR_FOLDERS = {
    "microsoft", "windows", "windowsapps", "google", "mozilla", "common files",
    "package cache", "packages", "temp", "squirreltemp", "d3dscache",
    "nvidia", "nvidia corporation", "intel", "amd", "realtek", "adobe",
    "oracle", "java", "python", "programs", "crashdumps", "fontcache",
    "connecteddevicesplatform", "comms", "diagnostics", "elevateddiagnostics",
    "peerdistrep", "publishers", "speech", "virtualstore", "usoprivate",
    "spacecleaner",
}


@dataclass
class LeftoverItem:
    """An orphaned folder or search hit that may belong to uninstalled software."""

    name: str
    path: str
    size: int
    mtime: float
    safety: SafetyLevel
    reason: str
    is_dir: bool = True
    in_program_files: bool = False
    in_personal_folder: bool = False
    checked: bool = False


def find_orphaned_leftovers(
    *,
    exclusions: Iterable[str] = (),
    min_size_bytes: int = 1_048_576,  # 1 MB
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[LeftoverItem]:
    """Scan AppData, ProgramData, dot-folders, and Program Files for unclaimed folders."""
    if cancel_event is None:
        cancel_event = threading.Event()
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())

    if progress_cb:
        progress_cb("Loading installed apps list...")
    installed = read_installed_apps_registry()

    known_tokens: set[str] = set()
    known_paths: set[str] = set()
    for app in installed:
        for tok in _tokenize(app.name):
            known_tokens.add(tok)
        for tok in _tokenize(app.publisher):
            known_tokens.add(tok)
        if app.install_location:
            known_paths.add(os.path.normpath(app.install_location).lower())

    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    progdata = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    pf64 = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    scan_roots: list[tuple[Path, bool]] = [
        (local, False),
        (roaming, False),
        (progdata, False),
        (pf64, True),
        (pf86, True),
    ]

    results: list[LeftoverItem] = []
    seen: set[str] = set()

    for root, is_pf in scan_roots:
        if cancel_event.is_set():
            break
        if not root.exists() or is_reparse_point(root):
            continue
        if progress_cb:
            progress_cb(f"Checking {root}...")
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if cancel_event.is_set():
                        break
                    if not entry.is_dir(follow_symlinks=False) or is_reparse_point(entry):
                        continue
                    norm_p = os.path.normpath(entry.path).lower()
                    if norm_p in seen or norm_p in known_paths:
                        continue
                    if any(norm_p == e or norm_p.startswith(e + "\\") for e in excl_lows):
                        continue
                    seen.add(norm_p)

                    folder_low = entry.name.lower()
                    tokens = _tokenize(entry.name)
                    if any(t in known_tokens for t in tokens):
                        continue

                    sz, _, _, mt = fast_folder_size(entry.path, cancel_event=cancel_event, exclusions=excl_lows)
                    if sz < min_size_bytes:
                        continue

                    is_shared = folder_low in SHARED_VENDOR_FOLDERS or is_pf
                    safety = SafetyLevel.RISKY if is_shared else SafetyLevel.REVIEW
                    reason = (
                        f"Shared/vendor or Program Files folder not directly matched ({entry.name})"
                        if is_shared
                        else f"No installed app matches '{entry.name}'"
                    )
                    results.append(
                        LeftoverItem(
                            name=entry.name,
                            path=entry.path,
                            size=sz,
                            mtime=mt,
                            safety=safety,
                            reason=reason,
                            is_dir=True,
                            in_program_files=is_pf,
                            checked=False,
                        )
                    )
        except OSError:
            continue

    results.sort(key=lambda r: r.size, reverse=True)
    return results


def search_leftovers_by_name(
    query: str,
    *,
    exclusions: Iterable[str] = (),
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[LeftoverItem]:
    """Search user profile, AppData, ProgramData, Documents, Downloads, and Program Files for `query`."""
    q = query.strip().lower()
    if not q:
        return []
    if cancel_event is None:
        cancel_event = threading.Event()
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())

    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    progdata = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    pf64 = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    roots: list[tuple[Path, bool, bool, int]] = [
        (local, False, False, 3),
        (roaming, False, False, 3),
        (progdata, False, False, 3),
        (home / "Downloads", False, True, 3),
        (home / "Documents", False, True, 3),
        (home, False, False, 2),
        (pf64, True, False, 2),
        (pf86, True, False, 2),
    ]

    hits: list[LeftoverItem] = []
    seen: set[str] = set()

    for root, is_pf, is_personal, max_depth in roots:
        if cancel_event.is_set() or not root.exists() or is_reparse_point(root):
            continue
        if progress_cb:
            progress_cb(f"Searching for '{query}' in {root}...")
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            if cancel_event.is_set():
                break
            cur, depth = stack.pop()
            if depth > max_depth:
                continue
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if cancel_event.is_set():
                            break
                        if is_reparse_point(entry):
                            continue
                        norm_p = os.path.normpath(entry.path).lower()
                        if norm_p in seen:
                            continue
                        if any(norm_p == e or norm_p.startswith(e + "\\") for e in excl_lows):
                            continue
                        if q in entry.name.lower():
                            seen.add(norm_p)
                            if entry.is_dir(follow_symlinks=False):
                                sz, _, _, mt = fast_folder_size(entry.path, cancel_event=cancel_event, exclusions=excl_lows)
                                hits.append(
                                    LeftoverItem(
                                        name=entry.name,
                                        path=entry.path,
                                        size=sz,
                                        mtime=mt,
                                        safety=SafetyLevel.RISKY if (is_pf or is_personal) else SafetyLevel.REVIEW,
                                        reason=f"Matches '{query}'",
                                        is_dir=True,
                                        in_program_files=is_pf,
                                        in_personal_folder=is_personal,
                                        checked=False,
                                    )
                                )
                            elif entry.is_file(follow_symlinks=False):
                                st = entry.stat(follow_symlinks=False)
                                hits.append(
                                    LeftoverItem(
                                        name=entry.name,
                                        path=entry.path,
                                        size=st.st_size,
                                        mtime=st.st_mtime,
                                        safety=SafetyLevel.RISKY if (is_pf or is_personal) else SafetyLevel.REVIEW,
                                        reason=f"File matches '{query}'",
                                        is_dir=False,
                                        in_program_files=is_pf,
                                        in_personal_folder=is_personal,
                                        checked=False,
                                    )
                                )
                        elif entry.is_dir(follow_symlinks=False) and depth + 1 <= max_depth:
                            stack.append((Path(entry.path), depth + 1))
            except OSError:
                continue

    hits.sort(key=lambda h: h.size, reverse=True)
    return hits


def recycle_leftover_items(
    items: list[LeftoverItem],
    *,
    exclusions: Iterable[str] = (),
) -> tuple[int, int, list[tuple[str, str]]]:
    """Move selected leftover items to the Recycle Bin after passing the safety guard."""
    freed = 0
    deleted = 0
    skipped: list[tuple[str, str]] = []
    for item in items:
        if not item.checked:
            continue
        decision = validate_delete_path(
            item.path,
            mode=DeleteMode.RECYCLE,
            exclusions=exclusions,
            allow_personal_file_recycle=item.in_personal_folder,
            allow_program_files_leftover=item.in_program_files,
            is_auto_clean=False,
        )
        if not decision.allowed:
            skipped.append((item.path, f"Safety guard: {decision.reason}"))
            continue
        ok, msg = send_to_recycle_bin_native(decision.normalized_path)
        if ok:
            freed += item.size
            deleted += 1
        else:
            skipped.append((item.path, msg))
    return (freed, deleted, skipped)


def export_registry_backup(reg_key_path: str) -> tuple[bool, str]:
    """Export a Windows registry key to a .reg backup file before any explicit deletion."""
    backup_dir = get_app_data_dir() / "reg_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() else "_" for c in reg_key_path)[-48:]
    out_file = backup_dir / f"backup_{int(time.time())}_{safe_name}.reg"
    try:
        res = subprocess.run(
            ["reg", "export", reg_key_path, str(out_file), "/y"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0 and out_file.exists():
            return (True, str(out_file))
        return (False, res.stderr.strip() or "reg export failed")
    except Exception as exc:
        return (False, str(exc))
