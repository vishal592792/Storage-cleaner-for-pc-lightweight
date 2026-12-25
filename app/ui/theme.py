"""Modern dark & light themes for Space Cleaner."""

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #0f1117;
    color: #e6edf3;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
#Sidebar {
    background-color: #161b22;
    border-right: 1px solid #262c36;
}
#AppTitle {
    font-size: 17px;
    font-weight: 700;
    color: #58a6ff;
    padding: 4px 0;
}
#AppSubtitle {
    font-size: 11px;
    color: #8b949e;
}
QPushButton#NavBtn {
    text-align: left;
    padding: 10px 14px;
    border-radius: 8px;
    border: none;
    background-color: transparent;
    color: #c9d1d9;
    font-size: 13px;
    font-weight: 500;
}
QPushButton#NavBtn:hover {
    background-color: #21262d;
    color: #ffffff;
}
QPushButton#NavBtn[active="true"] {
    background-color: #1f6feb;
    color: #ffffff;
    font-weight: 600;
}
QFrame#Card {
    background-color: #161b22;
    border: 1px solid #262c36;
    border-radius: 10px;
}
QPushButton {
    background-color: #21262d;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #30363d;
    border-color: #8b949e;
}
QPushButton:disabled {
    color: #6e7681;
    background-color: #161b22;
    border-color: #21262d;
}
QPushButton#PrimaryBtn {
    background-color: #238636;
    border-color: #2ea043;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #2ea043;
}
QPushButton#AccentBtn {
    background-color: #1f6feb;
    border-color: #388bfd;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#AccentBtn:hover {
    background-color: #388bfd;
}
QPushButton#DangerBtn {
    background-color: #da3633;
    border-color: #f85149;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#DangerBtn:hover {
    background-color: #f85149;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #0d1117;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 10px;
}
QTreeWidget, QTableView, QListWidget {
    background-color: #0d1117;
    alternate-background-color: #131720;
    color: #e6edf3;
    border: 1px solid #262c36;
    border-radius: 8px;
    gridline-color: #21262d;
    selection-background-color: #1f6feb;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #161b22;
    color: #8b949e;
    border: none;
    border-bottom: 1px solid #262c36;
    padding: 6px 8px;
    font-weight: 600;
}
QProgressBar {
    background-color: #21262d;
    border: none;
    border-radius: 5px;
    height: 10px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #388bfd;
    border-radius: 5px;
}
QTabWidget::pane {
    border: 1px solid #262c36;
    border-radius: 8px;
    background-color: #0f1117;
}
QTabBar::tab {
    background-color: #161b22;
    color: #8b949e;
    padding: 8px 16px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    background-color: #1f6feb;
    color: #ffffff;
    font-weight: 600;
}
QScrollBar:vertical {
    background: #0d1117;
    width: 10px;
}
QScrollBar::handle:vertical {
    background: #30363d;
    border-radius: 5px;
    min-height: 24px;
}
"""

LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #f6f8fa;
    color: #1f2328;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
#Sidebar {
    background-color: #ffffff;
    border-right: 1px solid #d0d7de;
}
#AppTitle {
    font-size: 17px;
    font-weight: 700;
    color: #0969da;
    padding: 4px 0;
}
#AppSubtitle {
    font-size: 11px;
    color: #656d76;
}
QPushButton#NavBtn {
    text-align: left;
    padding: 10px 14px;
    border-radius: 8px;
    border: none;
    background-color: transparent;
    color: #1f2328;
    font-size: 13px;
    font-weight: 500;
}
QPushButton#NavBtn:hover {
    background-color: #eaeef2;
}
QPushButton#NavBtn[active="true"] {
    background-color: #0969da;
    color: #ffffff;
    font-weight: 600;
}
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 10px;
}
QPushButton {
    background-color: #f6f8fa;
    color: #1f2328;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #eaeef2;
}
QPushButton#PrimaryBtn {
    background-color: #1a7f37;
    border-color: #1a7f37;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#AccentBtn {
    background-color: #0969da;
    border-color: #0969da;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#DangerBtn {
    background-color: #cf222e;
    border-color: #cf222e;
    color: #ffffff;
    font-weight: 600;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #ffffff;
    color: #1f2328;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 6px 10px;
}
QTreeWidget, QTableView, QListWidget {
    background-color: #ffffff;
    alternate-background-color: #f6f8fa;
    color: #1f2328;
    border: 1px solid #d0d7de;
    border-radius: 8px;
}
QHeaderView::section {
    background-color: #f6f8fa;
    color: #656d76;
    border: none;
    border-bottom: 1px solid #d0d7de;
    padding: 6px 8px;
    font-weight: 600;
}
"""
