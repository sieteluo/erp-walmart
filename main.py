import sys
from PySide6.QtWidgets import QApplication

from app.startup import run_startup_migrations
from app.ui.app_icon import apply_app_icon, apply_window_icon
from app.ui.main_window import MainWindow
from app.ui.theme import apply_app_theme


def main():
    run_startup_migrations()
    app = QApplication(sys.argv)
    apply_app_icon(app)
    apply_app_theme(app)
    window = MainWindow()
    apply_window_icon(window)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
