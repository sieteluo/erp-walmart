from __future__ import annotations

from PySide6.QtWidgets import QApplication, QPushButton


APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #eaf6ff;
    color: #222222;
}

QLabel {
    color: #222222;
    background: transparent;
}

QPushButton {
    background-color: #ffffff;
    color: #222222;
    border: 1px solid #b7d8f2;
    border-radius: 8px;
    padding: 6px 12px;
}

QPushButton:hover {
    background-color: #f6fbff;
    border-color: #7fb6e6;
}

QPushButton:pressed {
    background-color: #dbeeff;
}

QPushButton:disabled {
    background-color: #f3f7fa;
    color: #9aa8b5;
    border-color: #d9e6f0;
}

QPushButton[importantEntry="true"] {
    color: #c1121f;
    font-weight: 700;
}

QLineEdit,
QPlainTextEdit,
QTextEdit,
QComboBox,
QDateEdit,
QTableWidget,
QListWidget {
    background-color: #ffffff;
    color: #222222;
    border: 1px solid #c7dff1;
    border-radius: 8px;
}

QLineEdit,
QComboBox,
QDateEdit {
    padding: 4px 8px;
    min-height: 26px;
}

QPlainTextEdit,
QTextEdit {
    padding: 6px 8px;
}

QTableWidget {
    gridline-color: #d9ebf8;
    alternate-background-color: #f7fbff;
    selection-background-color: #d8efff;
    selection-color: #222222;
}

QHeaderView::section {
    background-color: #f4fbff;
    color: #222222;
    border: 1px solid #d2e8f7;
    padding: 6px;
    font-weight: 600;
}

QScrollBar:vertical,
QScrollBar:horizontal {
    background: #eef7ff;
    border-radius: 6px;
}

QScrollBar::handle:vertical,
QScrollBar::handle:horizontal {
    background: #b8d9f3;
    border-radius: 6px;
    min-height: 24px;
    min-width: 24px;
}

QMessageBox,
QDialog {
    background-color: #edf8ff;
}
"""


def apply_app_theme(app: QApplication) -> None:
    app.setStyleSheet(APP_STYLESHEET)


def mark_important_entry(button: QPushButton) -> None:
    button.setProperty("importantEntry", True)
    button.style().unpolish(button)
    button.style().polish(button)
    button.update()
