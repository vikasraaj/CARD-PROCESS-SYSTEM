"""Measure the average machine speed from the R1000 pulse bit.

On request, the controller polls ``R1000`` every 20 ms for a fixed
window (10 seconds by default) and counts rising edges (OFF -> ON).
The average speed is ``edges * 60 / window_seconds`` (units per
minute), reported once when the window ends.  Outside a measurement
the bit is never polled.

Care taken here:

- Reads run on worker threads with a busy guard, so a slow PLC can
  never pile up overlapping reads behind the 20 ms ticks.
- The first sample only establishes the baseline level; a bit already
  ON when measurement starts is not counted as an edge.
- A failed read or a disconnect aborts the measurement (reported via
  ``failed``) instead of publishing a bogus average.
- Pulses shorter than the poll interval may be missed on a slow link;
  the result is an average over the window, as intended.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController

#: Bit whose rising edges are counted as machine-speed pulses.
SPEED_PULSE_DEVICE = "R1000"

#: Default measurement window (seconds) and poll interval (milliseconds).
MEASURE_WINDOW_SECONDS = 10.0
POLL_INTERVAL_MS = 20


class PlcSpeedMeasure(QObject):
    """Count R1000 rising edges over a timed window; report the average."""

    finished = pyqtSignal(int, int, float)  # average/min, edge count, window s
    progress = pyqtSignal(int)              # whole seconds remaining
    failed = pyqtSignal(str)

    _bits_ready = pyqtSignal(object)        # bool | error text

    def __init__(
        self,
        plc: PlcController,
        parent: QObject | None = None,
        window_seconds: float = MEASURE_WINDOW_SECONDS,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._window_seconds = float(window_seconds)
        self._active = False
        self._busy = False
        self._deadline = 0.0
        self._count = 0
        self._prev: bool | None = None
        self._last_progress: int | None = None

        self._bits_ready.connect(self._on_bits)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop measuring/polling (window closing)."""
        self._active = False
        self._timer.stop()

    @property
    def measuring(self) -> bool:
        return self._active

    # ── Start ─────────────────────────────────────────────────────────────
    def start(self) -> bool:
        """Begin a measurement window. False when not possible now."""
        if self._active or self._plc.status != STATUS_CONNECTED:
            return False
        self._active = True
        self._count = 0
        self._prev = None
        self._deadline = time.monotonic() + self._window_seconds
        self._last_progress = None
        self._emit_progress()
        return True

    # ── Polling (only while a measurement is active) ──────────────────────
    def _poll(self) -> None:
        if not self._active or self._busy:
            return
        if self._plc.status != STATUS_CONNECTED:
            self._abort("PLC disconnected during speed measurement")
            return
        if time.monotonic() >= self._deadline:
            self._finish()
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
        if not self._active:
            return
        if isinstance(payload, str):
            self._abort(f"Speed measurement read failed: {payload}")
            return
        if time.monotonic() >= self._deadline:
            self._finish()
            return
        on = bool(payload)
        if self._prev is not None and on and not self._prev:
            self._count += 1
        self._prev = on
        self._emit_progress()

    def _emit_progress(self) -> None:
        seconds_left = self._deadline - time.monotonic()
        remaining = max(0, int(seconds_left + 0.999)) if seconds_left > 0 else 0
        if remaining != self._last_progress:
            self._last_progress = remaining
            self.progress.emit(remaining)

    def _finish(self) -> None:
        if not self._active:
            return
        self._active = False
        average = int(round(self._count * 60.0 / self._window_seconds))
        self.finished.emit(average, self._count, self._window_seconds)

    def _abort(self, message: str) -> None:
        if not self._active:
            return
        self._active = False
        self.failed.emit(message)

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED and self._active:
            self._abort("PLC disconnected during speed measurement")
