"""Settings page: theme, scan/safety exclusions, default delete mode, and thresholds."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.db import Database


class SettingsPage(QWidget):
    """Application settings persisted in SQLite."""

    theme_changed = Signal(str)

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._build_ui()
        self._load()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        t = QLabel("Settings")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        s = QLabel("Exclusions are respected by every scanner and the central safety guard.")
        s.setStyleSheet("color: #8b949e;")
        root.addWidget(t)
        root.addWidget(s)

        card = QFrame()
        card.setObjectName("Card")
        form = QVBoxLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Theme:"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Dark (Default)", "dark")
        self.theme_combo.addItem("Light", "light")
        row1.addWidget(self.theme_combo)
        row1.addStretch()
        form.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Default Delete Mode (for leftovers/files):"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Move to Recycle Bin (Safest)", "recycle")
        self.mode_combo.addItem("Permanent Delete (Temp/Caches only)", "permanent")
        row2.addWidget(self.mode_combo)
        row2.addStretch()
        form.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Large-file / Recent-growth threshold (MB):"))
        self.threshold_spin = QSpinBox()
        self.threshold_spin.setRange(10, 10240)
        self.threshold_spin.setSingleStep(50)
        row3.addWidget(self.threshold_spin)
        row3.addStretch()
        form.addLayout(row3)

        root.addWidget(card)

        # Exclusions
        excl_hdr = QLabel("Excluded Folders (never scanned or deleted)")
        excl_hdr.setStyleSheet("font-size: 15px; font-weight: 600;")
        root.addWidget(excl_hdr)

        self.excl_list = QListWidget()
        root.addWidget(self.excl_list, 1)

        btn_row = QHBoxLayout()
        btn_add = QPushButton("Add Folder...")
        btn_add.clicked.connect(self._add_exclusion)
        btn_rem = QPushButton("Remove Selected")
        btn_rem.clicked.connect(self._remove_exclusion)
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save)

        btn_row.addWidget(btn_add)
        btn_row.addWidget(btn_rem)
        btn_row.addStretch()
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

    def _load(self) -> None:
        s = self.db.get_settings()
        idx_t = self.theme_combo.findData(s.get("theme", "dark"))
        if idx_t >= 0:
            self.theme_combo.setCurrentIndex(idx_t)
        idx_m = self.mode_combo.findData(s.get("default_delete_mode", "recycle"))
        if idx_m >= 0:
            self.mode_combo.setCurrentIndex(idx_m)
        self.threshold_spin.setValue(int(s.get("large_file_threshold_mb", 100)))
        self.excl_list.clear()
        for p in s.get("exclusions", []):
            self.excl_list.addItem(str(p))

    def _add_exclusion(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Exclude")
        if folder:
            existing = {self.excl_list.item(i).text().lower() for i in range(self.excl_list.count())}
            if folder.lower() not in existing:
                self.excl_list.addItem(folder)

    def _remove_exclusion(self) -> None:
        for item in self.excl_list.selectedItems():
            self.excl_list.takeItem(self.excl_list.row(item))

    def _save(self) -> None:
        theme = str(self.theme_combo.currentData())
        mode = str(self.mode_combo.currentData())
        thresh = int(self.threshold_spin.value())
        exclusions = [self.excl_list.item(i).text() for i in range(self.excl_list.count())]

        s = self.db.get_settings()
        s["theme"] = theme
        s["default_delete_mode"] = mode
        s["large_file_threshold_mb"] = thresh
        s["exclusions"] = exclusions
        self.db.save_settings(s)
        self.theme_changed.emit(theme)
        QMessageBox.information(self, "Settings", "Settings saved.")
