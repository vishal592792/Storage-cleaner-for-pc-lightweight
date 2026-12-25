"""Cleanup History page: verifiable log of all cleanups with before/after free space and export."""

from __future__ import annotations

import csv
import json

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.utils import format_size, format_timestamp


class HistoryTableModel(QAbstractTableModel):
    HEADERS = ["Date", "Category", "Mode", "Items", "Freed", "Skipped", "Free Before", "Free After"]

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def rows(self) -> list[dict]:
        return self._rows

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
            return format_timestamp(r.get("timestamp"))
        if col == 1:
            return r.get("category", "")
        if col == 2:
            return r.get("mode", "")
        if col == 3:
            return str(r.get("items_count", 0))
        if col == 4:
            return format_size(r.get("bytes_freed", 0))
        if col == 5:
            return str(r.get("skipped_count", 0))
        if col == 6:
            bf = r.get("before_free_bytes", 0)
            return format_size(bf) if bf else "—"
        if col == 7:
            af = r.get("after_free_bytes", 0)
            return format_size(af) if af else "—"
        return None


class HistoryPage(QWidget):
    """View and export SQLite cleanup history."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("Cleanup History")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Every cleanup is logged with freed bytes and before/after free space.")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()

        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.refresh)
        btn_export = QPushButton("Export Log...")
        btn_export.setObjectName("AccentBtn")
        btn_export.clicked.connect(self._export_log)

        hdr.addWidget(btn_refresh)
        hdr.addWidget(btn_export)
        root.addLayout(hdr)

        self.model = HistoryTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

    def refresh(self) -> None:
        self.model.set_rows(self.db.get_cleanup_history())

    def _export_log(self) -> None:
        rows = self.model.rows()
        if not rows:
            QMessageBox.information(self, "Export", "No cleanup history to export yet.")
            return
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Cleanup History",
            "space_cleaner_history.csv",
            "CSV Files (*.csv);;JSON Files (*.json)",
        )
        if not path:
            return
        try:
            if path.lower().endswith(".json") or "JSON" in selected_filter:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(rows, f, indent=2)
            else:
                with open(path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(["Date", "Category", "Mode", "Items", "Bytes Freed", "Skipped", "Free Before", "Free After"])
                    for r in rows:
                        writer.writerow([
                            format_timestamp(r.get("timestamp")),
                            r.get("category"),
                            r.get("mode"),
                            r.get("items_count"),
                            r.get("bytes_freed"),
                            r.get("skipped_count"),
                            r.get("before_free_bytes"),
                            r.get("after_free_bytes"),
                        ])
            QMessageBox.information(self, "Export Complete", f"Saved cleanup history to:\n{path}")
        except OSError as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
