"""Entry point for Space Cleaner (SpaceSaathi.exe)."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from app.db import Database
from app.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Space Cleaner")
    app.setOrganizationName("SpaceSaathi")

    db = Database()
    win = MainWindow(db)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
