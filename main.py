"""Entry point for the Card Process System application."""

from __future__ import annotations

import os
import sys
import tempfile

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from app.resources import resource_path
from app.theme import STYLESHEET
from app.ui.main_window import MainWindow
from app.ui.splash import SplashScreen, StartupFlow

ICON_FILE = ("assets", "app_icon.ico")


def _smoke_test(app: QApplication) -> int:
    """Headless self-check used after a build: render splash + window, exit.

    Run with ``QT_QPA_PLATFORM=offscreen`` so it works without a display.
    Returns 0 when both render, 1 otherwise.
    """
    out_dir = tempfile.gettempdir()
    results = []
    # The title-bar/taskbar icon must resolve from the bundled data.
    results.append(not app.windowIcon().isNull())

    splash = SplashScreen()
    splash.set_progress(70, "Building interface…")
    splash.show()
    app.processEvents()
    results.append(
        splash.grab().save(os.path.join(out_dir, "card_process_system_splash.png"))
    )
    splash.close()

    window = MainWindow()
    window.resize(1366, 860)
    window.show()
    for _ in range(3):
        app.processEvents()
    results.append(
        window.grab().save(os.path.join(out_dir, "card_process_system_smoke.png"))
    )

    ok = all(results)
    print(f"smoke test: {'OK' if ok else 'FAILED'}")
    return 0 if ok else 1


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Card Process System")
    # Title-bar / taskbar logo for every window (main window and splash).
    app.setWindowIcon(QIcon(resource_path(*ICON_FILE)))
    app.setStyleSheet(STYLESHEET)

    if "--smoke-test" in sys.argv:
        return _smoke_test(app)

    # Splash first: the window is built while it is on screen, then it opens.
    splash = SplashScreen()
    splash.show()
    app.processEvents()

    flow = StartupFlow(app, splash, MainWindow)
    flow.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
