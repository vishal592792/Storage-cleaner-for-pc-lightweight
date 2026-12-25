"""Recent-growth finder ('Where did my space go?').

Finds folders created or modified in the last N days (e.g. 24h / 2d / 7d)
that are larger than a minimum threshold (default 100 MB) across the user
profile, AppData, ProgramData, and Downloads.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from app.scanner import fast_folder_size
from app.utils import is_reparse_point


@dataclass
class RecentFolder:
    """A recently created or modified folder exceeding the size threshold."""

    name: str
    path: str
    size: int
    mtime: float
    ctime: float
    root_group: str


def find_recent_growth(
    *,
    days: float = 2.0,
    min_size_bytes: int = 100 * 1024 * 1024,
    exclusions: Iterable[str] = (),
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[RecentFolder]:
    """Find folders modified/created within `days` and >= `min_size_bytes`."""
    if cancel_event is None:
        cancel_event = threading.Event()
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())
    cutoff = time.time() - (days * 86400.0)

    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    progdata = Path(os.environ.get("ProgramData", r"C:\ProgramData"))

    roots: list[tuple[str, Path]] = [
        ("AppData\\Local", local),
        ("AppData\\Roaming", roaming),
        ("ProgramData", progdata),
        ("Downloads", home / "Downloads"),
        ("User Profile", home),
    ]

    results: list[RecentFolder] = []
    seen: set[str] = set()

    for group_label, root in roots:
        if cancel_event.is_set() or not root.exists() or is_reparse_point(root):
            continue
        if progress_cb:
            progress_cb(f"Scanning {group_label} for recent growth...")
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if cancel_event.is_set():
                        break
                    if not entry.is_dir(follow_symlinks=False) or is_reparse_point(entry):
                        continue
                    # Skip AppData / Downloads when scanning User Profile root since they have dedicated roots
                    if group_label == "User Profile" and entry.name.lower() in ("appdata", "downloads"):
                        continue
                    norm_p = os.path.normpath(entry.path).lower()
                    if norm_p in seen:
                        continue
                    if any(norm_p == e or norm_p.startswith(e + "\\") for e in excl_lows):
                        continue
                    seen.add(norm_p)
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if max(st.st_mtime, st.st_ctime) < cutoff:
                            continue
                    except OSError:
                        continue

                    sz, _, _, latest_mt = fast_folder_size(
                        entry.path, cancel_event=cancel_event, exclusions=excl_lows
                    )
                    if sz >= min_size_bytes:
                        results.append(
                            RecentFolder(
                                name=entry.name,
                                path=entry.path,
                                size=sz,
                                mtime=max(st.st_mtime, latest_mt),
                                ctime=st.st_ctime,
                                root_group=group_label,
                            )
                        )
        except OSError:
            continue

    results.sort(key=lambda r: r.size, reverse=True)
    return results
