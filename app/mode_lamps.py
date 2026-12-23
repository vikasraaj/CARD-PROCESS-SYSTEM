"""Drive the mode indicator lamps (LR1-LR5) on the PLC.

The five working modes are one-hot on the link relays LR1-LR5:

    CONTACT MODE ONLY     -> LR1
    NFC MODE ONLY         -> LR2
    LASER MODE ONLY       -> LR3
    CONTACT + LASER MODE  -> LR4
    NFC + LASER MODE      -> LR5

The selected lamp is ON and all others are OFF.  Writes run on a worker
thread (never on the GUI thread) and only the newest mode is applied, so
fast clicks cannot queue up stale writes.  The current mode is also written
whenever the PLC connects.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .state import AppState

#: Working mode -> the lamp that is ON in that mode.
MODE_LAMPS: dict[str, str] = {
    "CONTACT MODE ONLY": "LR1",
    "NFC MODE ONLY": "LR2",
    "LASER MODE ONLY": "LR3",
    "CONTACT + LASER MODE": "LR4",
    "NFC + LASER MODE": "LR5",
}

#: First lamp and how many consecutive lamps are written in one command.
FIRST_LAMP = "LR1"
LAMP_COUNT = 5


class ModeLampController(QObject):
    """Keeps the PLC lamps in step with the selected working mode."""

    failed = pyqtSignal(str)  # error message

    def __init__(
        self,
        plc: PlcController,
        state: AppState,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._state = state
        self._lock = threading.Lock()
        self._pending: str | None = None
        self._worker: threading.Thread | None = None

        state.mode_changed.connect(self.apply)
        plc.status_changed.connect(self._on_plc_status)

    # ── Trigger points ──────────────────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        """Write the current mode as soon as the PLC is reachable."""
        if status == STATUS_CONNECTED:
            self.apply(self._state.mode)

    def apply(self, mode: str) -> None:
        """Queue *mode* for writing; only the newest request is applied."""
        with self._lock:
            self._pending = mode
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._drain, daemon=True)
                self._worker.start()

    # ── Worker ──────────────────────────────────────────────────────────
    def _drain(self) -> None:
        while True:
            with self._lock:
                mode, self._pending = self._pending, None
            if mode is None:
                return
            self._write(mode)

    def _write(self, mode: str) -> None:
        client = self._plc.client
        if client is None:
            return  # not connected; the connect handler will retry
        active = MODE_LAMPS.get(mode)
        lamps = [name for name in MODE_LAMPS.values()]
        values = [name == active for name in lamps]
        try:
            client.write_many(FIRST_LAMP, values)
        except Exception as exc:
            self.failed.emit(f"Mode lamp write failed: {exc}")
