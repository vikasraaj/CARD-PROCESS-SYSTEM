"""Shared application state and the Qt signals that broadcast changes.

The state object is deliberately small: it holds the operator's selections
(working mode, machine speed, machine state) and tells the UI when they
change.  Device connection state lives with the device objects in
``app.devices``.
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

APP_NAME = "CARD PROCESS SYSTEM"
#: Application version in VX.X.XXX form (MAJOR.MINOR.REVISION, revision is
#: always three zero-padded digits).  This is the single source of truth for
#: the window title, startup log and release documentation.
APP_VERSION = "0.9.013"

#: The six working modes, in the order shown on the Devices & Modes page.
MODES: tuple[str, ...] = (
    "TRANSPORT ONLY MODE",
    "CONTACT MODE ONLY",
    "NFC MODE ONLY",
    "LASER MODE ONLY",
    "CONTACT + LASER MODE",
    "NFC + LASER MODE",
)

DEFAULT_MODE = "CONTACT + LASER MODE"

#: Machine states driven by the toolbar (INITIALIZE / START / PAUSE / FINAL / RESET).
MACHINE_IDLE = "IDLE"
MACHINE_READY = "READY"
MACHINE_RUNNING = "RUNNING"
MACHINE_PAUSED = "PAUSED"
MACHINE_FINISHED = "FINISHED"


class AppState(QObject):
    """Operator selections shared by every page of the window."""

    mode_changed = pyqtSignal(str)
    machine_state_changed = pyqtSignal(str)
    speed_changed = pyqtSignal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mode = DEFAULT_MODE
        self._machine_state = MACHINE_IDLE
        self._speed = 1000

    # ── Working mode ──────────────────────────────────────────────────────
    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self.mode_changed.emit(mode)

    # ── Machine state ─────────────────────────────────────────────────────
    @property
    def machine_state(self) -> str:
        return self._machine_state

    def set_machine_state(self, state: str) -> None:
        if state != self._machine_state:
            self._machine_state = state
            self.machine_state_changed.emit(state)

    # ── Speed ─────────────────────────────────────────────────────────────
    @property
    def speed(self) -> int:
        return self._speed

    def set_speed(self, speed: int) -> None:
        speed = int(speed)
        if speed != self._speed:
            self._speed = speed
            self.speed_changed.emit(speed)
