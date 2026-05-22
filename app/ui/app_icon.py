from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget


APP_ICON_PATH = Path(__file__).resolve().parents[1] / "assets" / "app.ico"


def get_app_icon() -> QIcon:
    if APP_ICON_PATH.exists():
        return QIcon(str(APP_ICON_PATH))
    return QIcon()


def apply_app_icon(app: QApplication) -> None:
    icon = get_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)


def apply_window_icon(window: QWidget) -> None:
    icon = get_app_icon()
    if not icon.isNull():
        window.setWindowIcon(icon)
