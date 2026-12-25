"""Central safety guard for Space Cleaner.

Every deletion decision in the application MUST pass through `validate_delete_path`
before any file or folder is deleted or moved to the Recycle Bin.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable

from app.utils import is_reparse_point


class SafetyLevel(str, Enum):
    """Risk classification for cleanable items."""

    SAFE = "SAFE"       # True temp/cache; eligible for pre-selection in One-Click Clean
    REVIEW = "REVIEW"   # Probably junk (old installers, WU cache, etc.); never pre-selected
    RISKY = "RISKY"     # Shared/system-adjacent/user data; never pre-selected, extra warning


class DeleteMode(str, Enum):
    """How a validated item is removed."""

    PERMANENT = "permanent"
    RECYCLE = "recycle"


@dataclass(frozen=True)
class SafetyDecision:
    """Result of validating a path for deletion."""

    allowed: bool
    reason: str
    normalized_path: str


# System root files that must never be deleted
PROTECTED_SYSTEM_FILENAMES = {
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
    "bootmgr",
    "bootnxt",
    "ntldr",
    "boot.ini",
}

# Specific subtrees inside C:\Windows where *contents* (not the root itself)
# are legitimate Windows temp/cache locations.
ALLOWED_WINDOWS_CACHE_ROOTS = (
    r"\windows\temp",
    r"\windows\softwaredistribution\download",
    r"\windows\minidump",
    r"\windows\livekernelreports",
    r"\windows\serviceprofiles\networkservice\appdata\local\microsoft\windows\deliveryoptimization\cache",
)

# Protected vendor/system folders inside Program Files that must never be deleted
PROTECTED_PROGRAM_SUBDIRS = {
    "common files",
    "internet explorer",
    "microsoft",
    "microsoft.net",
    "msbuild",
    "reference assemblies",
    "windows defender",
    "windows defender advanced threat protection",
    "windows mail",
    "windows media player",
    "windows nt",
    "windows photo viewer",
    "windows portable devices",
    "windows security",
    "windowsapps",
    "windowspowershell",
    "powershell",
    "dotnet",
}


def _norm(p: str | Path) -> Path:
    """Normalize a path without resolving symlinks/junctions."""
    return Path(os.path.normpath(os.path.abspath(str(p))))


def _norm_str(p: str | Path) -> str:
    return str(_norm(p)).lower()


def _is_under(path_str: str, parent_str: str) -> bool:
    """Return True if path_str is equal to or inside parent_str (both lowercased normpaths)."""
    if path_str == parent_str:
        return True
    prefix = parent_str.rstrip("\\/") + "\\"
    return path_str.startswith(prefix)


def _is_strictly_inside(path_str: str, parent_str: str) -> bool:
    """Return True if path_str is strictly inside parent_str (not equal to parent_str)."""
    prefix = parent_str.rstrip("\\/") + "\\"
    return path_str.startswith(prefix) and len(path_str) > len(prefix)


def get_protected_personal_roots() -> list[Path]:
    """Return the user profile root and standard personal folders."""
    home = _norm(Path.home())
    roots = [home]
    for sub in ("Desktop", "Documents", "Pictures", "Videos", "Music", "Downloads"):
        roots.append(_norm(home / sub))
    return roots


def validate_delete_path(
    target: str | Path,
    *,
    mode: DeleteMode = DeleteMode.RECYCLE,
    exclusions: Iterable[str] = (),
    allow_windows_cache: bool = False,
    allow_personal_file_recycle: bool = False,
    allow_program_files_leftover: bool = False,
    is_auto_clean: bool = False,
) -> SafetyDecision:
    """Validate whether `target` may be deleted under the given mode and context.

    Rules enforced:
    - Never delete symlinks, junctions, or reparse points.
    - Never delete drive roots, Windows system directories, System32, pagefile/hiberfil/swapfile,
      System Volume Information, or $Recycle.Bin.
    - Never delete .vhdx virtual disk files directly.
    - Never delete the user profile root or Desktop/Documents/Pictures/Videos/Music/Downloads folders.
    - Auto-clean (`is_auto_clean=True`) is blocked inside personal folders and Program Files.
    - User exclusions are always honored.
    """
    raw = str(target).strip()
    if not raw:
        return SafetyDecision(False, "Empty path.", "")

    norm_path = _norm(raw)
    norm_low = str(norm_path).lower()

    # 1. Drive root check (e.g. C:\, D:\)
    if norm_path.parent == norm_path or len(norm_low) <= 3:
        return SafetyDecision(False, "Drive root cannot be deleted.", str(norm_path))

    # 2. Protected system filenames anywhere at root or system dirs
    if norm_path.name.lower() in PROTECTED_SYSTEM_FILENAMES:
        return SafetyDecision(False, f"Protected system file: {norm_path.name}", str(norm_path))

    # 3. Never delete .vhdx directly (Docker / WSL2 virtual disks)
    if norm_path.suffix.lower() == ".vhdx":
        return SafetyDecision(
            False,
            "Direct deletion of .vhdx virtual disks is blocked. Use Docker/WSL commands instead.",
            str(norm_path),
        )

    # 4. Reparse point / symlink / junction check
    if norm_path.exists() and is_reparse_point(norm_path):
        return SafetyDecision(False, "Symlinks, junctions, and reparse points are never deleted.", str(norm_path))

    # Check if any parent component is a reparse point (don't traverse through junctions)
    for parent in norm_path.parents:
        if parent.parent == parent:
            break
        if parent.exists() and is_reparse_point(parent):
            return SafetyDecision(
                False,
                f"Path traverses a symlink/junction ({parent.name}); blocked for safety.",
                str(norm_path),
            )

    # 5. User exclusions
    for excl in exclusions:
        excl_str = str(excl).strip()
        if not excl_str:
            continue
        excl_low = _norm_str(excl_str)
        if _is_under(norm_low, excl_low):
            return SafetyDecision(False, f"Path is in user exclusions: {excl_str}", str(norm_path))

    # 6. System Volume Information, $Recycle.Bin, Recovery, Boot
    drive = norm_path.drive.lower()
    for sys_dir in ("system volume information", "$recycle.bin", "recovery", "boot", "config.msi"):
        sys_full = f"{drive}\\{sys_dir}"
        if _is_under(norm_low, sys_full):
            return SafetyDecision(False, f"Protected system directory: {sys_dir}", str(norm_path))

    # 7. Windows directory & System32 hard-block (with narrow cache content allowlist)
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    win_low = _norm_str(win_dir)
    if _is_under(norm_low, win_low):
        if allow_windows_cache:
            # Must be strictly inside one of the explicit Windows cache roots
            in_allowed_cache = False
            for rel_root in ALLOWED_WINDOWS_CACHE_ROOTS:
                allowed_root = f"{drive}{rel_root}"
                if _is_strictly_inside(norm_low, allowed_root):
                    in_allowed_cache = True
                    break
            if not in_allowed_cache:
                return SafetyDecision(False, "Protected Windows directory.", str(norm_path))
        else:
            return SafetyDecision(False, "Protected Windows directory.", str(norm_path))

    # 8. Program Files / Program Files (x86)
    pf_vars = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramW6432", r"C:\Program Files"),
    ]
    pf_roots = {_norm_str(p) for p in pf_vars if p}
    for pf_root in pf_roots:
        if norm_low == pf_root:
            return SafetyDecision(False, "Cannot delete Program Files root.", str(norm_path))
        if _is_strictly_inside(norm_low, pf_root):
            if is_auto_clean or not allow_program_files_leftover or mode != DeleteMode.RECYCLE:
                return SafetyDecision(
                    False,
                    "Program Files cannot be auto-cleaned or permanently deleted. Use the app's uninstaller.",
                    str(norm_path),
                )
            # Check top-level subfolder under Program Files
            rel = norm_low[len(pf_root.rstrip("\\")) + 1 :]
            top_folder = rel.split("\\", 1)[0]
            if top_folder in PROTECTED_PROGRAM_SUBDIRS:
                return SafetyDecision(
                    False,
                    f"Protected system/vendor folder in Program Files: {top_folder}",
                    str(norm_path),
                )

    # 9. User profile root and personal folders (Desktop, Documents, Pictures, Videos, Music, Downloads)
    personal_roots = get_protected_personal_roots()
    home_low = _norm_str(personal_roots[0])
    if norm_low == home_low:
        return SafetyDecision(False, "User profile root cannot be deleted.", str(norm_path))

    for p_root in personal_roots[1:]:
        p_low = _norm_str(p_root)
        if norm_low == p_low:
            return SafetyDecision(False, f"Personal folder root cannot be deleted: {p_root.name}", str(norm_path))
        if _is_strictly_inside(norm_low, p_low):
            if is_auto_clean:
                return SafetyDecision(
                    False,
                    f"Personal folder ({p_root.name}) can only be analysed, never auto-cleaned.",
                    str(norm_path),
                )
            if not allow_personal_file_recycle or mode != DeleteMode.RECYCLE:
                return SafetyDecision(
                    False,
                    f"Items inside {p_root.name} can only be moved to Recycle Bin with explicit user confirmation.",
                    str(norm_path),
                )

    return SafetyDecision(True, "Allowed", str(norm_path))
