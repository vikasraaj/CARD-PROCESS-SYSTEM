"""PLC run handshake: B03 start pulse / B04 pause pulse, R400 running, B01 pause flag.

START is usable only while the machine is initialized (``R300`` ON, see
``app/initialize.py``).  Clicking START pulses ``B03`` ON for 500 ms.  The
machine is *running* only when the PLC bit ``R400`` comes ON, polled every
400 ms while connected — never optimistically from the click or the write
succeeding.

START is clickable when initialized and the machine is not running normally
(R400 ON with B01 OFF).  When paused (R400 ON with B01 ON), START is
clickable again to resume.

PAUSE is clickable only while running (R400 ON).  Clicking PAUSE when B01
is OFF pulses ``B04`` ON for 500 ms.  When B01 is ON, PAUSE is yellow and
clicking sends nothing.

PAUSE button color: yellow when B01 is ON, light blue when B01 is OFF.

``B01`` (pause flag) and ``R400`` (running) are polled every 400 ms.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .initialize import PlcInitializeController

#: Start pulse bit sent to the PLC (500 ms ON).
RUN_SEND_DEVICE = "B03"
#: Pause pulse bit sent to the PLC (500 ms ON, only when B01 is OFF).
PAUSE_SEND_DEVICE = "B04"
#: Bit the PLC holds ON while the machine is running.
RUNNING_DEVICE = "R400"
#: PAUSE FLAG bit: ON means machine is paused.
PAUSE_FLAG_DEVICE = "B01"

#: How often the running / pause-flag bits are polled (milliseconds).
POLL_INTERVAL_MS = 400
#: How long B03 / B04 pulses are held ON (milliseconds).
RUN_PULSE_MS = 500
PAUSE_PULSE_MS = 500


class PlcRunController(QObject):
    """Send B03 (start) / B04 (pause) pulses; track R400 (running) and B01 (pause flag)."""

    running_changed = pyqtSignal(bool)        # running? (R400)
    pause_flag_changed = pyqtSignal(bool)     # pause flag? (B01)
    failed = pyqtSignal(str)                  # human-readable failure message

    _poll_done = pyqtSignal(object)  # (running: bool, pause_flag: bool) | error text
    _write_done = pyqtSignal(object)  # error text | None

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
        self._pause_flag = False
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

    @property
    def pause_flag(self) -> bool:
        """Last state reported by the PLC bit B01 (never optimistic)."""
        return self._pause_flag

    # ── Send (operator clicks) ────────────────────────────────────────────
    def request_start(self) -> bool:
        """Queue B03 pulse ON for 500 ms.

        Clickable when initialized and NOT running normally (R400 ON with
        B01 OFF).  When paused (R400 ON with B01 ON), START resumes.
        """
        if not self._initialize.initialized or self._write_busy:
            return False
        # Disabled when running normally (R400 ON, B01 OFF).
        if self._running and not self._pause_flag:
            return False
        if self._plc.status != STATUS_CONNECTED:
            return False
        self._write_busy = True
        threading.Thread(target=self._write_start, daemon=True).start()
        return True

    def request_pause(self) -> bool:
        """Queue B04 pulse ON for 500 ms. Only when B01 is OFF.

        Clickable whenever running (R400 ON).  When B01 is ON the button is
        yellow but clicking sends nothing.
        """
        if not self._running or self._write_busy or self._pause_flag:
            return False
        if self._plc.status != STATUS_CONNECTED:
            return False
        self._write_busy = True
        threading.Thread(target=self._write_pause, daemon=True).start()
        return True

    def _write_start(self) -> None:
        """Pulse B03 ON for RUN_PULSE_MS then OFF."""
        try:
            self._plc.write_device(RUN_SEND_DEVICE, True)
            time.sleep(RUN_PULSE_MS / 1000.0)
            self._plc.write_device(RUN_SEND_DEVICE, False)
        except Exception as exc:
            self._write_done.emit(str(exc))
        else:
            self._write_done.emit(None)

    def _write_pause(self) -> None:
        """Pulse B04 ON for PAUSE_PULSE_MS then OFF."""
        try:
            self._plc.write_device(PAUSE_SEND_DEVICE, True)
            time.sleep(PAUSE_PULSE_MS / 1000.0)
            self._plc.write_device(PAUSE_SEND_DEVICE, False)
        except Exception as exc:
            self._write_done.emit(str(exc))
        else:
            self._write_done.emit(None)

    def _on_write_done(self, error: object) -> None:
        self._write_busy = False
        if error is not None:
            self.failed.emit(f"PLC write failed (RUN/PAUSE): {error}")
        # Success alone never changes running / pause flag: only the poll does.

    # ── Poll (R400 + B01 every 400 ms while connected) ───────────────────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        self._poll_busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            running_bits = self._plc.read_bits(RUNNING_DEVICE, 1)
            pause_bits = self._plc.read_bits(PAUSE_FLAG_DEVICE, 1)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit((bool(running_bits[0]), bool(pause_bits[0])))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            self._set_running(False)
            self._set_pause_flag(False)
            message = f"Running/pause state read failed: {payload}"
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            self._set_running(False)
            self._set_pause_flag(False)
            return
        running, pause_flag = payload
        self._set_running(running)
        self._set_pause_flag(pause_flag)

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._set_running(False)
            self._set_pause_flag(False)

    def _set_running(self, on: bool) -> None:
        if on == self._running:
            return
        self._running = on
        self.running_changed.emit(on)

    def _set_pause_flag(self, on: bool) -> None:
        if on == self._pause_flag:
            return
        self._pause_flag = on
        self.pause_flag_changed.emit(on)
