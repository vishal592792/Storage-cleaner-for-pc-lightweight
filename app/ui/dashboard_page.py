"""Dashboard page: drive usage visuals, quick actions, and summary stats."""

from __future__ import annotations

import psutil
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.utils import format_size, format_timestamp


class DriveDonutWidget(QWidget):
    """Lightweight Qt-painted ring gauge for a single drive."""

    def __init__(self, percent_used: float, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.percent = max(0.0, min(100.0, percent_used))
        self.setFixedSize(88, 88)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(10, 10, 68, 68)

        # Background ring
        p.setPen(QPen(QColor("#262c36"), 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, 0, 360 * 16)

        # Used ring
        if self.percent >= 88:
            color = QColor("#f85149")
        elif self.percent >= 70:
            color = QColor("#d29922")
        else:
            color = QColor("#388bfd")
        p.setPen(QPen(color, 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        span = int(-self.percent / 100.0 * 360 * 16)
        p.drawArc(rect, 90 * 16, span)

        # Center percentage text
        p.setPen(QColor("#e6edf3"))
        f = QFont("Segoe UI", 11, QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{self.percent:.0f}%")
        p.end()


class DashboardPage(QWidget):
    """Main overview page showing drives, quick actions, and last scan summary."""

    navigate_requested = Signal(str, bool)  # (page_key, auto_start)

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("Dashboard")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        sub = QLabel("See where your storage stands and jump straight to finding lost space.")
        sub.setStyleSheet("color: #8b949e;")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        header.addLayout(title_box)
        header.addStretch()

        refresh_btn = QPushButton("Refresh Drives")
        refresh_btn.clicked.connect(self.refresh)
        header.addWidget(refresh_btn)
        root.addLayout(header)

        # Quick Actions
        actions_card = QFrame()
        actions_card.setObjectName("Card")
        actions_lay = QHBoxLayout(actions_card)
        actions_lay.setContentsMargins(16, 14, 16, 14)
        actions_lay.setSpacing(12)

        btn_junk = QPushButton("Scan Junk (One-Click)")
        btn_junk.setObjectName("PrimaryBtn")
        btn_junk.clicked.connect(lambda: self.navigate_requested.emit("cleaner", True))

        btn_analyze = QPushButton("Analyse Storage")
        btn_analyze.setObjectName("AccentBtn")
        btn_analyze.clicked.connect(lambda: self.navigate_requested.emit("analyzer", False))

        btn_leftovers = QPushButton("Find Leftovers")
        btn_leftovers.clicked.connect(lambda: self.navigate_requested.emit("leftovers", True))

        btn_recent = QPushButton("Where did my space go?")
        btn_recent.clicked.connect(lambda: self.navigate_requested.emit("recent", True))

        for b in (btn_junk, btn_analyze, btn_leftovers, btn_recent):
            b.setMinimumHeight(38)
            actions_lay.addWidget(b)
        root.addWidget(actions_card)

        # Summary cards
        summary_lay = QHBoxLayout()
        summary_lay.setSpacing(12)
        self.lbl_junk = self._make_stat_card(summary_lay, "Last Junk Found", "Not scanned yet")
        self.lbl_leftovers = self._make_stat_card(summary_lay, "Last Leftovers Found", "Not scanned yet")
        self.lbl_freed = self._make_stat_card(summary_lay, "Total Space Freed", "0 B")
        root.addLayout(summary_lay)

        # Drives section
        drives_hdr = QLabel("Storage Drives")
        drives_hdr.setStyleSheet("font-size: 15px; font-weight: 600; margin-top: 4px;")
        root.addWidget(drives_hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.drives_container = QWidget()
        self.drives_grid = QGridLayout(self.drives_container)
        self.drives_grid.setSpacing(12)
        self.drives_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.drives_container)
        root.addWidget(scroll, 1)

    def _make_stat_card(self, parent_lay: QHBoxLayout, title: str, initial: str) -> QLabel:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        t = QLabel(title)
        t.setStyleSheet("color: #8b949e; font-size: 12px;")
        val = QLabel(initial)
        val.setStyleSheet("font-size: 18px; font-weight: 700; color: #58a6ff;")
        lay.addWidget(t)
        lay.addWidget(val)
        parent_lay.addWidget(card)
        return val

    def refresh(self) -> None:
        # Update summary stats
        stats = self.db.get_summary_stats()
        if "last_junk_bytes" in stats:
            v = stats["last_junk_bytes"]["value"]
            ts = format_timestamp(stats["last_junk_bytes"]["updated_at"])
            self.lbl_junk.setText(f"{format_size(v)}  ({ts})")
        if "last_leftovers_bytes" in stats:
            v = stats["last_leftovers_bytes"]["value"]
            ts = format_timestamp(stats["last_leftovers_bytes"]["updated_at"])
            self.lbl_leftovers.setText(f"{format_size(v)}  ({ts})")
        total_freed = self.db.get_total_freed_bytes()
        self.lbl_freed.setText(format_size(total_freed))

        # Rebuild drive cards
        while self.drives_grid.count():
            item = self.drives_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        row = 0
        col = 0
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts.lower() or not part.mountpoint:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue

            card = QFrame()
            card.setObjectName("Card")
            lay = QHBoxLayout(card)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(16)

            donut = DriveDonutWidget(usage.percent)
            lay.addWidget(donut)

            info = QVBoxLayout()
            name_lbl = QLabel(f"Drive {part.mountpoint}  ({part.fstype or 'NTFS'})")
            name_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
            used_lbl = QLabel(f"Used: {format_size(usage.used)}   |   Total: {format_size(usage.total)}")
            used_lbl.setStyleSheet("color: #8b949e;")
            free_lbl = QLabel(f"Free: {format_size(usage.free)}")
            free_lbl.setStyleSheet("color: #3fb950; font-weight: 600;")

            info.addWidget(name_lbl)
            info.addWidget(used_lbl)
            info.addWidget(free_lbl)
            lay.addLayout(info, 1)

            self.drives_grid.addWidget(card, row, col)
            col += 1
            if col >= 2:
                col = 0
                row += 1
