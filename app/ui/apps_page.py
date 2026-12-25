"""Apps & Their Data page: true footprint (program + AppData/ProgramData) per installed app."""

from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.apps import InstalledApp, launch_uninstaller, scan_apps_with_footprint
from app.db import Database
from app.ui.workers import TaskWorker
from app.utils import format_size, open_in_explorer


class AppsTableModel(QAbstractTableModel):
    """Virtual table model for installed apps and their true storage footprint."""

    HEADERS = [
        "Application", "Publisher", "Version", "Match Confidence",
        "Program Size", "Data Size", "True Total", "Install Location",
    ]

    def __init__(self) -> None:
        super().__init__()
        self._all: list[InstalledApp] = []
        self._rows: list[InstalledApp] = []

    def set_apps(self, apps: list[InstalledApp], query: str = "") -> None:
        self._all = list(apps)
        self.apply_filter(query)

    def apply_filter(self, query: str) -> None:
        q = query.strip().lower()
        self.beginResetModel()
        if not q:
            self._rows = list(self._all)
        else:
            self._rows = [
                a for a in self._all
                if q in a.name.lower() or q in a.publisher.lower()
            ]
        self.endResetModel()

    def row_at(self, row: int) -> InstalledApp | None:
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
        a = self._rows[index.row()]
        col = index.column()
        if col == 0:
            return a.name
        if col == 1:
            return a.publisher or "—"
        if col == 2:
            return a.version or "—"
        if col == 3:
            return a.confidence
        if col == 4:
            return format_size(a.program_size)
        if col == 5:
            return format_size(a.data_size)
        if col == 6:
            return format_size(a.true_total)
        if col == 7:
            return a.install_location or "—"
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.DescendingOrder) -> None:
        rev = order == Qt.SortOrder.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        if column == 0:
            self._rows.sort(key=lambda a: a.name.lower(), reverse=rev)
        elif column == 1:
            self._rows.sort(key=lambda a: a.publisher.lower(), reverse=rev)
        elif column == 3:
            self._rows.sort(key=lambda a: a.confidence, reverse=rev)
        elif column == 4:
            self._rows.sort(key=lambda a: a.program_size, reverse=rev)
        elif column == 5:
            self._rows.sort(key=lambda a: a.data_size, reverse=rev)
        elif column == 6:
            self._rows.sort(key=lambda a: a.true_total, reverse=rev)
        self.layoutChanged.emit()


class AppsPage(QWidget):
    """Installed Apps & Their Data Footprint page."""

    scan_leftovers_for_app = Signal(str)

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
        t = QLabel("Apps & Their Data")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Shows Program size + AppData/ProgramData footprint = True Total per installed app.")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()

        self.btn_scan = QPushButton("Scan Installed Apps")
        self.btn_scan.setObjectName("AccentBtn")
        self.btn_scan.clicked.connect(self.start_scan)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_scan)

        hdr.addWidget(self.btn_scan)
        hdr.addWidget(self.btn_cancel)
        root.addLayout(hdr)

        # Search + action bar
        bar = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter apps by name or publisher...")
        self.search_box.textChanged.connect(lambda txt: self.model.apply_filter(txt))

        btn_open_inst = QPushButton("Open Install Folder")
        btn_open_inst.clicked.connect(self._open_install)

        btn_open_data = QPushButton("Open Data Folder")
        btn_open_data.clicked.connect(self._open_data)

        btn_uninst = QPushButton("Uninstall (Official)")
        btn_uninst.setObjectName("DangerBtn")
        btn_uninst.clicked.connect(self._uninstall_selected)

        btn_leftovers = QPushButton("Scan for Leftovers")
        btn_leftovers.clicked.connect(self._find_leftovers_for_selected)

        bar.addWidget(self.search_box, 1)
        bar.addWidget(btn_open_inst)
        bar.addWidget(btn_open_data)
        bar.addWidget(btn_uninst)
        bar.addWidget(btn_leftovers)
        root.addLayout(bar)

        self.status_lbl = QLabel("Click 'Scan Installed Apps' to measure true app storage.")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.status_lbl)
        root.addWidget(self.progress)

        self.model = AppsTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 230)
        self.table.setColumnWidth(1, 150)
        self.table.selectionModel().currentRowChanged.connect(self._on_row_selected)
        root.addWidget(self.table, 1)

        self.detail_lbl = QLabel("Select an app to see its matched data folders.")
        self.detail_lbl.setStyleSheet("color: #8b949e;")
        self.detail_lbl.setWordWrap(True)
        root.addWidget(self.detail_lbl)

    def start_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.btn_scan.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        exclusions = self.db.get_settings().get("exclusions", [])
        worker = TaskWorker(self._run_scan, exclusions)
        worker.progress.connect(lambda m: self.status_lbl.setText(str(m)))
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _run_scan(self, exclusions: list[str]) -> list[InstalledApp]:
        assert self._worker is not None
        return scan_apps_with_footprint(
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda m: self._worker.progress.emit(m),
        )

    def cancel_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)

    def _on_done(self, apps: list[InstalledApp]) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.model.set_apps(apps, self.search_box.text())
        self.status_lbl.setText(f"Found {len(apps)} installed applications sorted by true total size.")

    def _on_error(self, err: str) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Error", err)

    def _selected_app(self) -> InstalledApp | None:
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        return self.model.row_at(idx.row())

    def _on_row_selected(self, current: QModelIndex) -> None:
        app = self.model.row_at(current.row()) if current.isValid() else None
        if not app:
            return
        if not app.data_folders:
            self.detail_lbl.setText(f"{app.name}: No matching AppData/ProgramData folders detected.")
            return
        parts = [f"{df.path} ({format_size(df.size)}, {df.confidence})" for df in app.data_folders[:4]]
        self.detail_lbl.setText("Matched data folders: " + "  |  ".join(parts))

    def _open_install(self) -> None:
        app = self._selected_app()
        if app and app.install_location and os.path.exists(app.install_location):
            open_in_explorer(app.install_location)
        else:
            QMessageBox.information(self, "Install Folder", "No valid install location registered for this app.")

    def _open_data(self) -> None:
        app = self._selected_app()
        if app and app.data_folders:
            open_in_explorer(app.data_folders[0].path)
        else:
            QMessageBox.information(self, "Data Folder", "No matched data folder for this app.")

    def _uninstall_selected(self) -> None:
        app = self._selected_app()
        if not app:
            return
        reply = QMessageBox.question(
            self,
            "Launch Official Uninstaller",
            f"Launch the official uninstaller for '{app.name}'?\n\nAfter uninstalling, you can click 'Scan for Leftovers' to remove any orphaned data.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        ok, msg = launch_uninstaller(app.uninstall_string)
        if not ok:
            QMessageBox.warning(self, "Uninstaller", msg)

    def _find_leftovers_for_selected(self) -> None:
        app = self._selected_app()
        if app:
            self.scan_leftovers_for_app.emit(app.name)
