"""Fast, lightweight, iterative folder-size scanning engine.

Uses `os.scandir` iteratively (no recursion limit issues), skips symlinks/junctions
and reparse points, respects user exclusions, uses a bounded thread pool (max 4 workers)
for top-level subdirectories, maintains a bounded min-heap for top-N largest files,
and supports cooperative cancellation and throttled progress callbacks.
"""

from __future__ import annotations

import heapq
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from app.utils import is_reparse_point


@dataclass
class FolderEntry:
    """Aggregated size and metadata for an immediate child folder (or file)."""

    name: str
    path: str
    size: int
    file_count: int
    dir_count: int
    mtime: float
    is_dir: bool = True
    percent: float = 0.0


@dataclass
class FileEntry:
    """Metadata for a single large file."""

    name: str
    path: str
    size: int
    mtime: float
    extension: str


@dataclass
class ScanResult:
    """Result of scanning a root folder or drive."""

    root_path: str
    total_size: int
    total_files: int
    total_dirs: int
    elapsed_seconds: float
    cancelled: bool
    children: list[FolderEntry] = field(default_factory=list)
    largest_files: list[FileEntry] = field(default_factory=list)
    errors: int = 0


def _is_excluded(path_low: str, excl_lows: tuple[str, ...]) -> bool:
    for ex in excl_lows:
        if path_low == ex or path_low.startswith(ex + "\\"):
            return True
    return False


def fast_folder_size(
    root: str | Path,
    *,
    cancel_event: threading.Event | None = None,
    exclusions: Iterable[str] = (),
) -> tuple[int, int, int, float]:
    """Iteratively compute (total_bytes, file_count, dir_count, latest_mtime) for a folder.

    Never follows symlinks, junctions, or reparse points.
    """
    root_path = str(root)
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())
    total_size = 0
    file_count = 0
    dir_count = 0
    latest_mtime = 0.0

    try:
        st_root = os.lstat(root_path)
        latest_mtime = st_root.st_mtime
    except OSError:
        return (0, 0, 0, 0.0)

    if is_reparse_point(root_path):
        return (0, 0, 0, latest_mtime)

    stack = [root_path]
    while stack:
        if cancel_event and cancel_event.is_set():
            break
        current = stack.pop()
        if excl_lows and _is_excluded(current.lower(), excl_lows):
            continue
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if cancel_event and cancel_event.is_set():
                        break
                    try:
                        if is_reparse_point(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            dir_count += 1
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            total_size += st.st_size
                            file_count += 1
                            if st.st_mtime > latest_mtime:
                                latest_mtime = st.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue

    return (total_size, file_count, dir_count, latest_mtime)


def scan_directory(
    root: str | Path,
    *,
    top_n_files: int = 200,
    max_workers: int = 4,
    exclusions: Iterable[str] = (),
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str, int, int], None] | None = None,
    progress_interval: float = 0.15,
) -> ScanResult:
    """Scan `root` and return immediate children sizes + top N largest files.

    `progress_cb(current_folder, scanned_bytes, scanned_files)` is throttled
    to at most once every `progress_interval` seconds.
    """
    t0 = time.perf_counter()
    root_str = os.path.normpath(str(root))
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())
    workers = max(1, min(4, int(max_workers)))

    if cancel_event is None:
        cancel_event = threading.Event()

    children: list[FolderEntry] = []
    # Min-heap of (size, counter, FileEntry) to keep top_n_files without storing all files
    heap_lock = threading.Lock()
    top_heap: list[tuple[int, int, FileEntry]] = []
    heap_counter = 0

    progress_lock = threading.Lock()
    last_report = 0.0
    shared_bytes = 0
    shared_files = 0
    shared_dirs = 0
    shared_errors = 0

    def _maybe_report(folder: str, force: bool = False) -> None:
        nonlocal last_report
        if not progress_cb:
            return
        now = time.perf_counter()
        with progress_lock:
            if force or (now - last_report) >= progress_interval:
                last_report = now
                progress_cb(folder, shared_bytes, shared_files)

    def _push_file(name: str, path: str, size: int, mtime: float) -> None:
        nonlocal heap_counter
        if top_n_files <= 0 or size <= 0:
            return
        ext = Path(name).suffix.lower()
        with heap_lock:
            if len(top_heap) < top_n_files:
                heap_counter += 1
                heapq.heappush(top_heap, (size, heap_counter, FileEntry(name, path, size, mtime, ext)))
            elif size > top_heap[0][0]:
                heap_counter += 1
                heapq.heapreplace(top_heap, (size, heap_counter, FileEntry(name, path, size, mtime, ext)))

    def _scan_subtree(sub_path: str, sub_name: str, sub_mtime: float) -> FolderEntry:
        nonlocal shared_bytes, shared_files, shared_dirs, shared_errors
        sub_size = 0
        sub_files = 0
        sub_dirs = 0
        latest_mtime = sub_mtime

        if excl_lows and _is_excluded(sub_path.lower(), excl_lows):
            return FolderEntry(sub_name, sub_path, 0, 0, 0, sub_mtime, is_dir=True)

        stack = [sub_path]
        while stack:
            if cancel_event.is_set():
                break
            current = stack.pop()
            if excl_lows and _is_excluded(current.lower(), excl_lows):
                continue
            _maybe_report(current)
            try:
                with os.scandir(current) as it:
                    batch_bytes = 0
                    batch_files = 0
                    batch_dirs = 0
                    for entry in it:
                        if cancel_event.is_set():
                            break
                        try:
                            if is_reparse_point(entry):
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                sub_dirs += 1
                                batch_dirs += 1
                                stack.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                st = entry.stat(follow_symlinks=False)
                                sz = st.st_size
                                mt = st.st_mtime
                                sub_size += sz
                                sub_files += 1
                                batch_bytes += sz
                                batch_files += 1
                                if mt > latest_mtime:
                                    latest_mtime = mt
                                _push_file(entry.name, entry.path, sz, mt)
                        except OSError:
                            with progress_lock:
                                shared_errors += 1
                    if batch_bytes or batch_files or batch_dirs:
                        with progress_lock:
                            shared_bytes += batch_bytes
                            shared_files += batch_files
                            shared_dirs += batch_dirs
            except OSError:
                with progress_lock:
                    shared_errors += 1

        return FolderEntry(
            name=sub_name,
            path=sub_path,
            size=sub_size,
            file_count=sub_files,
            dir_count=sub_dirs,
            mtime=latest_mtime,
            is_dir=True,
        )

    # Read immediate children of root
    immediate_dirs: list[tuple[str, str, float]] = []
    root_files_size = 0
    root_files_count = 0
    root_files_mtime = 0.0

    try:
        with os.scandir(root_str) as it:
            for entry in it:
                if cancel_event.is_set():
                    break
                try:
                    if is_reparse_point(entry):
                        continue
                    if excl_lows and _is_excluded(entry.path.lower(), excl_lows):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        try:
                            mt = entry.stat(follow_symlinks=False).st_mtime
                        except OSError:
                            mt = 0.0
                        immediate_dirs.append((entry.path, entry.name, mt))
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        sz = st.st_size
                        mt = st.st_mtime
                        root_files_size += sz
                        root_files_count += 1
                        if mt > root_files_mtime:
                            root_files_mtime = mt
                        with progress_lock:
                            shared_bytes += sz
                            shared_files += 1
                        _push_file(entry.name, entry.path, sz, mt)
                except OSError:
                    shared_errors += 1
    except OSError:
        shared_errors += 1

    if root_files_count > 0:
        children.append(
            FolderEntry(
                name="[Files in root folder]",
                path=root_str,
                size=root_files_size,
                file_count=root_files_count,
                dir_count=0,
                mtime=root_files_mtime,
                is_dir=False,
            )
        )

    if immediate_dirs and not cancel_event.is_set():
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_scan_subtree, d_path, d_name, d_mt)
                for d_path, d_name, d_mt in immediate_dirs
            ]
            for fut in as_completed(futures):
                if cancel_event.is_set():
                    break
                try:
                    children.append(fut.result())
                except Exception:
                    with progress_lock:
                        shared_errors += 1

    total_size = sum(c.size for c in children)
    for c in children:
        c.percent = (c.size / total_size * 100.0) if total_size > 0 else 0.0

    children.sort(key=lambda c: c.size, reverse=True)
    largest_files = [item[2] for item in sorted(top_heap, key=lambda x: x[0], reverse=True)]

    _maybe_report(root_str, force=True)

    return ScanResult(
        root_path=root_str,
        total_size=total_size,
        total_files=shared_files,
        total_dirs=shared_dirs + len(immediate_dirs),
        elapsed_seconds=time.perf_counter() - t0,
        cancelled=cancel_event.is_set(),
        children=children,
        largest_files=largest_files,
        errors=shared_errors,
    )
