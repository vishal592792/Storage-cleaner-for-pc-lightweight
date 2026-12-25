# Space Cleaner (`SpaceSaathi.exe`)

A lightweight Windows 11 desktop app for cleaning junk files, analyzing storage, inspecting installed apps' true data footprint, and hunting down leftover folders of uninstalled software.

Built with **Python + PySide6** for low RAM usage (~60–110 MB idle), zero background services, and fast startup.

## Features
1. **Dashboard**: Drive usage rings, quick actions, and last-scan / total-freed summary.
2. **One-Click Clean**: Scans temp files, Recycle Bin, thumbnail/icon/font caches, Windows Update cache (`REVIEW`), crash dumps, browser caches (cache only — never passwords/cookies/history), app caches (Discord, Spotify, VS Code, Teams, Telegram, WhatsApp), developer & AI caches (npm, pnpm, pip, NuGet, Gradle, Maven, Cargo, Go, Hugging Face, Ollama, Docker/WSL `.vhdx` info-only), old Downloads installers (`REVIEW`), and a separate **Dev Folders** tab (`node_modules` / `.venv`).
3. **Storage Analyzer**: Fast iterative `os.scandir` engine with max 4 worker threads, Qt-painted proportional bar, sortable folder & top-200 file tables, file type filters, folder drill-down, right-click actions, and SQLite scan caching.
4. **Apps & Their Data**: Reads `HKLM`/`HKCU` Uninstall registry keys and matches `AppData\Local`, `AppData\Roaming`, `ProgramData`, and user dot-folders with confidence (`High`/`Medium`/`Low`) to show `Program + Data = True Total`.
5. **Leftovers**: Detects orphaned folders of uninstalled software and includes a targeted name search (e.g. `paperclip`) across your profile, AppData, ProgramData, Documents, Downloads, and Program Files.
6. **Where did my space go?**: Finds folders created or modified in the last 24h / 2 days / 7 days larger than a chosen threshold (default 100 MB).
7. **History & Settings**: SQLite cleanup log with before/after free space and CSV/JSON export, dark/light theme, and user exclusions respected by every scanner and the central safety guard.

## Sensible Defaults
- **Theme**: Dark
- **Default delete mode**: Recycle Bin for leftovers/personal items; Permanent delete only for confirmed temp/cache items
- **Recent-growth window**: 2 days, minimum 100 MB
- **Admin rights**: Runs as standard user by default; never force-closes apps

## Running from Source
```powershell
pip install -r requirements.txt
python main.py
```

## Running Unit Tests
Tests use fake temporary folders only and never touch real system or personal directories:
```powershell
python -m unittest discover -s tests -v
```

## Building `SpaceSaathi.exe`
```powershell
.\build.bat
```
This creates `dist\SpaceSaathi\SpaceSaathi.exe` (one-folder mode for fast startup).
