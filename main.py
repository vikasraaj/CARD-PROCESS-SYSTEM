"""Entry point for the Card Process System application."""

from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from app.theme import STYLESHEET
from app.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Card Process System")
    app.setStyleSheet(STYLESHEET)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
