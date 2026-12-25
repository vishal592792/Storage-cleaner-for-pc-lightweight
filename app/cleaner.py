"""Junk categories, scanner, and safe deletion engine for One-Click Clean."""

from __future__ import annotations

import glob
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from app.db import Database
from app.safety import DeleteMode, SafetyLevel, validate_delete_path
from app.scanner import fast_folder_size
from app.utils import get_recycle_bin_stats, is_reparse_point, send_to_recycle_bin_native


@dataclass
class JunkItem:
    """A single cleanable file or folder within a junk category."""

    name: str
    path: str
    size: int
    safety: SafetyLevel
    delete_mode: DeleteMode
    mtime: float = 0.0
    is_dir: bool = False
    allow_windows_cache: bool = False
    allow_personal_file_recycle: bool = False
    read_only: bool = False
    note: str = ""
    checked: bool = False


@dataclass
class JunkCategory:
    """A group of cleanable items (e.g., Browser Caches, Developer Caches)."""

    id: str
    name: str
    description: str
    safety: SafetyLevel
    delete_mode: DeleteMode
    items: list[JunkItem] = field(default_factory=list)
    read_only: bool = False
    note: str = ""
    is_dev_folder_group: bool = False
    is_recycle_bin: bool = False

    @property
    def total_size(self) -> int:
        return sum(i.size for i in self.items)

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def selected_size(self) -> int:
        return sum(i.size for i in self.items if i.checked and not i.read_only)


@dataclass
class SkippedEntry:
    """Record of an item that could not be deleted (locked, permission, or safety-blocked)."""

    path: str
    reason: str
    size: int = 0


@dataclass
class CleanupReport:
    """Summary returned after executing a cleanup."""

    requested_bytes: int
    freed_bytes: int
    deleted_count: int
    skipped: list[SkippedEntry] = field(default_factory=list)
    before_free_bytes: int = 0
    after_free_bytes: int = 0
    mode: str = "mixed"
    recycle_note: bool = False


def _env_paths() -> dict[str, Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    progdata = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    temp = Path(os.environ.get("TEMP", str(local / "Temp")))
    return {
        "home": home,
        "local": local,
        "roaming": roaming,
        "progdata": progdata,
        "windir": windir,
        "temp": temp,
    }


def _is_excluded(path: str, excl_lows: tuple[str, ...]) -> bool:
    p_low = os.path.normpath(path).lower()
    return any(p_low == e or p_low.startswith(e + "\\") for e in excl_lows)


def _scan_dir_children_as_items(
    folder: Path,
    *,
    safety: SafetyLevel,
    delete_mode: DeleteMode,
    allow_windows_cache: bool = False,
    exclusions: tuple[str, ...] = (),
    cancel_event: threading.Event | None = None,
    pattern: str | None = None,
) -> list[JunkItem]:
    """Return immediate files/subfolders inside `folder` as JunkItems."""
    items: list[JunkItem] = []
    if not folder.exists() or is_reparse_point(folder):
        return items
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if cancel_event and cancel_event.is_set():
                    break
                try:
                    if is_reparse_point(entry):
                        continue
                    if exclusions and _is_excluded(entry.path, exclusions):
                        continue
                    if pattern and not Path(entry.name).match(pattern):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        sz, _, _, mt = fast_folder_size(entry.path, cancel_event=cancel_event, exclusions=exclusions)
                        if sz > 0:
                            items.append(
                                JunkItem(
                                    name=entry.name,
                                    path=entry.path,
                                    size=sz,
                                    safety=safety,
                                    delete_mode=delete_mode,
                                    mtime=mt,
                                    is_dir=True,
                                    allow_windows_cache=allow_windows_cache,
                                    checked=(safety == SafetyLevel.SAFE),
                                )
                            )
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        if st.st_size > 0:
                            items.append(
                                JunkItem(
                                    name=entry.name,
                                    path=entry.path,
                                    size=st.st_size,
                                    safety=safety,
                                    delete_mode=delete_mode,
                                    mtime=st.st_mtime,
                                    is_dir=False,
                                    allow_windows_cache=allow_windows_cache,
                                    checked=(safety == SafetyLevel.SAFE),
                                )
                            )
                except OSError:
                    continue
    except OSError:
        pass
    return items


def _scan_cache_dirs(
    paths: list[tuple[str, Path, SafetyLevel, str]],
    *,
    delete_mode: DeleteMode,
    exclusions: tuple[str, ...] = (),
    cancel_event: threading.Event | None = None,
) -> list[JunkItem]:
    items: list[JunkItem] = []
    for label, p, safety, note in paths:
        if cancel_event and cancel_event.is_set():
            break
        if not p.exists() or is_reparse_point(p):
            continue
        if exclusions and _is_excluded(str(p), exclusions):
            continue
        sz, _, _, mt = fast_folder_size(p, cancel_event=cancel_event, exclusions=exclusions)
        if sz > 0:
            items.append(
                JunkItem(
                    name=label,
                    path=str(p),
                    size=sz,
                    safety=safety,
                    delete_mode=delete_mode,
                    mtime=mt,
                    is_dir=True,
                    note=note,
                    checked=(safety == SafetyLevel.SAFE),
                )
            )
    return items


def _find_old_installers(
    downloads_dir: Path,
    *,
    days: int = 30,
    exclusions: tuple[str, ...] = (),
    cancel_event: threading.Event | None = None,
) -> list[JunkItem]:
    items: list[JunkItem] = []
    if not downloads_dir.exists() or is_reparse_point(downloads_dir):
        return items
    cutoff = time.time() - (days * 86400)
    exts = {".exe", ".msi", ".zip"}
    try:
        with os.scandir(downloads_dir) as it:
            for entry in it:
                if cancel_event and cancel_event.is_set():
                    break
                try:
                    if is_reparse_point(entry) or not entry.is_file(follow_symlinks=False):
                        continue
                    if exclusions and _is_excluded(entry.path, exclusions):
                        continue
                    if Path(entry.name).suffix.lower() not in exts:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_mtime < cutoff and st.st_size > 0:
                        items.append(
                            JunkItem(
                                name=entry.name,
                                path=entry.path,
                                size=st.st_size,
                                safety=SafetyLevel.REVIEW,
                                delete_mode=DeleteMode.RECYCLE,
                                mtime=st.st_mtime,
                                is_dir=False,
                                allow_personal_file_recycle=True,
                                checked=False,
                                note=f"Older than {days} days in Downloads",
                            )
                        )
                except OSError:
                    continue
    except OSError:
        pass
    return items


def _find_dev_folders(
    search_roots: list[Path],
    *,
    exclusions: tuple[str, ...] = (),
    cancel_event: threading.Event | None = None,
    max_depth: int = 4,
) -> list[JunkItem]:
    """Find node_modules, .venv, and venv folders in user project directories."""
    target_names = {"node_modules", ".venv", "venv"}
    skip_dirs = {"appdata", ".git", ".hg", ".svn", "$recycle.bin", "windows"}
    items: list[JunkItem] = []
    seen: set[str] = set()

    for root in search_roots:
        if not root.exists() or is_reparse_point(root):
            continue
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            if cancel_event and cancel_event.is_set():
                break
            cur, depth = stack.pop()
            if depth > max_depth:
                continue
            if exclusions and _is_excluded(str(cur), exclusions):
                continue
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if cancel_event and cancel_event.is_set():
                            break
                        try:
                            if is_reparse_point(entry) or not entry.is_dir(follow_symlinks=False):
                                continue
                            low = entry.name.lower()
                            if low in skip_dirs:
                                continue
                            norm = os.path.normpath(entry.path).lower()
                            if norm in seen:
                                continue
                            if low in target_names:
                                seen.add(norm)
                                sz, _, _, mt = fast_folder_size(
                                    entry.path, cancel_event=cancel_event, exclusions=exclusions
                                )
                                if sz > 1_048_576:  # > 1 MB
                                    items.append(
                                        JunkItem(
                                            name=f"{cur.name}\\{entry.name}",
                                            path=entry.path,
                                            size=sz,
                                            safety=SafetyLevel.REVIEW,
                                            delete_mode=DeleteMode.RECYCLE,
                                            mtime=mt,
                                            is_dir=True,
                                            allow_personal_file_recycle=True,
                                            checked=False,
                                            note=f"Project dependency folder ({entry.name})",
                                        )
                                    )
                            elif depth + 1 <= max_depth:
                                stack.append((Path(entry.path), depth + 1))
                        except OSError:
                            continue
            except OSError:
                continue
    items.sort(key=lambda x: x.size, reverse=True)
    return items


def scan_all_junk(
    *,
    exclusions: Iterable[str] = (),
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[JunkCategory]:
    """Scan all junk categories and return populated JunkCategory objects."""
    if cancel_event is None:
        cancel_event = threading.Event()
    excl_lows = tuple(os.path.normpath(str(e)).lower() for e in exclusions if str(e).strip())
    env = _env_paths()
    categories: list[JunkCategory] = []

    def _report(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    # 1. User Temp & Windows Temp
    _report("Scanning User & Windows Temp folders...")
    temp_items = _scan_dir_children_as_items(
        env["temp"], safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
        exclusions=excl_lows, cancel_event=cancel_event,
    )
    win_temp = env["windir"] / "Temp"
    if os.path.normpath(str(win_temp)).lower() != os.path.normpath(str(env["temp"])).lower():
        temp_items.extend(
            _scan_dir_children_as_items(
                win_temp, safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
                allow_windows_cache=True, exclusions=excl_lows, cancel_event=cancel_event,
            )
        )
    categories.append(
        JunkCategory(
            id="temp",
            name="Temporary Files",
            description="Safe temporary files created by Windows and apps (%TEMP% & Windows\\Temp).",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(temp_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 2. Recycle Bin
    _report("Checking Recycle Bin...")
    rb_count, rb_size = get_recycle_bin_stats()
    rb_items: list[JunkItem] = []
    if rb_size > 0 or rb_count > 0:
        rb_items.append(
            JunkItem(
                name=f"Recycle Bin ({rb_count} items)",
                path="$RECYCLE_BIN_SPECIAL$",
                size=rb_size,
                safety=SafetyLevel.SAFE,
                delete_mode=DeleteMode.PERMANENT,
                checked=True,
                note="Empties all items currently in the Windows Recycle Bin.",
            )
        )
    categories.append(
        JunkCategory(
            id="recycle_bin",
            name="Recycle Bin",
            description="Files you already deleted to the Recycle Bin still taking up disk space.",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=rb_items,
            is_recycle_bin=True,
        )
    )

    # 3. Thumbnail, Icon & Font Caches
    _report("Scanning Thumbnail, Icon & Font caches...")
    explorer_dir = env["local"] / "Microsoft" / "Windows" / "Explorer"
    cache_items: list[JunkItem] = []
    for pat in ("thumbcache_*.db", "iconcache_*.db"):
        cache_items.extend(
            _scan_dir_children_as_items(
                explorer_dir, safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
                exclusions=excl_lows, cancel_event=cancel_event, pattern=pat,
            )
        )
    font_cache = env["local"] / "FontCache"
    cache_items.extend(
        _scan_dir_children_as_items(
            font_cache, safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
            exclusions=excl_lows, cancel_event=cancel_event,
        )
    )
    categories.append(
        JunkCategory(
            id="win_caches",
            name="Thumbnail, Icon & Font Caches",
            description="Safe Windows visual caches; rebuilt automatically when needed.",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(cache_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 4. Windows Update & Delivery Optimization Cache (REVIEW)
    _report("Scanning Windows Update & Delivery Optimization caches...")
    wu_items = _scan_dir_children_as_items(
        env["windir"] / "SoftwareDistribution" / "Download",
        safety=SafetyLevel.REVIEW, delete_mode=DeleteMode.PERMANENT,
        allow_windows_cache=True, exclusions=excl_lows, cancel_event=cancel_event,
    )
    do_dir = env["windir"] / "ServiceProfiles" / "NetworkService" / "AppData" / "Local" / "Microsoft" / "Windows" / "DeliveryOptimization" / "Cache"
    wu_items.extend(
        _scan_dir_children_as_items(
            do_dir, safety=SafetyLevel.REVIEW, delete_mode=DeleteMode.PERMANENT,
            allow_windows_cache=True, exclusions=excl_lows, cancel_event=cancel_event,
        )
    )
    categories.append(
        JunkCategory(
            id="windows_update",
            name="Windows Update & Delivery Optimization Cache",
            description="Downloaded update installers (REVIEW: safe to remove if no updates are pending; may need Admin).",
            safety=SafetyLevel.REVIEW,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(wu_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 5. Crash Dumps, Error Reports & Old Logs
    _report("Scanning Crash Dumps & Error Reports...")
    crash_items: list[JunkItem] = []
    for c_dir in (
        env["local"] / "CrashDumps",
        env["local"] / "Microsoft" / "Windows" / "WER",
        env["progdata"] / "Microsoft" / "Windows" / "WER",
    ):
        crash_items.extend(
            _scan_dir_children_as_items(
                c_dir, safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
                exclusions=excl_lows, cancel_event=cancel_event,
            )
        )
    for w_crash in (env["windir"] / "Minidump", env["windir"] / "LiveKernelReports"):
        crash_items.extend(
            _scan_dir_children_as_items(
                w_crash, safety=SafetyLevel.SAFE, delete_mode=DeleteMode.PERMANENT,
                allow_windows_cache=True, exclusions=excl_lows, cancel_event=cancel_event,
            )
        )
    categories.append(
        JunkCategory(
            id="crash_logs",
            name="Crash Dumps & Error Reports",
            description="Safe diagnostic crash dumps and Windows Error Reporting files.",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(crash_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 6. Browser Caches ONLY
    _report("Scanning Browser Caches (never passwords/history/cookies)...")
    browser_targets: list[tuple[str, Path, SafetyLevel, str]] = []
    chromium_browsers = [
        ("Chrome", env["local"] / "Google" / "Chrome" / "User Data"),
        ("Edge", env["local"] / "Microsoft" / "Edge" / "User Data"),
        ("Brave", env["local"] / "BraveSoftware" / "Brave-Browser" / "User Data"),
    ]
    for b_name, b_root in chromium_browsers:
        if b_root.exists():
            for prof in ["Default"] + [p.name for p in b_root.glob("Profile *") if p.is_dir()]:
                for sub in ("Cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache"):
                    browser_targets.append((f"{b_name} ({prof}) {sub}", b_root / prof / sub, SafetyLevel.SAFE, "Browser cache only"))
    ff_profiles = env["local"] / "Mozilla" / "Firefox" / "Profiles"
    if ff_profiles.exists():
        for prof in ff_profiles.iterdir():
            if prof.is_dir() and not is_reparse_point(prof):
                browser_targets.append((f"Firefox ({prof.name}) cache2", prof / "cache2", SafetyLevel.SAFE, "Browser cache only"))
    browser_items = _scan_cache_dirs(browser_targets, delete_mode=DeleteMode.PERMANENT, exclusions=excl_lows, cancel_event=cancel_event)
    categories.append(
        JunkCategory(
            id="browser_caches",
            name="Browser Caches",
            description="Safe cached web assets (Chrome, Edge, Brave, Firefox). Passwords, history & cookies are never touched.",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(browser_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 7. App Caches (Discord, Spotify, Teams, VS Code, Telegram, WhatsApp)
    _report("Scanning App Caches...")
    app_targets: list[tuple[str, Path, SafetyLevel, str]] = [
        ("Discord Cache", env["roaming"] / "discord" / "Cache", SafetyLevel.SAFE, "App cache"),
        ("Discord Code Cache", env["roaming"] / "discord" / "Code Cache", SafetyLevel.SAFE, "App cache"),
        ("Discord GPUCache", env["roaming"] / "discord" / "GPUCache", SafetyLevel.SAFE, "App cache"),
        ("Spotify Storage", env["local"] / "Spotify" / "Storage", SafetyLevel.SAFE, "Audio stream cache"),
        ("Spotify Browser Cache", env["local"] / "Spotify" / "Browser" / "Cache", SafetyLevel.SAFE, "App cache"),
        ("Teams Cache", env["roaming"] / "Microsoft" / "Teams" / "Cache", SafetyLevel.SAFE, "App cache"),
        ("Teams Code Cache", env["roaming"] / "Microsoft" / "Teams" / "Code Cache", SafetyLevel.SAFE, "App cache"),
        ("VS Code Cache", env["roaming"] / "Code" / "Cache", SafetyLevel.SAFE, "App cache"),
        ("VS Code CachedData", env["roaming"] / "Code" / "CachedData", SafetyLevel.SAFE, "App cache"),
        ("VS Code CachedExtensionVSIXs", env["roaming"] / "Code" / "CachedExtensionVSIXs", SafetyLevel.SAFE, "App cache"),
        ("Telegram Cache", env["roaming"] / "Telegram Desktop" / "tdata" / "user_data" / "cache", SafetyLevel.SAFE, "Media cache"),
    ]
    # WhatsApp UWP cache
    for wa in glob.glob(str(env["local"] / "Packages" / "*WhatsApp*" / "LocalCache")):
        app_targets.append(("WhatsApp LocalCache", Path(wa), SafetyLevel.SAFE, "App cache"))
    app_items = _scan_cache_dirs(app_targets, delete_mode=DeleteMode.PERMANENT, exclusions=excl_lows, cancel_event=cancel_event)
    categories.append(
        JunkCategory(
            id="app_caches",
            name="App Caches",
            description="Safe cache subfolders for Discord, Spotify, Teams, VS Code, Telegram & WhatsApp.",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(app_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 8. Developer Caches
    _report("Scanning Developer & AI Model Caches...")
    dev_targets: list[tuple[str, Path, SafetyLevel, str]] = [
        ("npm cache (Local)", env["local"] / "npm-cache", SafetyLevel.SAFE, "Re-downloaded on npm install"),
        ("npm cache (Roaming)", env["roaming"] / "npm-cache", SafetyLevel.SAFE, "Re-downloaded on npm install"),
        ("pnpm store (Local)", env["local"] / "pnpm" / "store", SafetyLevel.REVIEW, "Shared hard-linked store"),
        ("pnpm-store", env["local"] / "pnpm-store", SafetyLevel.REVIEW, "Shared hard-linked store"),
        ("Yarn Cache", env["local"] / "Yarn" / "Cache", SafetyLevel.SAFE, "Package cache"),
        ("Bun Cache", env["home"] / ".bun" / "install" / "cache", SafetyLevel.SAFE, "Package cache"),
        ("pip Cache", env["local"] / "pip" / "Cache", SafetyLevel.SAFE, "Python wheel cache"),
        ("NuGet v3 Cache", env["local"] / "NuGet" / "v3-cache", SafetyLevel.SAFE, "NuGet HTTP cache"),
        ("NuGet Packages", env["home"] / ".nuget" / "packages", SafetyLevel.REVIEW, "Global NuGet packages"),
        ("Gradle Caches", env["home"] / ".gradle" / "caches", SafetyLevel.SAFE, "Gradle build cache"),
        ("Maven Repository", env["home"] / ".m2" / "repository", SafetyLevel.REVIEW, "Local Maven artifacts"),
        ("Cargo Registry Cache", env["home"] / ".cargo" / "registry" / "cache", SafetyLevel.SAFE, "Rust crate cache"),
        ("Go Module Cache", env["home"] / "go" / "pkg" / "mod" / "cache", SafetyLevel.SAFE, "Go module cache"),
        ("Hugging Face Cache", env["home"] / ".cache" / "huggingface" / "hub", SafetyLevel.REVIEW, "AI models (expensive to re-download)"),
        ("Ollama Models", env["home"] / ".ollama" / "models", SafetyLevel.REVIEW, "Local LLM weights (expensive to re-download)"),
    ]
    dev_items = _scan_cache_dirs(dev_targets, delete_mode=DeleteMode.PERMANENT, exclusions=excl_lows, cancel_event=cancel_event)

    # Docker / WSL .vhdx (SHOW SIZE ONLY, read_only=True)
    vhdx_candidates = list(glob.glob(str(env["local"] / "Docker" / "wsl" / "**" / "*.vhdx"), recursive=True))
    vhdx_candidates.extend(glob.glob(str(env["local"] / "Packages" / "*" / "LocalState" / "*.vhdx")))
    for vp in vhdx_candidates:
        p = Path(vp)
        if p.exists() and not is_reparse_point(p):
            try:
                sz = p.stat().st_size
                if sz > 0:
                    dev_items.append(
                        JunkItem(
                            name=f"Virtual Disk: {p.parent.name}\\{p.name} [INFO ONLY]",
                            path=str(p),
                            size=sz,
                            safety=SafetyLevel.RISKY,
                            delete_mode=DeleteMode.RECYCLE,
                            mtime=p.stat().st_mtime,
                            is_dir=False,
                            read_only=True,
                            checked=False,
                            note="Never delete .vhdx directly. Clean via 'docker system prune' or 'wsl --manage'.",
                        )
                    )
            except OSError:
                pass

    categories.append(
        JunkCategory(
            id="dev_caches",
            name="Developer & AI Caches",
            description="Package manager & build caches (npm, pip, Gradle, Cargo, Hugging Face, Ollama, Docker/WSL info).",
            safety=SafetyLevel.SAFE,
            delete_mode=DeleteMode.PERMANENT,
            items=sorted(dev_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 9. Old Installers in Downloads (> 30 days, REVIEW)
    _report("Scanning Downloads for old installers (>30 days)...")
    dl_items = _find_old_installers(env["home"] / "Downloads", days=30, exclusions=excl_lows, cancel_event=cancel_event)
    categories.append(
        JunkCategory(
            id="old_installers",
            name="Old Installers in Downloads (>30 days)",
            description="REVIEW: .exe / .msi / .zip files older than 30 days in Downloads (moves to Recycle Bin).",
            safety=SafetyLevel.REVIEW,
            delete_mode=DeleteMode.RECYCLE,
            items=sorted(dl_items, key=lambda x: x.size, reverse=True),
        )
    )

    # 10. Dev Folders (node_modules, .venv, venv) in user projects
    _report("Scanning for old node_modules / .venv folders...")
    project_roots = [
        env["home"] / "Desktop",
        env["home"] / "Documents",
        env["home"] / "Projects",
        env["home"] / "source",
        env["home"] / "dev",
        env["home"] / "code",
    ]
    # Deduplicate existing roots
    unique_roots: list[Path] = []
    seen_roots: set[str] = set()
    for r in project_roots:
        nr = os.path.normpath(str(r)).lower()
        if nr not in seen_roots and r.exists():
            seen_roots.add(nr)
            unique_roots.append(r)

    dev_folder_items = _find_dev_folders(unique_roots, exclusions=excl_lows, cancel_event=cancel_event)
    categories.append(
        JunkCategory(
            id="dev_folders",
            name="Dev Folders (node_modules / .venv)",
            description="REVIEW: Dependency folders inside your projects (moves to Recycle Bin).",
            safety=SafetyLevel.REVIEW,
            delete_mode=DeleteMode.RECYCLE,
            items=dev_folder_items,
            is_dev_folder_group=True,
        )
    )

    return categories


def execute_cleanup(
    items: list[JunkItem],
    *,
    db: Database | None = None,
    exclusions: Iterable[str] = (),
    category_label: str = "One-Click Clean",
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> CleanupReport:
    """Safely delete or recycle the selected `items` after validating every path."""
    from app.utils import empty_recycle_bin

    selected = [i for i in items if i.checked and not i.read_only]
    requested_bytes = sum(i.size for i in selected)

    # Measure before free space on C:\ (or first valid drive)
    drive_root = os.path.splitdrive(selected[0].path)[0] + "\\" if selected and os.path.splitdrive(selected[0].path)[0] else "C:\\"
    try:
        before_free = shutil.disk_usage(drive_root).free
    except OSError:
        before_free = 0

    freed_bytes = 0
    deleted_count = 0
    skipped: list[SkippedEntry] = []
    deleted_paths: list[str] = []
    used_recycle = False
    used_permanent = False

    total = len(selected)
    for idx, item in enumerate(selected, start=1):
        if cancel_event and cancel_event.is_set():
            break
        if progress_cb:
            progress_cb(idx, total, item.name)

        # Special Recycle Bin item
        if item.path == "$RECYCLE_BIN_SPECIAL$":
            ok, msg = empty_recycle_bin(confirm_ui=False)
            if ok:
                freed_bytes += item.size
                deleted_count += 1
                deleted_paths.append("Recycle Bin")
                used_permanent = True
            else:
                skipped.append(SkippedEntry("Recycle Bin", msg, item.size))
            continue

        decision = validate_delete_path(
            item.path,
            mode=item.delete_mode,
            exclusions=exclusions,
            allow_windows_cache=item.allow_windows_cache,
            allow_personal_file_recycle=item.allow_personal_file_recycle,
            is_auto_clean=(item.safety == SafetyLevel.SAFE),
        )
        if not decision.allowed:
            skipped.append(SkippedEntry(item.path, f"Safety guard: {decision.reason}", item.size))
            continue

        p = Path(decision.normalized_path)
        if not p.exists():
            continue

        if item.delete_mode == DeleteMode.RECYCLE:
            used_recycle = True
            ok, msg = send_to_recycle_bin_native(p)
            if ok:
                freed_bytes += item.size
                deleted_count += 1
                deleted_paths.append(str(p))
            else:
                skipped.append(SkippedEntry(str(p), msg or "Failed to move to Recycle Bin", item.size))
        else:
            used_permanent = True
            if p.is_file() or not item.is_dir:
                try:
                    sz = p.stat().st_size
                    p.unlink()
                    freed_bytes += sz
                    deleted_count += 1
                    deleted_paths.append(str(p))
                except OSError as exc:
                    skipped.append(SkippedEntry(str(p), str(exc), item.size))
            else:
                # Delete folder contents file-by-file so locked files are skipped gracefully
                item_freed = 0
                item_skipped = 0
                for root_dir, dirs, files in os.walk(str(p), topdown=False, followlinks=False):
                    for fn in files:
                        fp = Path(root_dir) / fn
                        if is_reparse_point(fp):
                            continue
                        try:
                            fsz = fp.stat().st_size
                            fp.unlink()
                            item_freed += fsz
                        except OSError as exc:
                            item_skipped += 1
                            skipped.append(SkippedEntry(str(fp), f"In use / locked: {exc}", 0))
                    for dn in dirs:
                        dp = Path(root_dir) / dn
                        if is_reparse_point(dp):
                            continue
                        try:
                            dp.rmdir()
                        except OSError:
                            pass
                try:
                    p.rmdir()
                except OSError:
                    pass
                freed_bytes += item_freed
                if item_freed > 0 or item_skipped == 0:
                    deleted_count += 1
                    deleted_paths.append(str(p))

    try:
        after_free = shutil.disk_usage(drive_root).free
    except OSError:
        after_free = before_free

    mode_str = "mixed" if (used_recycle and used_permanent) else ("recycle" if used_recycle else "permanent")

    if db is not None:
        db.add_cleanup_record(
            category=category_label,
            mode=mode_str,
            items_count=deleted_count,
            bytes_requested=requested_bytes,
            bytes_freed=freed_bytes,
            skipped_count=len(skipped),
            before_free_bytes=before_free,
            after_free_bytes=after_free,
            details={
                "deleted_sample": deleted_paths[:50],
                "skipped_sample": [{"path": s.path, "reason": s.reason} for s in skipped[:30]],
            },
        )

    return CleanupReport(
        requested_bytes=requested_bytes,
        freed_bytes=freed_bytes,
        deleted_count=deleted_count,
        skipped=skipped,
        before_free_bytes=before_free,
        after_free_bytes=after_free,
        mode=mode_str,
        recycle_note=used_recycle,
    )
