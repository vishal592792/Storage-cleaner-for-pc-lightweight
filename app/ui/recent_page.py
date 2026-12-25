"""'Where did my space go?' page: recent-growth finder."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.recent import RecentFolder, find_recent_growth
from app.ui.workers import TaskWorker
from app.utils import format_size, format_timestamp, open_in_explorer


class RecentTableModel(QAbstractTableModel):
    HEADERS = ["Folder Name", "Location Group", "Size", "Last Modified", "Full Path"]

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[RecentFolder] = []

    def set_rows(self, rows: list[RecentFolder]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row: int) -> RecentFolder | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        r = self._rows[index.row()]
        col = index.column()
        if col == 0:
            return r.name
        if col == 1:
            return r.root_group
        if col == 2:
            return format_size(r.size)
        if col == 3:
            return format_timestamp(r.mtime)
        if col == 4:
            return r.path
        return None


class RecentPage(QWidget):
    """'Where did my space go?' recent-growth finder."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._worker: TaskWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("Where did my space go?")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Find large folders created or modified recently across your profile, AppData, ProgramData, and Downloads.")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()
        root.addLayout(hdr)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Modified within:"))
        self.days_combo = QComboBox()
        self.days_combo.addItem("Last 24 hours", 1.0)
        self.days_combo.addItem("Last 2 days", 2.0)
        self.days_combo.addItem("Last 7 days", 7.0)
        self.days_combo.setCurrentIndex(1)

        bar.addWidget(self.days_combo)
        bar.addWidget(QLabel("Minimum size:"))
        self.size_combo = QComboBox()
        self.size_combo.addItem("50 MB", 50)
        self.size_combo.addItem("100 MB", 100)
        self.size_combo.addItem("500 MB", 500)
        self.size_combo.addItem("1 GB", 1024)
        self.size_combo.setCurrentIndex(1)
        bar.addWidget(self.size_combo)

        bar.addStretch()

        self.btn_scan = QPushButton("Find Recent Growth")
        self.btn_scan.setObjectName("AccentBtn")
        self.btn_scan.clicked.connect(self.start_scan)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_scan)

        bar.addWidget(self.btn_scan)
        bar.addWidget(self.btn_cancel)
        root.addLayout(bar)

        self.status_lbl = QLabel("Click 'Find Recent Growth' to spot what recently ate your storage.")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.status_lbl)
        root.addWidget(self.progress)

        self.model = RecentTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 130)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        root.addWidget(self.table, 1)

    def start_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.btn_scan.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)

        days = float(self.days_combo.currentData())
        min_mb = int(self.size_combo.currentData())
        exclusions = self.db.get_settings().get("exclusions", [])

        worker = TaskWorker(self._run_scan, days, min_mb * 1024 * 1024, exclusions)
        worker.progress.connect(lambda m: self.status_lbl.setText(str(m)))
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _run_scan(self, days: float, min_bytes: int, exclusions: list[str]) -> list[RecentFolder]:
        assert self._worker is not None
        return find_recent_growth(
            days=days,
            min_size_bytes=min_bytes,
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda m: self._worker.progress.emit(m),
        )

    def cancel_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)

    def _on_done(self, rows: list[RecentFolder]) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.model.set_rows(rows)
        total = sum(r.size for r in rows)
        self.status_lbl.setText(f"Found {len(rows)} recently grown folders totaling {format_size(total)}.")

    def _on_error(self, err: str) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Error", err)

    def _on_double_click(self, idx: QModelIndex) -> None:
        r = self.model.row_at(idx.row())
        if r:
            open_in_explorer(r.path)

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        r = self.model.row_at(idx.row())
        if not r:
            return
        menu = QMenu(self)
        act_open = QAction("Open in Explorer", self)
        act_copy = QAction("Copy Path", self)
        act_open.triggered.connect(lambda: open_in_explorer(r.path))
        act_copy.triggered.connect(lambda: QGuiApplication.clipboard().setText(r.path))
        menu.addAction(act_open)
        menu.addAction(act_copy)
        menu.exec(self.table.viewport().mapToGlobal(pos))
