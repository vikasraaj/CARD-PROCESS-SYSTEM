"""Drive and track the mode indicator lamps (LR0-LR5) on the PLC.

The six working modes are one-hot on the link relays LR0-LR5:

    TRANSPORT ONLY MODE   -> LR0
    CONTACT MODE ONLY     -> LR1
    NFC MODE ONLY         -> LR2
    LASER MODE ONLY       -> LR3
    CONTACT + LASER MODE  -> LR4
    NFC + LASER MODE      -> LR5

The PLC is the source of truth when the software starts / the PLC connects:
the current lamp state is read first and copied into the application state,
never overwritten with the default.  While connected the lamps are polled
so mode changes made online on the PLC side are tracked and shown in the
UI as well.

When the operator selects a different mode, the one-hot lamp pattern is
written on a worker thread (never on the GUI thread).  Only the newest mode
is applied, so fast clicks cannot queue up stale writes; polling is paused
while a write is in flight so a stale read cannot undo the choice.
"""

from __future__ import annotations

import threading
from typing import Sequence

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .state import AppState

#: Working mode -> the lamp that is ON in that mode (in lamp order LR0-LR5).
MODE_LAMPS: dict[str, str] = {
    "TRANSPORT ONLY MODE": "LR0",
    "CONTACT MODE ONLY": "LR1",
    "NFC MODE ONLY": "LR2",
    "LASER MODE ONLY": "LR3",
    "CONTACT + LASER MODE": "LR4",
    "NFC + LASER MODE": "LR5",
}

#: First lamp and how many consecutive lamps are read/written in one command.
FIRST_LAMP = "LR0"
LAMP_COUNT = 6

#: Online mode tracking interval while the PLC is connected (milliseconds).
POLL_INTERVAL_MS = 400

_MODE_BY_LAMP = {lamp: mode for mode, lamp in MODE_LAMPS.items()}


def mode_lamp_values(mode: str) -> tuple[bool, ...]:
    """One-hot LR0-LR5 values for *mode* (all OFF for an unknown mode)."""
    active = MODE_LAMPS.get(mode)
    return tuple(lamp == active for lamp in MODE_LAMPS.values())


def decode_mode(lamps: Sequence[bool]) -> str | None:
    """Return the mode when *lamps* (LR0-LR5) are exactly one-hot, else None."""
    values = tuple(bool(value) for value in lamps)
    if len(values) != LAMP_COUNT:
        return None
    active = [index for index, value in enumerate(values) if value]
    if len(active) != 1:
        return None
    return tuple(MODE_LAMPS)[active[0]]


class ModeLampController(QObject):
    """Reads, tracks and writes the PLC working-mode lamps."""

    failed = pyqtSignal(str)            # error message
    mode_synced = pyqtSignal(str)       # working mode read from the PLC

    _poll_done = pyqtSignal(object)     # ("ok", lamps) | ("error", message)
    _write_done = pyqtSignal(object, object)  # mode, error message or None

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
        self._poll_busy = False
        self._last_lamps: tuple[bool, ...] | None = None
        self._last_error = ""
        self._reported_mode: str | None = None
        self._applying_from_plc = False

        self._poll_done.connect(self._on_poll_done)
        self._write_done.connect(self._on_write_done)
        state.mode_changed.connect(self._on_state_mode_changed)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # ------------------------------------------------------------------ triggers
    def _on_state_mode_changed(self, mode: str) -> None:
        """Operator selected a mode: write it to the PLC."""
        if self._applying_from_plc:
            return
        self.apply(mode)

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        """Read the current mode as soon as the PLC is reachable."""
        self._last_lamps = None
        self._last_error = ""
        self._reported_mode = None
        if status == STATUS_CONNECTED:
            self._request_read()

    def apply(self, mode: str) -> None:
        """Queue *mode* for writing; only the newest request is applied."""
        with self._lock:
            self._pending = mode
            if self._worker is None:
                self._worker = threading.Thread(target=self._drain, daemon=True)
                self._worker.start()

    # ------------------------------------------------------------------ online tracking
    def _poll(self) -> None:
        if self._plc.status != STATUS_CONNECTED:
            return
        with self._lock:
            busy = self._worker is not None or self._pending is not None
        if busy:
            return  # a write is in flight; don't read a stale mode
        self._request_read()

    def _request_read(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        self._poll_busy = True
        threading.Thread(target=self._read_lamps, daemon=True).start()

    def _read_lamps(self) -> None:
        try:
            lamps = self._plc.read_bits(FIRST_LAMP, LAMP_COUNT)
        except Exception as exc:
            self._poll_done.emit(("error", str(exc)))
        else:
            self._poll_done.emit(("ok", [bool(value) for value in lamps]))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if self._plc.status != STATUS_CONNECTED:
            return
        with self._lock:
            busy = self._worker is not None or self._pending is not None
        if busy:
            return  # result raced with an operator write; ignore it
        kind, value = payload  # type: ignore[misc]
        if kind == "error":
            message = f"Mode read failed: {value}"
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        self._last_error = ""
        lamps = tuple(bool(item) for item in value)
        if lamps == self._last_lamps:
            return
        self._last_lamps = lamps
        self._apply_lamps(lamps)

    def _apply_lamps(self, lamps: tuple[bool, ...]) -> None:
        mode = decode_mode(lamps)
        if mode is None:
            state_text = "".join("1" if value else "0" for value in lamps)
            message = (
                "PLC mode lamps LR0-LR5 are not one-hot "
                f"({state_text}); mode not changed."
            )
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        if mode != self._state.mode:
            self._applying_from_plc = True
            try:
                self._state.set_mode(mode)
            finally:
                self._applying_from_plc = False
        if mode != self._reported_mode:
            self._reported_mode = mode
            self.mode_synced.emit(mode)

    # ------------------------------------------------------------------ worker
    def _drain(self) -> None:
        while True:
            with self._lock:
                mode = self._pending
                if mode is None:
                    self._worker = None
                    return
                self._pending = None
            self._write(mode)

    def _write(self, mode: str) -> None:
        client = self._plc.client
        if client is None:
            return  # not connected
        values = list(mode_lamp_values(mode))
        try:
            client.write_many(FIRST_LAMP, values)
        except Exception as exc:
            self._write_done.emit(mode, str(exc))
        else:
            self._write_done.emit(mode, None)

    def _on_write_done(self, mode: str, error: object) -> None:
        if error is not None:
            # Force the next poll to re-apply the real PLC lamp state, so
            # the UI does not keep an optimistic choice that failed to write.
            self._last_lamps = None
            self.failed.emit(f"Mode lamp write failed: {error}")
            return
        self._last_lamps = mode_lamp_values(mode)
        self._reported_mode = mode
