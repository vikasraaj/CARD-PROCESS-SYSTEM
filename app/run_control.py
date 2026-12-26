"""PLC run handshake: B03 start/pause bit, R400 running confirmation.

START is usable only while the machine is initialized (``R300`` ON, see
``app/initialize.py``).  Clicking it sends the run bit ``B03`` ON to the
PLC once (worker thread).  The machine is *running* only when the PLC
bit ``R400`` comes ON, polled every 400 ms while connected — never
optimistically from the click or the write succeeding.

PAUSE uses the same ``B03`` bit: it is clickable only while running
(``R400`` ON), and clicking it sends ``B03`` OFF.  When ``R400`` drops,
the machine is no longer running and PAUSE locks again while START
(with initialization still ON) becomes clickable.

``B01`` is reserved as the PAUSE FLAG bit for future use; it is defined
here (``PAUSE_FLAG_DEVICE``) but intentionally not read or written yet.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .initialize import PlcInitializeController

#: Run bit sent to the PLC: START sets it ON, PAUSE sets it OFF.
RUN_SEND_DEVICE = "B03"
#: Bit the PLC holds ON while the machine is running.
RUNNING_DEVICE = "R400"
#: PAUSE FLAG bit — noted for future use; silent (not read/written yet).
PAUSE_FLAG_DEVICE = "B01"

#: How often the running bit is polled (milliseconds).
POLL_INTERVAL_MS = 400


class PlcRunController(QObject):
    """Send B03 for START/PAUSE; track R400 (running) by polling."""

    running_changed = pyqtSignal(bool)  # running?
    failed = pyqtSignal(str)            # human-readable failure message

    _poll_done = pyqtSignal(object)             # bool | error text
    _write_done = pyqtSignal(bool, object)      # value sent, error text | None

    def __init__(
        self,
        plc: PlcController,
        initialize: PlcInitializeController,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._initialize = initialize
        self._running = False
        self._poll_busy = False
        self._write_busy = False
        self._last_error = ""

        self._poll_done.connect(self._on_poll_done)
        self._write_done.connect(self._on_write_done)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop polling (window closing)."""
        self._timer.stop()

    @property
    def running(self) -> bool:
        """Last state reported by the PLC bit R400 (never optimistic)."""
        return self._running

    # ── Send (operator clicks) ────────────────────────────────────────────
    def request_start(self) -> bool:
        """Queue B03 ON. False when START must not/can not send.

        Sends nothing unless the machine is initialized, not already
        running, no previous send is in flight, and the PLC is connected.
        """
        if not self._initialize.initialized or self._running or self._write_busy:
            return False
        if self._plc.status != STATUS_CONNECTED:
            return False
        return self._queue_run(True)

    def request_pause(self) -> bool:
        """Queue B03 OFF. False unless the machine is currently running."""
        if not self._running or self._write_busy:
            return False
        if self._plc.status != STATUS_CONNECTED:
            return False
        return self._queue_run(False)

    def _queue_run(self, on: bool) -> bool:
        self._write_busy = True
        threading.Thread(target=self._write, args=(on,), daemon=True).start()
        return True

    def _write(self, on: bool) -> None:
        try:
            self._plc.write_device(RUN_SEND_DEVICE, on)
        except Exception as exc:
            self._write_done.emit(on, str(exc))
        else:
            self._write_done.emit(on, None)

    def _on_write_done(self, on: bool, error: object) -> None:
        self._write_busy = False
        if error is not None:
            label = "START" if on else "PAUSE"
            self.failed.emit(f"PLC write failed ({label}): {error}")
        # Success alone never changes running: only the R400 poll does.

    # ── Poll (R400 every 400 ms while connected) ──────────────────────────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        self._poll_busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            bits = self._plc.read_bits(RUNNING_DEVICE, 1)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit(bool(bits[0]))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            # Unknown while reads fail: fail safe to not-running.
            self._set_running(False)
            message = f"Running state read failed: {payload}"
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            self._set_running(False)
            return
        self._set_running(bool(payload))

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._set_running(False)

    def _set_running(self, on: bool) -> None:
        if on == self._running:
            return
        self._running = on
        self.running_changed.emit(on)
