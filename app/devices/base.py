"""The device abstraction every hardware wrapper implements."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

# ── Status values ─────────────────────────────────────────────────────────────
STATUS_DISCONNECTED = "disconnected"
STATUS_WAITING = "waiting"
STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"

SOCKET_TIMEOUT = 3.0


class Device(QObject):
    """Base class: status broadcasting plus a thread-safe status field.

    Subclasses only implement hardware-specific connect/disconnect logic;
    presentation (colours, labels) is left entirely to the UI.
    """

    status_changed = pyqtSignal(str, str, str)   # name, status, detail
    logged = pyqtSignal(str, str)                # level, message

    NAME = "DEVICE"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status = STATUS_DISCONNECTED
        self._detail = ""
        # Operator intent: True while the device should stay up. Manual
        # connect sets it, manual disconnect clears it, and a lost
        # connection keeps it so the auto-connector may retry.
        self._desired = False

    @property
    def status(self) -> str:
        return self._status

    @property
    def detail(self) -> str:
        return self._detail

    @property
    def desired(self) -> bool:
        return self._desired

    def set_desired(self, value: bool) -> None:
        """Record the operator's intent (True = keep this device up)."""
        self._desired = bool(value)

    def is_alive(self) -> bool:
        """Liveness check; devices with a transport override this."""
        return self._status == STATUS_CONNECTED

    def reconnect(self) -> None:
        """Retry the last connection; devices with an address override this."""
        return None

    def _set_status(self, status: str, detail: str = "") -> None:
        self._status = status
        self._detail = detail
        self.status_changed.emit(self.NAME, status, detail)

    def _log(self, level: str, message: str) -> None:
        self.logged.emit(level, f"{self.NAME}: {message}")

    def disconnect(self) -> None:
        """Close whatever the device opened. Subclasses override as needed."""
        self._set_status(STATUS_DISCONNECTED)
