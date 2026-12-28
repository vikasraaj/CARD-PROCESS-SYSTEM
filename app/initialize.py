"""PLC initialize handshake: pulse B02, confirm with R300.

The software polls the PLC bit ``R300`` every 400 ms while connected to
track whether the machine is initialized.

- ``R300`` ON  -> toolbar button shows green "INITIALIZED" and is
  **disabled** (not clickable).
- ``R300`` OFF -> toolbar button shows red "INITIALIZE" and is clickable.

Clicking INITIALIZE while not initialized pulses ``B02`` ON for
500 ms, then OFF, on a worker thread (the GUI never blocks).  The machine
is marked initialized only when the poll sees ``R300`` come ON — never
optimistically on the click or the write succeeding.

``R300`` can drop back OFF at any time (emergency stop, power cut); the
next poll returns the button to the red "INITIALIZE" state so the
operator can initialize again.  Nothing latches the initialized state in
the UI.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController

#: Bit sent to the PLC when the operator clicks INITIALIZE.
INITIALIZE_SEND_DEVICE = "B02"
#: Bit the PLC holds ON while the machine is initialized.
INITIALIZED_DEVICE = "R300"

#: How often the initialized bit is polled (milliseconds).
POLL_INTERVAL_MS = 400
#: How long the B02 initialize start bit is held ON (milliseconds).
INITIALIZE_PULSE_MS = 500


class PlcInitializeController(QObject):
    """Send B02 on request; track R300 (initialized) by polling."""

    state_changed = pyqtSignal(bool)  # initialized?
    failed = pyqtSignal(str)          # human-readable failure message

    _poll_done = pyqtSignal(object)   # bool | error text
    _write_done = pyqtSignal(object)  # error text | None

    def __init__(self, plc: PlcController, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._plc = plc
        self._initialized = False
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
    def initialized(self) -> bool:
        """Last state reported by the PLC bit R300 (never optimistic)."""
        return self._initialized

    # ── Send (operator click) ─────────────────────────────────────────────
    def request_initialize(self) -> bool:
        """Queue the B02 start bit. False when it must not/can not send.

        Sends nothing while already initialized (R300 ON) or while a
        previous send is still in flight, and nothing while the PLC is
        not connected.
        """
        if self._initialized or self._write_busy:
            return False
        if self._plc.status != STATUS_CONNECTED:
            return False
        self._write_busy = True
        threading.Thread(target=self._write, daemon=True).start()
        return True

    def _write(self) -> None:
        """Pulse B02 ON for INITIALIZE_PULSE_MS then OFF.

        Runs on a worker thread, so the 500 ms hold never blocks the GUI.
        R300 is the source of truth for initialized state; the pulse alone
        never marks the machine initialized.
        """
        try:
            self._plc.write_device(INITIALIZE_SEND_DEVICE, True)
            time.sleep(INITIALIZE_PULSE_MS / 1000.0)
            self._plc.write_device(INITIALIZE_SEND_DEVICE, False)
        except Exception as exc:
            self._write_done.emit(str(exc))
        else:
            self._write_done.emit(None)

    def _on_write_done(self, error: object) -> None:
        self._write_busy = False
        if error is not None:
            self.failed.emit(f"PLC write failed (INITIALIZE): {error}")
        # Success alone never marks initialized: only the R300 poll does.

    # ── Poll (R300 every 400 ms while connected) ──────────────────────────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        self._poll_busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            bits = self._plc.read_bits(INITIALIZED_DEVICE, 1)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit(bool(bits[0]))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            # Unknown while reads fail: fail safe to not-initialized.
            self._set_initialized(False)
            message = f"Initialize state read failed: {payload}"
            if message != self._last_error:
                self._last_error = message
                self.failed.emit(message)
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            self._set_initialized(False)
            return
        self._set_initialized(bool(payload))

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._set_initialized(False)

    def _set_initialized(self, on: bool) -> None:
        if on == self._initialized:
            return
        self._initialized = on
        self.state_changed.emit(on)
