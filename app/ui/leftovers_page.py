"""Leftovers of Deleted Software page: orphaned folders & targeted name search (e.g. 'paperclip')."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.leftovers import (
    LeftoverItem,
    find_orphaned_leftovers,
    recycle_leftover_items,
    search_leftovers_by_name,
)
from app.safety import SafetyLevel
from app.ui.workers import TaskWorker
from app.utils import format_size, format_timestamp, open_in_explorer


class LeftoversPage(QWidget):
    """Find orphaned software folders or hunt down a specific deleted tool by name."""

    cleanup_completed = Signal()

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.items: list[LeftoverItem] = []
        self._worker: TaskWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("Leftovers of Deleted Software")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Find orphaned AppData/ProgramData/Program Files folders, or search by app name (e.g. 'paperclip').")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()
        root.addLayout(hdr)

        bar = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Type deleted app name (e.g. paperclip) to hunt its folders/files...")
        self.search_box.returnPressed.connect(self.start_name_search)

        self.btn_search = QPushButton("Search Name")
        self.btn_search.setObjectName("AccentBtn")
        self.btn_search.clicked.connect(self.start_name_search)

        self.btn_scan_all = QPushButton("Scan All Leftovers")
        self.btn_scan_all.clicked.connect(self.start_scan_all)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_task)

        self.btn_recycle = QPushButton("Move Selected to Recycle Bin (0 B)")
        self.btn_recycle.setObjectName("PrimaryBtn")
        self.btn_recycle.setEnabled(False)
        self.btn_recycle.clicked.connect(self.confirm_recycle)

        bar.addWidget(self.search_box, 1)
        bar.addWidget(self.btn_search)
        bar.addWidget(self.btn_scan_all)
        bar.addWidget(self.btn_cancel)
        bar.addWidget(self.btn_recycle)
        root.addLayout(bar)

        self.status_lbl = QLabel("Ready. Type a name to search or click 'Scan All Leftovers'.")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.status_lbl)
        root.addWidget(self.progress)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Folder / File", "Safety", "Size", "Last Modified", "Why it looks orphaned", "Full Path"])
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(0, 210)
        self.tree.setColumnWidth(1, 80)
        self.tree.setColumnWidth(2, 95)
        self.tree.setColumnWidth(3, 125)
        self.tree.setColumnWidth(4, 240)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        root.addWidget(self.tree, 1)

    def search_for_name(self, name: str) -> None:
        self.search_box.setText(name)
        self.start_name_search()

    def start_scan_all(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._begin_busy("Scanning for orphaned software folders...")
        exclusions = self.db.get_settings().get("exclusions", [])
        worker = TaskWorker(self._run_scan_all, exclusions)
        worker.progress.connect(lambda m: self.status_lbl.setText(str(m)))
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _run_scan_all(self, exclusions: list[str]) -> list[LeftoverItem]:
        assert self._worker is not None
        return find_orphaned_leftovers(
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda m: self._worker.progress.emit(m),
        )

    def start_name_search(self) -> None:
        q = self.search_box.text().strip()
        if not q:
            self.start_scan_all()
            return
        if self._worker and self._worker.isRunning():
            return
        self._begin_busy(f"Searching for '{q}' across profile, AppData, ProgramData, Downloads & Documents...")
        exclusions = self.db.get_settings().get("exclusions", [])
        worker = TaskWorker(self._run_name_search, q, exclusions)
        worker.progress.connect(lambda m: self.status_lbl.setText(str(m)))
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _run_name_search(self, q: str, exclusions: list[str]) -> list[LeftoverItem]:
        assert self._worker is not None
        return search_leftovers_by_name(
            q,
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda m: self._worker.progress.emit(m),
        )

    def _begin_busy(self, msg: str) -> None:
        self.btn_search.setEnabled(False)
        self.btn_scan_all.setEnabled(False)
        self.btn_recycle.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_lbl.setText(msg)

    def cancel_task(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)

    def _on_done(self, items: list[LeftoverItem]) -> None:
        self.items = items
        self.btn_search.setEnabled(True)
        self.btn_scan_all.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self._populate()
        total = sum(i.size for i in items)
        self.db.set_summary_stat("last_leftovers_bytes", total)
        self.status_lbl.setText(f"Found {len(items)} items totaling {format_size(total)}. Nothing is pre-selected.")
        self._update_recycle_btn()
        self.cleanup_completed.emit()

    def _on_error(self, err: str) -> None:
        self.btn_search.setEnabled(True)
        self.btn_scan_all.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Error", err)

    def _populate(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        for item in self.items:
            node = QTreeWidgetItem([
                item.name,
                item.safety.value,
                format_size(item.size),
                format_timestamp(item.mtime),
                item.reason,
                item.path,
            ])
            node.setData(0, Qt.ItemDataRole.UserRole, item)
            node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            node.setCheckState(0, Qt.CheckState.Checked if item.checked else Qt.CheckState.Unchecked)
            color = QColor("#d29922") if item.safety == SafetyLevel.REVIEW else QColor("#f85149")
            node.setForeground(1, color)
            self.tree.addTopLevelItem(node)
        self.tree.blockSignals(False)

    def _on_item_changed(self, node: QTreeWidgetItem, col: int) -> None:
        if col != 0:
            return
        item = node.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(item, LeftoverItem):
            item.checked = node.checkState(0) == Qt.CheckState.Checked
        self._update_recycle_btn()

    def _on_double_click(self, node: QTreeWidgetItem) -> None:
        item = node.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(item, LeftoverItem):
            open_in_explorer(item.path)

    def _update_recycle_btn(self) -> None:
        sel = [i for i in self.items if i.checked]
        tot = sum(i.size for i in sel)
        self.btn_recycle.setText(f"Move Selected to Recycle Bin ({format_size(tot)})")
        self.btn_recycle.setEnabled(len(sel) > 0)

    def confirm_recycle(self) -> None:
        sel = [i for i in self.items if i.checked]
        if not sel:
            return
        tot = sum(i.size for i in sel)
        risky = sum(1 for i in sel if i.safety == SafetyLevel.RISKY)
        warn = f"\n\nWARNING: {risky} item(s) are marked RISKY/shared. Make sure you no longer need them!" if risky else ""
        reply = QMessageBox.question(
            self,
            "Move Leftovers to Recycle Bin",
            f"Move {len(sel)} selected leftover item(s) ({format_size(tot)}) to the Recycle Bin?{warn}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        exclusions = self.db.get_settings().get("exclusions", [])
        freed, deleted, skipped = recycle_leftover_items(sel, exclusions=exclusions)
        self.db.add_cleanup_record(
            category="Leftovers",
            mode="recycle",
            items_count=deleted,
            bytes_requested=tot,
            bytes_freed=freed,
            skipped_count=len(skipped),
            before_free_bytes=0,
            after_free_bytes=0,
            details={"skipped": [{"path": p, "reason": r} for p, r in skipped[:20]]},
        )
        msg = f"Moved {deleted} item(s) ({format_size(freed)}) to Recycle Bin.\nEmpty the Recycle Bin to reclaim disk space."
        if skipped:
            msg += f"\n\nSkipped {len(skipped)} item(s):\n" + "\n".join(f"• {p}: {r}" for p, r in skipped[:5])
        QMessageBox.information(self, "Leftovers Cleanup", msg)
        self.cleanup_completed.emit()
        self.start_name_search() if self.search_box.text().strip() else self.start_scan_all()
