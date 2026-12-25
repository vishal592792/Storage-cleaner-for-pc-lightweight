"""One-Click Clean page: junk categories, preview tree, confirmation, and safe deletion."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.cleaner import CleanupReport, JunkCategory, JunkItem, execute_cleanup, scan_all_junk
from app.db import Database
from app.safety import DeleteMode, SafetyLevel
from app.ui.workers import TaskWorker
from app.utils import empty_recycle_bin, format_size, format_timestamp, open_in_explorer


class CleanerPage(QWidget):
    """One-Click Clean page with safe preview, expandable categories, and Dev Folders tab."""

    cleanup_completed = Signal()

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.categories: list[JunkCategory] = []
        self._worker: TaskWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        # Header
        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("One-Click Clean")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Scan first, review every item and safety badge, then confirm before anything is deleted.")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()

        self.btn_scan = QPushButton("Scan Junk")
        self.btn_scan.setObjectName("AccentBtn")
        self.btn_scan.clicked.connect(self.start_scan)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_task)

        self.btn_select_safe = QPushButton("Select SAFE Only")
        self.btn_select_safe.clicked.connect(self.select_safe_only)
        self.btn_select_safe.setEnabled(False)

        self.btn_empty_rb = QPushButton("Empty Recycle Bin")
        self.btn_empty_rb.clicked.connect(self._empty_recycle_bin_now)

        self.btn_clean = QPushButton("Clean Selected (0 B)")
        self.btn_clean.setObjectName("PrimaryBtn")
        self.btn_clean.setEnabled(False)
        self.btn_clean.clicked.connect(self.confirm_and_clean)

        for b in (self.btn_scan, self.btn_cancel, self.btn_select_safe, self.btn_empty_rb, self.btn_clean):
            hdr.addWidget(b)
        root.addLayout(hdr)

        # Progress bar & status
        self.status_lbl = QLabel("Click 'Scan Junk' to inspect temporary files, browser/app caches, and dev caches.")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.status_lbl)
        root.addWidget(self.progress)

        # Tabs: Junk Categories vs Dev Folders
        self.tabs = QTabWidget()

        self.tree_junk = self._create_tree(["Category / Item", "Safety", "Mode", "Size", "Path / Note"])
        self.tree_junk.itemChanged.connect(self._on_item_changed)
        self.tree_junk.itemDoubleClicked.connect(self._on_double_click)
        self.tabs.addTab(self.tree_junk, "Junk Categories")

        self.tree_dev = self._create_tree(["Project / Dependency Folder", "Safety", "Last Modified", "Size", "Full Path"])
        self.tree_dev.itemChanged.connect(self._on_item_changed)
        self.tree_dev.itemDoubleClicked.connect(self._on_double_click)
        self.tabs.addTab(self.tree_dev, "Dev Folders (node_modules / .venv)")

        root.addWidget(self.tabs, 1)

    def _create_tree(self, headers: list[str]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setHeaderLabels(headers)
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(True)
        hdr = tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        tree.setColumnWidth(0, 290)
        tree.setColumnWidth(1, 85)
        tree.setColumnWidth(2, 110)
        tree.setColumnWidth(3, 100)
        return tree

    def start_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.btn_scan.setEnabled(False)
        self.btn_clean.setEnabled(False)
        self.btn_select_safe.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_lbl.setText("Starting junk scan...")

        exclusions = self.db.get_settings().get("exclusions", [])
        worker = TaskWorker(self._run_scan, exclusions)
        worker.progress.connect(lambda msg: self.status_lbl.setText(str(msg)))
        worker.finished_ok.connect(self._on_scan_done)
        worker.failed.connect(self._on_task_error)
        self._worker = worker
        worker.start()

    def _run_scan(self, exclusions: list[str]) -> list[JunkCategory]:
        assert self._worker is not None
        return scan_all_junk(
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda m: self._worker.progress.emit(m),
        )

    def cancel_task(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_lbl.setText("Cancelling...")
            self.btn_cancel.setEnabled(False)

    def _on_scan_done(self, categories: list[JunkCategory]) -> None:
        self.categories = categories
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self._populate_trees()
        total = sum(c.total_size for c in categories)
        self.db.set_summary_stat("last_junk_bytes", total)
        self.status_lbl.setText(f"Scan complete. Found {format_size(total)} across {len(categories)} categories.")
        self.btn_select_safe.setEnabled(True)
        self._update_clean_button()
        self.cleanup_completed.emit()

    def _on_task_error(self, err: str) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.status_lbl.setText("Error during operation.")
        QMessageBox.critical(self, "Error", err)

    def _safety_color(self, safety: SafetyLevel) -> QColor:
        if safety == SafetyLevel.SAFE:
            return QColor("#3fb950")
        if safety == SafetyLevel.REVIEW:
            return QColor("#d29922")
        return QColor("#f85149")

    def _populate_trees(self) -> None:
        self.tree_junk.blockSignals(True)
        self.tree_dev.blockSignals(True)
        self.tree_junk.clear()
        self.tree_dev.clear()

        for cat in self.categories:
            if cat.is_dev_folder_group:
                for item in cat.items:
                    row = QTreeWidgetItem([
                        item.name,
                        item.safety.value,
                        format_timestamp(item.mtime),
                        format_size(item.size),
                        item.path,
                    ])
                    row.setData(0, Qt.ItemDataRole.UserRole, item)
                    row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    row.setCheckState(0, Qt.CheckState.Checked if item.checked else Qt.CheckState.Unchecked)
                    row.setForeground(1, self._safety_color(item.safety))
                    self.tree_dev.addTopLevelItem(row)
                continue

            cat_node = QTreeWidgetItem([
                f"{cat.name} ({cat.item_count})",
                cat.safety.value,
                cat.delete_mode.value.capitalize(),
                format_size(cat.total_size),
                cat.description,
            ])
            cat_node.setData(0, Qt.ItemDataRole.UserRole, cat)
            cat_node.setForeground(1, self._safety_color(cat.safety))
            if cat.items:
                cat_node.setFlags(cat_node.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                any_checked = any(i.checked and not i.read_only for i in cat.items)
                all_checked = all(i.checked or i.read_only for i in cat.items) and any_checked
                cat_node.setCheckState(
                    0,
                    Qt.CheckState.Checked if all_checked else (Qt.CheckState.PartiallyChecked if any_checked else Qt.CheckState.Unchecked),
                )

            for item in cat.items:
                child = QTreeWidgetItem([
                    item.name,
                    item.safety.value,
                    "Info Only" if item.read_only else item.delete_mode.value.capitalize(),
                    format_size(item.size),
                    item.note or item.path,
                ])
                child.setData(0, Qt.ItemDataRole.UserRole, item)
                child.setForeground(1, self._safety_color(item.safety))
                if not item.read_only:
                    child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    child.setCheckState(0, Qt.CheckState.Checked if item.checked else Qt.CheckState.Unchecked)
                cat_node.addChild(child)

            self.tree_junk.addTopLevelItem(cat_node)

        self.tree_junk.blockSignals(False)
        self.tree_dev.blockSignals(False)

    def _on_item_changed(self, node: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        data = node.data(0, Qt.ItemDataRole.UserRole)
        checked = node.checkState(0) == Qt.CheckState.Checked
        if isinstance(data, JunkItem) and not data.read_only:
            data.checked = checked
        elif isinstance(data, JunkCategory):
            for i in range(node.childCount()):
                ch = node.child(i)
                ch_data = ch.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(ch_data, JunkItem) and not ch_data.read_only:
                    ch_data.checked = checked
        self._update_clean_button()

    def _on_double_click(self, node: QTreeWidgetItem) -> None:
        data = node.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(data, JunkItem) and data.path != "$RECYCLE_BIN_SPECIAL$":
            open_in_explorer(data.path)

    def select_safe_only(self) -> None:
        for cat in self.categories:
            for item in cat.items:
                item.checked = (item.safety == SafetyLevel.SAFE) and not item.read_only
        self._populate_trees()
        self._update_clean_button()

    def _selected_items(self) -> list[JunkItem]:
        out: list[JunkItem] = []
        for cat in self.categories:
            for item in cat.items:
                if item.checked and not item.read_only:
                    out.append(item)
        return out

    def _update_clean_button(self) -> None:
        sel = self._selected_items()
        total = sum(i.size for i in sel)
        self.btn_clean.setText(f"Clean Selected ({format_size(total)})")
        self.btn_clean.setEnabled(len(sel) > 0)

    def _empty_recycle_bin_now(self) -> None:
        reply = QMessageBox.question(
            self,
            "Empty Recycle Bin",
            "Permanently empty all items currently in the Windows Recycle Bin?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        ok, msg = empty_recycle_bin(confirm_ui=False)
        if ok:
            QMessageBox.information(self, "Recycle Bin", "Recycle Bin emptied.")
            self.cleanup_completed.emit()
        else:
            QMessageBox.warning(self, "Recycle Bin", msg)

    def confirm_and_clean(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        perm_bytes = sum(i.size for i in sel if i.delete_mode == DeleteMode.PERMANENT)
        rec_bytes = sum(i.size for i in sel if i.delete_mode == DeleteMode.RECYCLE)
        review_count = sum(1 for i in sel if i.safety != SafetyLevel.SAFE)

        msg_lines = [
            f"You are about to clean {len(sel)} selected items ({format_size(perm_bytes + rec_bytes)}):",
        ]
        if perm_bytes > 0:
            msg_lines.append(f"• Permanent delete (temp/cache): {format_size(perm_bytes)}")
        if rec_bytes > 0:
            msg_lines.append(f"• Move to Recycle Bin: {format_size(rec_bytes)}")
        if review_count > 0:
            msg_lines.append(f"\nNote: {review_count} REVIEW/RISKY items are included. Double-check your selection.")
        msg_lines.append("\nProceed with cleanup?")

        reply = QMessageBox.question(
            self,
            "Confirm Cleanup",
            "\n".join(msg_lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.btn_scan.setEnabled(False)
        self.btn_clean.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, len(sel))
        exclusions = self.db.get_settings().get("exclusions", [])

        worker = TaskWorker(self._run_clean, sel, exclusions)
        worker.progress.connect(self._on_clean_progress)
        worker.finished_ok.connect(self._on_clean_done)
        worker.failed.connect(self._on_task_error)
        self._worker = worker
        worker.start()

    def _run_clean(self, sel: list[JunkItem], exclusions: list[str]) -> CleanupReport:
        assert self._worker is not None
        return execute_cleanup(
            sel,
            db=self.db,
            exclusions=exclusions,
            category_label="One-Click Clean",
            progress_cb=lambda idx, tot, name: self._worker.progress.emit((idx, tot, name)),
            cancel_event=self._worker.cancel_event,
        )

    def _on_clean_progress(self, payload: tuple[int, int, str]) -> None:
        idx, tot, name = payload
        self.progress.setValue(idx)
        self.status_lbl.setText(f"Cleaning ({idx}/{tot}): {name}")

    def _on_clean_done(self, report: CleanupReport) -> None:
        self.progress.setVisible(False)
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)

        lines = [
            f"Freed: {format_size(report.freed_bytes)} ({report.deleted_count} items)",
            f"Skipped (locked / protected): {len(report.skipped)}",
        ]
        if report.recycle_note:
            lines.append("\nNote: Items moved to the Recycle Bin will free disk space once the Recycle Bin is emptied.")
        if report.skipped:
            lines.append("\nFirst skipped items:")
            for s in report.skipped[:8]:
                lines.append(f"• {s.path} — {s.reason}")

        QMessageBox.information(self, "Cleanup Complete", "\n".join(lines))
        self.cleanup_completed.emit()
        self.start_scan()
