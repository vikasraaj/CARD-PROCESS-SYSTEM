"""Entry point for the Card Process System application."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtGui import QFont, QIcon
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


def _iter_watched_files(root: Path) -> dict[Path, int]:
    """Return {path: mtime_ns} for all Python source files in the project."""
    files: dict[Path, int] = {}
    main_py = root / "main.py"
    if main_py.is_file():
        files[main_py] = main_py.stat().st_mtime_ns
    app_dir = root / "app"
    if app_dir.is_dir():
        for path in app_dir.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            try:
                files[path] = path.stat().st_mtime_ns
            except OSError:
                pass
    return files


def _run_watch(argv: list[str]) -> int:
    """Run main.py in a subprocess and restart it whenever .py files change."""
    root = Path(__file__).resolve().parent
    child_args = [sys.executable, str(root / "main.py"), *[a for a in argv if a != "--watch"]]
    snapshot = _iter_watched_files(root)

    def _start() -> subprocess.Popen:
        print("[watch] Starting Card Process System...")
        return subprocess.Popen(child_args, cwd=str(root))

    def _stop(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    proc = _start()
    try:
        while True:
            time.sleep(0.5)
            current = _iter_watched_files(root)
            changed = [
                p for p, mtime in current.items() if snapshot.get(p) != mtime
            ] + [p for p in snapshot if p not in current]

            if changed:
                rel = changed[0].relative_to(root)
                print(f"[watch] Change detected in {rel} — restarting...")
                snapshot = current
                _stop(proc)
                proc = _start()
    except KeyboardInterrupt:
        print("\n[watch] Stopping...")
        _stop(proc)
        return 0


def main() -> int:
    if "--watch" in sys.argv:
        return _run_watch(sys.argv[1:])

    # Route PLC traffic CPS -> HOST LINK C++ bridge (127.0.0.1:2000) -> PLC
    # instead of CPS -> PLC directly.  Read by PlcController at connect
    # time (app/plc/bridge.py); CPS_PLC_BRIDGE_IP/PORT override the endpoint.
    if "--plc-bridge" in sys.argv:
        os.environ["CPS_PLC_VIA_BRIDGE"] = "1"

    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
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
