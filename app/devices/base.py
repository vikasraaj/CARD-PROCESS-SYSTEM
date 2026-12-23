"""The device abstraction every hardware wrapper implements."""

from __future__ import annotations

import socket

from PyQt6.QtCore import QObject, pyqtSignal

# ── Status values ─────────────────────────────────────────────────────────────
STATUS_DISCONNECTED = "disconnected"
STATUS_WAITING = "waiting"
STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"

SOCKET_TIMEOUT = 3.0


def local_ip() -> str:
    """Best-effort address of this PC on the machine network."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # No packet is sent; connect() just selects the outbound interface.
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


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

    @property
    def status(self) -> str:
        return self._status

    @property
    def detail(self) -> str:
        return self._detail

    def _set_status(self, status: str, detail: str = "") -> None:
        self._status = status
        self._detail = detail
        self.status_changed.emit(self.NAME, status, detail)

    def _log(self, level: str, message: str) -> None:
        self.logged.emit(level, f"{self.NAME}: {message}")

    def disconnect(self) -> None:
        """Close whatever the device opened. Subclasses override as needed."""
        self._set_status(STATUS_DISCONNECTED)
