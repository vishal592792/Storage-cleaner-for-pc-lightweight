@echo off
setlocal
echo ============================================
echo Building Space Cleaner (SpaceSaathi.exe)
echo Mode: PyInstaller one-folder (fast startup)
echo ============================================

python -m PyInstaller --noconfirm --clean ^
    --name SpaceSaathi ^
    --windowed ^
    --onedir ^
    --exclude-module matplotlib ^
    --exclude-module tkinter ^
    --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.QtWebEngineCore ^
    --exclude-module PySide6.Qt3DCore ^
    --exclude-module PySide6.QtQuick ^
    --exclude-module PySide6.QtQml ^
    main.py

if %ERRORLEVEL% NEQ 0 (
    echo Build failed! Make sure pyinstaller is installed: pip install pyinstaller
    exit /b 1
)

echo.
echo Build succeeded!
echo Double-click: dist\SpaceSaathi\SpaceSaathi.exe
endlocal
