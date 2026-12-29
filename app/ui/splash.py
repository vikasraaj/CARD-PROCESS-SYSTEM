"""Startup splash: Techware logo, loading bar, then the main window.

``SplashScreen`` is the visual; ``StartupFlow`` drives it.  The flow owns the
staged startup and receives the window factory from the caller, so it stays
independent of the concrete window class.
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QElapsedTimer, QObject, Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from ..resources import resource_path
from ..state import APP_VERSION
from ..theme import set_class

LOGO_FILE = ("assets", "techware_logo.jpg")
LOGO_WIDTH = 380

#: Keep the splash visible long enough to read, even on a fast machine.
MIN_SPLASH_MS = 1100


class SplashScreen(QWidget):
    """Frameless brand panel with a progress bar underneath."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.SplashScreen,
        )
        set_class(self, "Splash")
        # Custom QWidget subclasses only paint QSS backgrounds/borders with this.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedSize(600, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 32, 36, 26)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._logo = QLabel()
        self._logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QPixmap(resource_path(*LOGO_FILE))
        if pixmap.isNull():
            self._logo.hide()
        else:
            self._logo.setPixmap(
                pixmap.scaledToWidth(
                    LOGO_WIDTH, Qt.TransformationMode.SmoothTransformation
                )
            )
        layout.addWidget(self._logo, alignment=Qt.AlignmentFlag.AlignCenter)

        title = QLabel("CARD PROCESS SYSTEM")
        set_class(title, "SplashTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        version = QLabel(f"v{APP_VERSION}")
        set_class(version, "SplashVersion")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(version, alignment=Qt.AlignmentFlag.AlignCenter)

        layout.addStretch(1)

        self._bar = QProgressBar()
        set_class(self._bar, "SplashBar")
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        layout.addWidget(self._bar)

        self._status = QLabel("Starting…")
        set_class(self._status, "SplashStatus")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._status)

        self._centre()

    def _centre(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.move(
                available.center().x() - self.width() // 2,
                available.center().y() - self.height() // 2,
            )

    def set_progress(self, value: int, text: str) -> None:
        self._bar.setValue(value)
        self._status.setText(text)

    def finish(self, window: QWidget | None = None) -> None:
        """Close the splash once the main window is up (mirrors QSplashScreen)."""
        if window is not None:
            window.raise_()
        self.close()


class StartupFlow(QObject):
    """Staged startup behind the splash, then reveal the main window."""

    STEPS: tuple[tuple[int, str], ...] = (
        (15, "Loading resources…"),
        (40, "Preparing devices…"),
        (70, "Building interface…"),
        (90, "Almost ready…"),
    )
    STEP_INTERVAL_MS = 180

    def __init__(
        self,
        app: QApplication,
        splash: SplashScreen,
        window_factory: Callable[[], QWidget],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._app = app
        self._splash = splash
        self._window_factory = window_factory
        self._window: QWidget | None = None
        self._index = 0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(self.STEP_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._clock.start()
        self._timer.start()
        self._tick()

    def _tick(self) -> None:
        if self._index < len(self.STEPS):
            value, text = self.STEPS[self._index]
            self._splash.set_progress(value, text)
            # Building the window is the real work behind the splash.
            if text == "Building interface…":
                self._window = self._window_factory()
            self._index += 1
            return

        if self._window is None or self._clock.elapsed() < MIN_SPLASH_MS:
            return

        self._timer.stop()
        self._splash.set_progress(100, "Ready")
        self._app.processEvents()
        self._window.showMaximized()
        self._splash.finish(self._window)
