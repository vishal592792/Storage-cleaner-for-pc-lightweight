"""Main window with sidebar navigation and stacked pages."""

from __future__ import annotations

import os

import psutil
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.ui.analyzer_page import AnalyzerPage
from app.ui.apps_page import AppsPage
from app.ui.cleaner_page import CleanerPage
from app.ui.dashboard_page import DashboardPage
from app.ui.history_page import HistoryPage
from app.ui.leftovers_page import LeftoversPage
from app.ui.recent_page import RecentPage
from app.ui.settings_page import SettingsPage
from app.ui.theme import DARK_QSS, LIGHT_QSS
from app.utils import format_size, is_admin


class MainWindow(QMainWindow):
    """Lightweight main window for Space Cleaner."""

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.setWindowTitle("Space Cleaner — Laptop Cleaner & Storage Analyzer")
        self.resize(1120, 720)
        self.setMinimumSize(920, 600)

        self._nav_buttons: dict[str, QPushButton] = {}
        self._page_indices: dict[str, int] = {}
        self._build_ui()
        self._apply_theme(self.db.get_settings().get("theme", "dark"))

        # Lightweight RAM monitor in sidebar footer (updates every 5s)
        self._proc = psutil.Process(os.getpid())
        self._ram_timer = QTimer(self)
        self._ram_timer.timeout.connect(self._update_ram_label)
        self._ram_timer.start(5000)
        self._update_ram_label()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(225)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(14, 18, 14, 14)
        side_lay.setSpacing(6)

        title = QLabel("Space Cleaner")
        title.setObjectName("AppTitle")
        sub = QLabel("Laptop Cleaner & Analyzer")
        sub.setObjectName("AppSubtitle")
        side_lay.addWidget(title)
        side_lay.addWidget(sub)
        side_lay.addSpacing(12)

        self.stack = QStackedWidget()

        self.dashboard_page = DashboardPage(self.db)
        self.cleaner_page = CleanerPage(self.db)
        self.analyzer_page = AnalyzerPage(self.db)
        self.apps_page = AppsPage(self.db)
        self.leftovers_page = LeftoversPage(self.db)
        self.recent_page = RecentPage(self.db)
        self.history_page = HistoryPage(self.db)
        self.settings_page = SettingsPage(self.db)

        nav_items = [
            ("dashboard", "Dashboard", self.dashboard_page),
            ("cleaner", "One-Click Clean", self.cleaner_page),
            ("analyzer", "Storage Analyzer", self.analyzer_page),
            ("apps", "Apps & Their Data", self.apps_page),
            ("leftovers", "Leftovers", self.leftovers_page),
            ("recent", "Where did my space go?", self.recent_page),
            ("history", "History", self.history_page),
            ("settings", "Settings", self.settings_page),
        ]

        for key, label, widget in nav_items:
            idx = self.stack.addWidget(widget)
            self._page_indices[key] = idx
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self.switch_page(k))
            self._nav_buttons[key] = btn
            side_lay.addWidget(btn)

        side_lay.addStretch()

        mode_text = "Admin Mode" if is_admin() else "Standard User"
        self.footer_lbl = QLabel(f"{mode_text}\nRAM: ...")
        self.footer_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        side_lay.addWidget(self.footer_lbl)

        layout.addWidget(sidebar)
        layout.addWidget(self.stack, 1)

        # Wire cross-page signals
        self.dashboard_page.navigate_requested.connect(self._on_dashboard_nav)
        self.cleaner_page.cleanup_completed.connect(self._on_cleanup_done)
        self.leftovers_page.cleanup_completed.connect(self._on_cleanup_done)
        self.apps_page.scan_leftovers_for_app.connect(self._on_app_leftovers)
        self.settings_page.theme_changed.connect(self._apply_theme)

        self.switch_page("dashboard")

    def switch_page(self, key: str) -> None:
        if key not in self._page_indices:
            return
        self.stack.setCurrentIndex(self._page_indices[key])
        for k, btn in self._nav_buttons.items():
            btn.setProperty("active", k == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if key == "dashboard":
            self.dashboard_page.refresh()
        elif key == "history":
            self.history_page.refresh()

    def _on_dashboard_nav(self, key: str, auto_start: bool) -> None:
        self.switch_page(key)
        if auto_start:
            if key == "cleaner":
                self.cleaner_page.start_scan()
            elif key == "leftovers":
                self.leftovers_page.start_scan_all()
            elif key == "recent":
                self.recent_page.start_scan()

    def _on_app_leftovers(self, app_name: str) -> None:
        self.switch_page("leftovers")
        self.leftovers_page.search_for_name(app_name)

    def _on_cleanup_done(self) -> None:
        self.dashboard_page.refresh()
        self.history_page.refresh()

    def _apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(LIGHT_QSS if theme == "light" else DARK_QSS)

    def _update_ram_label(self) -> None:
        try:
            rss = self._proc.memory_info().rss
            mode_text = "Admin Mode" if is_admin() else "Standard User"
            self.footer_lbl.setText(f"{mode_text}\nRAM: {format_size(rss)}")
        except Exception:
            pass
