"""Measure machine speed (cards/hour) from R1000 while running.

There is no measure button: measurement runs automatically while the
machine is running (PLC bit ``R400`` ON, see ``app/run_control.py``).
While running, ``R1000`` is polled every 20 ms on a worker thread and
its rising edges are timestamped.  The displayed speed is the trailing
average over the last window (10 seconds by default):

    cards/hour = edges_in_window * 3600 / window_seconds

Outside running the bit is never polled and the speed reads 0.  The
first sample after starting only sets the baseline level, so a bit
already ON does not count as an edge.  A failed read clears the window
(fail-safe 0, de-duplicated failure signal) until good reads resume;
reads never pile up behind a slow link (busy guard), so pulses shorter
than the poll interval may be missed — again, the result is the
window average.

If the machine state is IDLE the speed is always zero: entering IDLE
clears the window and stops polling even if ``R400`` still signals
running, until the machine leaves IDLE again.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .run_control import PlcRunController
from .state import MACHINE_IDLE, AppState

#: Bit whose rising edges are counted as cards for the speed average.
SPEED_PULSE_DEVICE = "R1000"

#: Trailing averaging window (seconds) and poll interval (milliseconds).
WINDOW_SECONDS = 14.0
POLL_INTERVAL_MS = 20


class PlcSpeedMeasure(QObject):
    """Continuously average R1000 edges into cards/hour while running."""

    speed_changed = pyqtSignal(int)  # cards per hour
    failed = pyqtSignal(str)         # de-duplicated read-failure message

    _bits_ready = pyqtSignal(object)  # bool | error text

    def __init__(
        self,
        plc: PlcController,
        run_control: PlcRunController,
        state: AppState | None = None,
        parent: QObject | None = None,
        window_seconds: float = WINDOW_SECONDS,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._state = state
        self._window_seconds = float(window_seconds)
        self._running = False
        self._busy = False
        self._prev: bool | None = None
        self._edges: deque[float] = deque()
        self._speed = 0
        self._last_error = ""

        self._bits_ready.connect(self._on_bits)
        run_control.running_changed.connect(self._on_running_changed)
        if self._state is not None:
            self._state.machine_state_changed.connect(self._on_machine_state)
        if run_control.running:  # already running when constructed
            self._on_running_changed(True)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop measuring/polling (window closing)."""
        self._running = False
        self._timer.stop()

    @property
    def measuring(self) -> bool:
        return self._running and not self._is_idle()

    @property
    def speed(self) -> int:
        """Current average speed in cards/hour (0 while not running/idle)."""
        return self._speed

    def _is_idle(self) -> bool:
        return self._state is not None and self._state.machine_state == MACHINE_IDLE

    def _on_machine_state(self, machine_state: str) -> None:
        if machine_state == MACHINE_IDLE:
            # IDLE means zero speed, whatever R400 says.
            self._prev = None
            self._edges.clear()
            self._emit_speed(0)

    # ── Running gate ──────────────────────────────────────────────────────
    def _on_running_changed(self, running: bool) -> None:
        self._running = running
        self._prev = None
        self._edges.clear()
        self._emit_speed(0)

    # ── Polling (only while running) ──────────────────────────────────────
    def _poll(self) -> None:
        if not self.measuring or self._busy:
            return
        if self._plc.status != STATUS_CONNECTED:
            return
        self._busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            bits = self._plc.read_bits(SPEED_PULSE_DEVICE, 1)
        except Exception as exc:
            self._bits_ready.emit(str(exc))
            return
        self._bits_ready.emit(bool(bits[0]))

    def _on_bits(self, payload: object) -> None:
        self._busy = False
        if not self.measuring:
            return
        if isinstance(payload, str):
            # Unknown pulse state: drop the window, fail safe to 0.
            self._prev = None
            self._edges.clear()
            self._emit_speed(0)
            message = f"Speed read failed: {payload}"
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            return
        now = time.monotonic()
        on = bool(payload)
        if self._prev is not None and on and not self._prev:
            self._edges.append(now)
        self._prev = on
        cutoff = now - self._window_seconds
        while self._edges and self._edges[0] <= cutoff:
            self._edges.popleft()
        self._emit_speed(int(round(len(self._edges) * 3600.0 / self._window_seconds)))

    def _emit_speed(self, speed: int) -> None:
        if speed == self._speed:
            return
        self._speed = speed
        self.speed_changed.emit(speed)
