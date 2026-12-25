"""Installed apps discovery via Windows Uninstall registry keys + real data footprint."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore

from app.scanner import fast_folder_size
from app.utils import is_reparse_point


@dataclass
class DataFootprint:
    """A data folder matched to an installed application."""

    path: str
    size: int
    confidence: str  # "High", "Medium", "Low"
    reason: str


@dataclass
class InstalledApp:
    """An installed Windows application with program + data footprint."""

    name: str
    publisher: str
    version: str
    install_date: str
    install_location: str
    uninstall_string: str
    registry_key: str
    program_size: int
    data_size: int = 0
    confidence: str = "—"
    data_folders: list[DataFootprint] = field(default_factory=list)

    @property
    def true_total(self) -> int:
        return self.program_size + self.data_size


_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_NOISE_TOKENS = {
    "inc", "llc", "ltd", "corp", "corporation", "software", "technologies",
    "technology", "app", "application", "for", "windows", "x64", "x86",
    "64", "32", "bit", "setup", "installer", "edition", "the", "and",
}


def _tokenize(text: str) -> list[str]:
    tokens = [t for t in _TOKEN_SPLIT_RE.split(text.lower()) if len(t) >= 3 and t not in _NOISE_TOKENS]
    return tokens


def read_installed_apps_registry() -> list[InstalledApp]:
    """Read installed applications from HKLM and HKCU Uninstall registry keys (read-only)."""
    if winreg is None:
        return []

    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    seen_names: set[str] = set()
    apps: list[InstalledApp] = []

    for hkey, subkey_path in roots:
        try:
            with winreg.OpenKey(hkey, subkey_path, 0, winreg.KEY_READ) as key:
                num_subkeys = winreg.QueryInfoKey(key)[0]
                for i in range(num_subkeys):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name, 0, winreg.KEY_READ) as sk:
                            def _q(val_name: str, default: str | int = "") -> str | int:
                                try:
                                    v, _ = winreg.QueryValueEx(sk, val_name)
                                    return v
                                except OSError:
                                    return default

                            # Skip system components & updates
                            if int(_q("SystemComponent", 0) or 0) == 1:
                                continue
                            if str(_q("ReleaseType", "")).lower() in ("update", "hotfix", "security update"):
                                continue
                            name = str(_q("DisplayName", "")).strip()
                            if not name:
                                continue
                            norm_name = name.lower()
                            if norm_name in seen_names:
                                continue
                            seen_names.add(norm_name)

                            publisher = str(_q("Publisher", "")).strip()
                            version = str(_q("DisplayVersion", "")).strip()
                            install_date = str(_q("InstallDate", "")).strip()
                            install_loc = str(_q("InstallLocation", "")).strip().strip('"')
                            uninstall_str = str(_q("UninstallString", "")).strip()
                            est_kb = int(_q("EstimatedSize", 0) or 0)
                            prog_size = max(0, est_kb * 1024)

                            hive_name = "HKLM" if hkey == winreg.HKEY_LOCAL_MACHINE else "HKCU"
                            apps.append(
                                InstalledApp(
                                    name=name,
                                    publisher=publisher,
                                    version=version,
                                    install_date=install_date,
                                    install_location=install_loc,
                                    uninstall_string=uninstall_str,
                                    registry_key=f"{hive_name}\\{subkey_path}\\{sub_name}",
                                    program_size=prog_size,
                                )
                            )
                    except OSError:
                        continue
        except OSError:
            continue

    return apps


def _collect_candidate_data_dirs() -> list[tuple[str, Path]]:
    """List immediate subfolders in AppData\\Local, Roaming, ProgramData, and user dot-folders."""
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    progdata = Path(os.environ.get("ProgramData", r"C:\ProgramData"))

    candidates: list[tuple[str, Path]] = []
    for base in (local, roaming, progdata):
        if not base.exists() or is_reparse_point(base):
            continue
        try:
            with os.scandir(base) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False) and not is_reparse_point(entry):
                        candidates.append((entry.name.lower(), Path(entry.path)))
        except OSError:
            continue

    # User profile dot-folders (e.g. .vscode, .ollama, .gradle)
    if home.exists():
        try:
            with os.scandir(home) as it:
                for entry in it:
                    if entry.name.startswith(".") and entry.is_dir(follow_symlinks=False) and not is_reparse_point(entry):
                        candidates.append((entry.name.lstrip(".").lower(), Path(entry.path)))
        except OSError:
            pass

    return candidates


def scan_apps_with_footprint(
    *,
    exclusions: Iterable[str] = (),
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> list[InstalledApp]:
    """Load installed apps and measure their program + data folder sizes."""
    if cancel_event is None:
        cancel_event = threading.Event()

    if progress_cb:
        progress_cb("Reading installed apps from Windows Registry...")
    apps = read_installed_apps_registry()
    candidates = _collect_candidate_data_dirs()

    # Cache folder sizes so shared/duplicate matches aren't rescanned
    size_cache: dict[str, int] = {}

    def _get_size(path_str: str) -> int:
        low = os.path.normpath(path_str).lower()
        if low not in size_cache:
            sz, _, _, _ = fast_folder_size(path_str, cancel_event=cancel_event, exclusions=exclusions)
            size_cache[low] = sz
        return size_cache[low]

    total = len(apps)
    for idx, app in enumerate(apps, start=1):
        if cancel_event.is_set():
            break
        if progress_cb and idx % 10 == 0:
            progress_cb(f"Measuring app footprint ({idx}/{total}): {app.name}")

        # Measure real install_location size if available and registry size was 0
        if app.install_location and os.path.isdir(app.install_location) and not is_reparse_point(app.install_location):
            real_prog = _get_size(app.install_location)
            if real_prog > app.program_size:
                app.program_size = real_prog

        app_tokens = _tokenize(app.name)
        pub_tokens = _tokenize(app.publisher)
        app_compact = "".join(app_tokens)

        best_conf = "—"
        for cand_low, cand_path in candidates:
            if cancel_event.is_set():
                break
            cand_clean = "".join(_TOKEN_SPLIT_RE.split(cand_low))
            if not cand_clean:
                continue

            conf = ""
            reason = ""
            if app_compact and (cand_clean == app_compact or cand_low == app.name.lower()):
                conf = "High"
                reason = f"Exact folder name match ({cand_path.name})"
            elif app_tokens and any(tok == cand_low for tok in app_tokens if len(tok) >= 4):
                conf = "High"
                reason = f"Primary app name token match ({cand_path.name})"
            elif app_tokens and len(app_tokens[0]) >= 5 and app_tokens[0] in cand_clean:
                conf = "Medium"
                reason = f"App name substring match ({cand_path.name})"
            elif pub_tokens and any(pt == cand_low for pt in pub_tokens if len(pt) >= 5):
                conf = "Low"
                reason = f"Publisher folder match ({cand_path.name})"

            if conf:
                sz = _get_size(str(cand_path))
                if sz > 0:
                    app.data_folders.append(DataFootprint(str(cand_path), sz, conf, reason))
                    app.data_size += sz
                    if conf == "High" or (conf == "Medium" and best_conf != "High") or best_conf == "—":
                        best_conf = conf

        app.confidence = best_conf

    apps.sort(key=lambda a: a.true_total, reverse=True)
    return apps


def launch_uninstaller(uninstall_string: str) -> tuple[bool, str]:
    """Launch an application's official uninstaller."""
    cmd = uninstall_string.strip()
    if not cmd:
        return (False, "No uninstaller command registered for this app.")
    try:
        subprocess.Popen(cmd, shell=True)
        return (True, "Official uninstaller launched.")
    except Exception as exc:
        return (False, str(exc))
