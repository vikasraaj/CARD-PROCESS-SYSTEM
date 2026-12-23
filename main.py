"""Entry point for the Card Process System application."""

from __future__ import annotations

import os
import sys
import tempfile

from PyQt6.QtWidgets import QApplication

from app.theme import STYLESHEET
from app.ui.main_window import MainWindow


def _smoke_test(app: QApplication) -> int:
    """Headless self-check used after a build: render the window and exit.

    Run with ``QT_QPA_PLATFORM=offscreen`` so it works without a display.
    Returns 0 when the window renders, 1 otherwise.
    """
    window = MainWindow()
    window.resize(1366, 860)
    window.show()
    for _ in range(3):
        app.processEvents()

    out = os.path.join(tempfile.gettempdir(), "card_process_system_smoke.png")
    ok = window.grab().save(out)
    print(f"smoke test: {'OK' if ok else 'FAILED'} ({out})")
    return 0 if ok else 1


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Card Process System")
    app.setStyleSheet(STYLESHEET)

    if "--smoke-test" in sys.argv:
        return _smoke_test(app)

    window = MainWindow()
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
