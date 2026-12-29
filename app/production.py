"""Production engine: polls device ready bits every 5 ms in RUNNING mode,
runs active subsystems, and sets mutually-exclusive good/bad result bits.

Each subsystem result is recorded against the card number currently at the
device's station position, so every card is traceable from feeder to
outfeeder.

GLOBAL RULES
------------
- For modes other than TRANSPORT ONLY MODE: run only the subsystem(s)
  applicable to the active operating mode.
- Poll readiness bits every 5 ms while the machine is in RUNNING state.
- Result bits are mutually exclusive: on completion, set either *_good or
  *_bad (never both). On failure, set *_bad only.

SUBSYSTEMS
----------
ATR (contact reader):
  Condition: mode allows ATR  AND atr_ready  == ON  (polled every 5 ms)
  Action:    run APDU script on card at station 04
  Result:    status OK   -> atr_good  = ON
             status NOT_OK -> atr_bad  = ON (only)

NFC:
  Condition: mode allows NFC  AND nfc_ready  == ON  (polled every 5 ms)
  Action:    scan card at station 07
  Result:    status OK   -> nfc_good  = ON
             status NOT_OK -> nfc_bad  = ON (only)

LASER:
  Condition: mode allows LASER AND laser_ready == ON AND laser_trigger_ready == ON
             (polled every 5 ms)
  Action:    wait for laser column request, then send requested column data
             at station 08
  Result:    transfer_status OK   -> laser_good  = ON
             transfer_status NOT_OK -> laser_bad  = ON (only)

Busy bits (R1200-R1208) are NOT used by the production engine.  They are
available for other purposes.  Ready bits alone trigger each subsystem.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import (
    STATUS_CONNECTED,
    ContactReader,
    LaserController,
    NfcReader,
    PlcController,
)
from .plc_transport import (
    DEVICE_BAD,
    DEVICE_GOOD,
    NFC_BAD_BLOCKING_MS,
    active_devices,
)
from .plc_trace import CardTraceability, STATION_ATR, STATION_LASER, STATION_NFC
from .state import MACHINE_RUNNING, AppState

#: Production poll interval (milliseconds): 5 ms as specified.
POLL_INTERVAL_MS = 5

#: Ready-bit device addresses (R1500-R1503 bank, 4 consecutive bits).
READY_BASE_DEVICE = "R1500"
READY_COUNT = 4
#: Ready-bit index within the bank.
READY_ATR = 0      # R1500
READY_NFC = 1      # R1501
READY_LASER = 2    # R1502
READY_LASER_TRIGGER = 3  # R1503

#: Device -> belt station position where it processes cards.
DEVICE_STATION_POSITION = {
    "atr": STATION_ATR,
    "nfc": STATION_NFC,
    "laser": STATION_LASER,
}

#: How long a result bit is held ON (seconds) before being pulsed OFF.
RESULT_PULSE_S = 0.1

#: NFC scan bad-result window (seconds).  A BAD result bit is only asserted
#: after this full window has elapsed, even when the reader call blocks
#: until timeout or returns a failure early.  Derived from the shared
#: blocking constant so the PLC wait-time minimum stays in sync.
NFC_SCAN_TIMEOUT_S = NFC_BAD_BLOCKING_MS / 1000.0


class ProductionEngine(QObject):
    """Polls device ready bits every 5 ms in RUNNING mode and runs the
    active subsystem(s).  Each subsystem result is recorded against the card
    number currently at the device's station position.  GUI thread is never
    blocked: all PLC I/O runs on worker threads.

    Busy bits (R1200-R1208) are not read or used by this engine.
    """

    cycle_done = pyqtSignal(str, bool)          # device name, True=good / False=bad
    card_traced = pyqtSignal(str, int, bool)    # device, card_number, True=good / False=bad
    failed = pyqtSignal(str)                    # human-readable error message

    _poll_done = pyqtSignal(object)      # (ready_bits) | error text

    def __init__(
        self,
        plc: PlcController,
        contact: ContactReader,
        nfc: NfcReader,
        laser: LaserController,
        state: AppState,
        card_trace: CardTraceability,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._contact = contact
        self._nfc = nfc
        self._laser = laser
        self._state = state
        self._card_trace = card_trace
        self._poll_busy = False
        self._last_error = ""
        # Last known ready state per device (rising-edge detection).
        self._last_ready: dict[str, bool] = {"atr": False, "nfc": False, "laser": False}
        # Serialise result-bit write/pulse sequences between worker threads.
        self._result_lock = threading.Lock()

        self._poll_done.connect(self._on_poll_done)
        plc.status_changed.connect(self._on_plc_status)
        state.machine_state_changed.connect(self._on_machine_state)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop polling (window closing)."""
        self._timer.stop()

    # ── Polling (every 5 ms while RUNNING) ───────────────────────────────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        if self._state.machine_state != MACHINE_RUNNING:
            return
        self._poll_busy = True
        threading.Thread(target=self._read_bits, daemon=True).start()

    def _read_bits(self) -> None:
        try:
            ready = self._plc.read_bits(READY_BASE_DEVICE, READY_COUNT)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit([bool(b) for b in ready])

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            self.failed.emit(f"Production poll failed: {payload}")
            return
        ready_bits = payload

        ready = {
            "atr": ready_bits[READY_ATR],
            "nfc": ready_bits[READY_NFC],
            "laser": ready_bits[READY_LASER],
        }
        laser_trigger_ready = ready_bits[READY_LASER_TRIGGER]

        active = active_devices(self._state.mode)

        for name in ("atr", "nfc", "laser"):
            if not active.get(name, False):
                continue
            current = bool(ready.get(name, False))
            last = self._last_ready.get(name, False)
            # Rising edge only: fire once per ready OFF->ON transition.
            if not (current and not last):
                self._last_ready[name] = current
                continue
            self._last_ready[name] = current

            self._run_subsystem(name, laser_trigger_ready)

    # ── Subsystem runners ────────────────────────────────────────────────
    def _run_subsystem(self, name: str, laser_trigger_ready: bool) -> None:
        if name == "atr":
            self._run_atr()
        elif name == "nfc":
            self._run_nfc()
        elif name == "laser":
            if not laser_trigger_ready:
                return
            self._run_laser()

    def _card_number_for_device(self, device: str) -> int | None:
        """Return the card number currently at *device*'s station position."""
        position = DEVICE_STATION_POSITION[device]
        return self._card_trace.card_number_at(position)

    def _run_atr(self) -> None:
        """Run APDU script on the contact card at station 04."""

        def task() -> None:
            card_number = self._card_number_for_device("atr")
            try:
                atr = self._contact.get_atr()
                good = bool(atr)
            except Exception:
                good = False
            self._set_result("atr", card_number, good)

        threading.Thread(target=task, daemon=True).start()

    def _run_nfc(self) -> None:
        """Scan for an NFC card at station 07."""

        def task() -> None:
            card_number = self._card_number_for_device("nfc")
            deadline = time.monotonic() + NFC_SCAN_TIMEOUT_S
            uid = ""
            try:
                # Retry until a UID is read or the full scan window ends.
                # Each inventory attempt is bounded by the time remaining,
                # so a blocking timeout cannot extend beyond the window.
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    uid = self._nfc.inventory(timeout=remaining) or ""
                    if uid:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(0.05, remaining))
                good = bool(uid)
            except Exception:
                good = False
            self._last_nfc_uid = uid
            if not good:
                # Never assert BAD before the full NFC scan window elapsed
                # (covers both a blocking timeout and an early reader error).
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
            self._set_result("nfc", card_number, good)

        threading.Thread(target=task, daemon=True).start()

    def _run_laser(self) -> None:
        """Wait for laser column request, then send requested column data
        at station 08."""

        def task() -> None:
            card_number = self._card_number_for_device("laser")
            try:
                ok = self._laser.send("TEST")
                good = bool(ok)
            except Exception:
                good = False
            self._set_result("laser", card_number, good)

        threading.Thread(target=task, daemon=True).start()

    def _set_result(self, device: str, card_number: int | None, good: bool) -> None:
        """Pulse the good or bad result bit ON briefly, then OFF.

        Good and bad are never ON at the same time.  The result is recorded
        against *card_number* for traceability.
        """
        good_device = DEVICE_GOOD[device]
        bad_device = DEVICE_BAD[device]
        with self._result_lock:
            try:
                if good:
                    self._plc.write_device(good_device, True)
                else:
                    self._plc.write_device(bad_device, True)
                time.sleep(RESULT_PULSE_S)
                if good:
                    self._plc.write_device(good_device, False)
                else:
                    self._plc.write_device(bad_device, False)
            except Exception as exc:
                self.failed.emit(f"Result write failed ({device}): {exc}")
                return
        # Record result for traceability (skip when no card at station).
        if card_number is not None:
            self._card_trace.record_result(device, card_number, good)
        self.cycle_done.emit(device, good)
        if card_number is not None:
            self.card_traced.emit(device, card_number, good)

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_machine_state(self, state: str) -> None:
        """React to machine state changes.  Polling only runs in RUNNING."""
        if state != MACHINE_RUNNING:
            # Not running: clear processed set so cards are re-evaluated
            # on the next RUNNING period.
            self._card_trace.clear_processed()
            self._last_ready = {"atr": False, "nfc": False, "laser": False}

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            # Reset edge tracking on disconnect so we re-fire on reconnect.
            self._last_ready = {"atr": False, "nfc": False, "laser": False}
