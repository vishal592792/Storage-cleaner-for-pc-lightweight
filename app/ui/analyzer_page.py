"""Storage Analyzer page: fast folder/file analysis, Qt treemap, drill-down, and cache."""

from __future__ import annotations

import os
from pathlib import Path

import psutil
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.safety import DeleteMode, validate_delete_path
from app.scanner import FileEntry, FolderEntry, ScanResult, scan_directory
from app.ui.workers import TaskWorker
from app.utils import format_size, format_timestamp, open_in_explorer, send_to_recycle_bin_native


_PALETTE = [
    QColor("#1f6feb"),
    QColor("#2ea043"),
    QColor("#d29922"),
    QColor("#8957e5"),
    QColor("#da3633"),
    QColor("#39c5cf"),
    QColor("#db6d28"),
    QColor("#6e7681"),
]

_TYPE_FILTERS: dict[str, set[str]] = {
    "All": set(),
    "Video (.mp4/.mkv/.avi/.mov)": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "ISO / Disk Image (.iso/.img/.vhd)": {".iso", ".img", ".vhd", ".vhdx"},
    "Archives (.zip/.rar/.7z/.tar)": {".zip", ".rar", ".7z", ".tar", ".gz", ".xz"},
    "Installers (.exe/.msi)": {".exe", ".msi", ".msix"},
}


class TreemapBarWidget(QWidget):
    """Lightweight Qt-painted proportional bar / treemap for top folders."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.items: list[FolderEntry] = []
        self.setFixedHeight(58)

    def set_items(self, items: list[FolderEntry]) -> None:
        self.items = [i for i in items if i.size > 0][:8]
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()
        p.fillRect(0, 0, w, h, QColor("#161b22"))

        total = sum(i.size for i in self.items)
        if total <= 0:
            p.setPen(QColor("#8b949e"))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Scan a drive or folder to visualize space usage")
            p.end()
            return

        x = 0.0
        for idx, item in enumerate(self.items):
            frac = item.size / total
            seg_w = max(4.0, frac * w)
            if idx == len(self.items) - 1:
                seg_w = max(0.0, w - x)
            color = _PALETTE[idx % len(_PALETTE)]
            rect = QRectF(x, 6, max(1.0, seg_w - 2), h - 12)
            p.fillRect(rect, color)
            if seg_w > 70:
                p.setPen(QColor("#ffffff"))
                label = f"{item.name} ({item.percent:.1f}%)"
                p.drawText(rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            x += seg_w
        p.end()


class FolderTableModel(QAbstractTableModel):
    """Virtual table model for folder entries (handles thousands of rows smoothly)."""

    HEADERS = ["Name", "Size", "% of Parent", "Files", "Last Modified", "Full Path"]

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[FolderEntry] = []

    def set_rows(self, rows: list[FolderEntry]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row: int) -> FolderEntry | None:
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
            return format_size(r.size)
        if col == 2:
            return f"{r.percent:.1f}%"
        if col == 3:
            return f"{r.file_count:,}"
        if col == 4:
            return format_timestamp(r.mtime)
        if col == 5:
            return r.path
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.DescendingOrder) -> None:
        reverse = order == Qt.SortOrder.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        if column == 0:
            self._rows.sort(key=lambda x: x.name.lower(), reverse=reverse)
        elif column in (1, 2):
            self._rows.sort(key=lambda x: x.size, reverse=reverse)
        elif column == 3:
            self._rows.sort(key=lambda x: x.file_count, reverse=reverse)
        elif column == 4:
            self._rows.sort(key=lambda x: x.mtime, reverse=reverse)
        elif column == 5:
            self._rows.sort(key=lambda x: x.path.lower(), reverse=reverse)
        self.layoutChanged.emit()


class FileTableModel(QAbstractTableModel):
    """Virtual table model for top 200 largest files."""

    HEADERS = ["File Name", "Size", "Type", "Last Modified", "Full Path"]

    def __init__(self) -> None:
        super().__init__()
        self._all_rows: list[FileEntry] = []
        self._rows: list[FileEntry] = []

    def set_rows(self, rows: list[FileEntry], filter_key: str = "All") -> None:
        self._all_rows = list(rows)
        self.apply_filter(filter_key)

    def apply_filter(self, filter_key: str) -> None:
        self.beginResetModel()
        exts = _TYPE_FILTERS.get(filter_key, set())
        if not exts:
            self._rows = list(self._all_rows)
        else:
            self._rows = [f for f in self._all_rows if f.extension in exts]
        self.endResetModel()

    def row_at(self, row: int) -> FileEntry | None:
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
            return format_size(r.size)
        if col == 2:
            return r.extension or "—"
        if col == 3:
            return format_timestamp(r.mtime)
        if col == 4:
            return r.path
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.DescendingOrder) -> None:
        reverse = order == Qt.SortOrder.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        if column == 0:
            self._rows.sort(key=lambda x: x.name.lower(), reverse=reverse)
        elif column == 1:
            self._rows.sort(key=lambda x: x.size, reverse=reverse)
        elif column == 2:
            self._rows.sort(key=lambda x: x.extension, reverse=reverse)
        elif column == 3:
            self._rows.sort(key=lambda x: x.mtime, reverse=reverse)
        elif column == 4:
            self._rows.sort(key=lambda x: x.path.lower(), reverse=reverse)
        self.layoutChanged.emit()


class AnalyzerPage(QWidget):
    """Storage Analyzer with treemap, folder drill-down, top 200 files, and SQLite cache."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._worker: TaskWorker | None = None
        self._history_stack: list[str] = []
        self._build_ui()
        self._load_cached_or_default()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("Storage Analyzer")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Double-click any folder to drill down. Right-click any item for Explorer or Recycle Bin.")
        s.setStyleSheet("color: #8b949e;")
        tbox.addWidget(t)
        tbox.addWidget(s)
        hdr.addLayout(tbox)
        hdr.addStretch()
        root.addLayout(hdr)

        # Controls bar
        ctrl = QHBoxLayout()
        self.btn_up = QPushButton("Up")
        self.btn_up.setEnabled(False)
        self.btn_up.clicked.connect(self._go_up)

        self.target_combo = QComboBox()
        self.target_combo.setEditable(True)
        self.target_combo.setMinimumWidth(260)
        for p in psutil.disk_partitions(all=False):
            if "cdrom" not in p.opts.lower():
                self.target_combo.addItem(p.mountpoint)
        self.target_combo.addItem(str(Path.home()))

        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_folder)

        self.btn_scan = QPushButton("Scan / Rescan")
        self.btn_scan.setObjectName("AccentBtn")
        self.btn_scan.clicked.connect(self.start_scan)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_scan)

        ctrl.addWidget(self.btn_up)
        ctrl.addWidget(self.target_combo, 1)
        ctrl.addWidget(btn_browse)
        ctrl.addWidget(self.btn_scan)
        ctrl.addWidget(self.btn_cancel)
        root.addLayout(ctrl)

        self.status_lbl = QLabel("Ready.")
        self.status_lbl.setStyleSheet("color: #8b949e;")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.status_lbl)
        root.addWidget(self.progress)

        self.treemap = TreemapBarWidget()
        root.addWidget(self.treemap)

        self.tabs = QTabWidget()

        # Tab 1: Folders
        self.folder_model = FolderTableModel()
        self.folder_table = QTableView()
        self.folder_table.setModel(self.folder_model)
        self.folder_table.setSortingEnabled(True)
        self.folder_table.setAlternatingRowColors(True)
        self.folder_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.folder_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_table.customContextMenuRequested.connect(lambda pos: self._show_context_menu(self.folder_table, self.folder_model, pos))
        self.folder_table.doubleClicked.connect(self._on_folder_double_click)
        self.folder_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.folder_table.setColumnWidth(0, 220)
        self.tabs.addTab(self.folder_table, "Biggest Folders")

        # Tab 2: Top 200 Files
        files_tab = QWidget()
        files_lay = QVBoxLayout(files_tab)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter by type:"))
        self.file_filter = QComboBox()
        self.file_filter.addItems(list(_TYPE_FILTERS.keys()))
        self.file_filter.currentTextChanged.connect(lambda txt: self.file_model.apply_filter(txt))
        filter_row.addWidget(self.file_filter)
        filter_row.addStretch()
        files_lay.addLayout(filter_row)

        self.file_model = FileTableModel()
        self.file_table = QTableView()
        self.file_table.setModel(self.file_model)
        self.file_table.setSortingEnabled(True)
        self.file_table.setAlternatingRowColors(True)
        self.file_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.file_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_table.customContextMenuRequested.connect(lambda pos: self._show_context_menu(self.file_table, self.file_model, pos))
        self.file_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.file_table.setColumnWidth(0, 240)
        files_lay.addWidget(self.file_table, 1)
        self.tabs.addTab(files_tab, "Biggest Files (Top 200)")

        root.addWidget(self.tabs, 1)

    def _load_cached_or_default(self) -> None:
        target = self.target_combo.currentText().strip()
        if not target:
            return
        cached = self.db.load_scan_cache(target)
        if not cached:
            return
        payload = cached["payload"]
        children = [FolderEntry(**c) for c in payload.get("children", [])]
        files = [FileEntry(**f) for f in payload.get("largest_files", [])]
        self.folder_model.set_rows(children)
        self.file_model.set_rows(files, self.file_filter.currentText())
        self.treemap.set_items(children)
        self.status_lbl.setText(
            f"Loaded cached scan from {format_timestamp(cached['timestamp'])} — "
            f"Total: {format_size(cached['total_size'])} ({cached['total_files']:,} files). Click 'Scan / Rescan' to refresh."
        )

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Folder to Analyze", self.target_combo.currentText())
        if chosen:
            self.target_combo.setCurrentText(chosen)
            self.start_scan()

    def start_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        target = self.target_combo.currentText().strip()
        if not target or not os.path.exists(target):
            QMessageBox.warning(self, "Invalid Path", "Please select an existing drive or folder.")
            return

        self.btn_scan.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_lbl.setText(f"Scanning {target}...")

        exclusions = self.db.get_settings().get("exclusions", [])
        worker = TaskWorker(self._run_scan, target, exclusions)
        worker.progress.connect(self._on_progress)
        worker.finished_ok.connect(self._on_scan_done)
        worker.failed.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _run_scan(self, target: str, exclusions: list[str]) -> ScanResult:
        assert self._worker is not None
        return scan_directory(
            target,
            top_n_files=200,
            max_workers=4,
            exclusions=exclusions,
            cancel_event=self._worker.cancel_event,
            progress_cb=lambda folder, b, f: self._worker.progress.emit((folder, b, f)),
        )

    def _on_progress(self, payload: tuple[str, int, int]) -> None:
        folder, b, f = payload
        short = folder if len(folder) <= 65 else "..." + folder[-62:]
        self.status_lbl.setText(f"Scanning {short}  |  {format_size(b)}  ({f:,} files)")

    def cancel_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Cancelling scan...")

    def _on_scan_done(self, res: ScanResult) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.folder_model.set_rows(res.children)
        self.file_model.set_rows(res.largest_files, self.file_filter.currentText())
        self.treemap.set_items(res.children)

        if not res.cancelled:
            self.db.save_scan_cache(
                res.root_path,
                res.total_size,
                res.total_files,
                {
                    "children": [c.__dict__ for c in res.children],
                    "largest_files": [f.__dict__ for f in res.largest_files],
                },
            )
            self.status_lbl.setText(
                f"Done in {res.elapsed_seconds:.1f}s — Total: {format_size(res.total_size)} "
                f"({res.total_files:,} files, {res.total_dirs:,} folders)"
            )
        else:
            self.status_lbl.setText("Scan cancelled (partial results shown).")

    def _on_error(self, err: str) -> None:
        self.btn_scan.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Scan Error", err)

    def _on_folder_double_click(self, idx: QModelIndex) -> None:
        entry = self.folder_model.row_at(idx.row())
        if entry and entry.is_dir and os.path.isdir(entry.path):
            self._history_stack.append(self.target_combo.currentText().strip())
            self.btn_up.setEnabled(True)
            self.target_combo.setCurrentText(entry.path)
            self.start_scan()

    def _go_up(self) -> None:
        if self._history_stack:
            prev = self._history_stack.pop()
            self.btn_up.setEnabled(len(self._history_stack) > 0)
            self.target_combo.setCurrentText(prev)
            self._load_cached_or_default()

    def _show_context_menu(self, table: QTableView, model, pos) -> None:
        idx = table.indexAt(pos)
        if not idx.isValid():
            return
        entry = model.row_at(idx.row())
        if not entry:
            return
        menu = QMenu(self)
        act_open = QAction("Open in Explorer", self)
        act_copy = QAction("Copy Path", self)
        act_del = QAction("Move to Recycle Bin...", self)

        act_open.triggered.connect(lambda: open_in_explorer(entry.path))
        act_copy.triggered.connect(lambda: QGuiApplication.clipboard().setText(entry.path))
        act_del.triggered.connect(lambda: self._recycle_entry(entry.path, entry.size))

        menu.addAction(act_open)
        menu.addAction(act_copy)
        menu.addSeparator()
        menu.addAction(act_del)
        menu.exec(table.viewport().mapToGlobal(pos))

    def _recycle_entry(self, path_str: str, size: int) -> None:
        exclusions = self.db.get_settings().get("exclusions", [])
        # Check if inside personal folder
        home_low = str(Path.home()).lower()
        p_low = os.path.normpath(path_str).lower()
        in_personal = any(
            p_low.startswith((home_low + "\\" + sub).lower() + "\\")
            for sub in ("desktop", "documents", "pictures", "videos", "music", "downloads")
        )
        decision = validate_delete_path(
            path_str,
            mode=DeleteMode.RECYCLE,
            exclusions=exclusions,
            allow_personal_file_recycle=in_personal,
            is_auto_clean=False,
        )
        if not decision.allowed:
            QMessageBox.warning(self, "Blocked by Safety Guard", decision.reason)
            return

        reply = QMessageBox.question(
            self,
            "Move to Recycle Bin",
            f"Move this item to the Recycle Bin?\n\n{decision.normalized_path}\nSize: {format_size(size)}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        ok, msg = send_to_recycle_bin_native(decision.normalized_path)
        if ok:
            self.db.add_cleanup_record(
                category="Storage Analyzer",
                mode="recycle",
                items_count=1,
                bytes_requested=size,
                bytes_freed=size,
                skipped_count=0,
                before_free_bytes=0,
                after_free_bytes=0,
                details={"recycled": decision.normalized_path},
            )
            QMessageBox.information(self, "Moved to Recycle Bin", "Item moved to Recycle Bin. Empty Recycle Bin to reclaim disk space.")
            self.start_scan()
        else:
            QMessageBox.warning(self, "Failed", msg)
