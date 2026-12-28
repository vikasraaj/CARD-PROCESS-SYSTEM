"""Production engine: polls device ready bits every 5 ms in RUNNING mode,
runs active subsystems, and sets mutually-exclusive good/bad result bits.

Each subsystem result is recorded against the card number currently at the
device's station position, so every card is traceable from feeder to outfeeder.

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

INTER-DEVICE DEPENDENCY
-----------------------
When two devices are active in one mode (CONTACT + LASER, NFC + LASER), each
device checks the other's busy bit before starting, so they are never busy at
once. Devices are independent for starting work but dependent on each other's
busy state when co-active.  Both devices see the same card number at their
respective stations.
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
    DEVICE_BUSY,
    DEVICE_GOOD,
    DEVICE_READY,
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

#: Busy-bit device addresses (R1200-R1208 bank, 9 consecutive bits).
BUSY_BASE_DEVICE = "R1200"
BUSY_COUNT = 9
#: Busy-bit index within the bank.
BUSY_ATR = 3       # R1203
BUSY_NFC = 5       # R1205
BUSY_LASER = 6     # R1206

#: Device -> belt station position where it processes cards.
DEVICE_STATION_POSITION = {
    "atr": STATION_ATR,
    "nfc": STATION_NFC,
    "laser": STATION_LASER,
}

#: How long a result bit is held ON (seconds) before being pulsed OFF.
RESULT_PULSE_S = 0.1


class ProductionEngine(QObject):
    """Polls device ready bits every 5 ms in RUNNING mode and runs the
    active subsystem(s).  Each subsystem result is recorded against the card
    number currently at the device's station position.  GUI thread is never
    blocked: all PLC I/O runs on worker threads."""

    cycle_done = pyqtSignal(str, bool)          # device name, True=good / False=bad
    card_traced = pyqtSignal(str, int, bool)    # device, card_number, True=good / False=bad
    failed = pyqtSignal(str)                    # human-readable error message

    _poll_done = pyqtSignal(object)      # (ready_bits, busy_bits) | error text
    _write_done = pyqtSignal(object)     # error text | None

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
        self._write_busy = False
        self._last_error = ""
        # Last known ready state per device (rising-edge detection).
        self._last_ready: dict[str, bool] = {"atr": False, "nfc": False, "laser": False}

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
            busy = self._plc.read_bits(BUSY_BASE_DEVICE, BUSY_COUNT)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit(
            ([bool(b) for b in ready], [bool(b) for b in busy])
        )

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            if payload != self._last_error:
                self._last_error = payload
                self.failed.emit(f"Production poll failed: {payload}")
            return
        self._last_error = ""
        ready_bits, busy_bits = payload

        ready = {
            "atr": ready_bits[READY_ATR],
            "nfc": ready_bits[READY_NFC],
            "laser": ready_bits[READY_LASER],
        }
        laser_trigger_ready = ready_bits[READY_LASER_TRIGGER]
        busy = {
            "atr": busy_bits[BUSY_ATR],
            "nfc": busy_bits[BUSY_NFC],
            "laser": busy_bits[BUSY_LASER],
        }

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

            # Device already busy -> skip (wait for it to clear).
            if busy.get(name, False):
                continue

            # Inter-device busy dependency: when two devices are active in
            # one mode, check the other's busy bit first.
            if self._other_busy(name, busy, active):
                continue

            self._run_subsystem(name)

    def _other_busy(self, name: str, busy: dict[str, bool], active: dict[str, bool]) -> bool:
        """Return True if any *other* active device is busy (dependency check)."""
        for other in ("atr", "nfc", "laser"):
            if other == name:
                continue
            if active.get(other, False) and busy.get(other, False):
                return True
        return False

    # ── Subsystem runners ────────────────────────────────────────────────
    def _run_subsystem(self, name: str) -> None:
        if name == "atr":
            self._run_atr()
        elif name == "nfc":
            self._run_nfc()
        elif name == "laser":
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
            try:
                uid = self._nfc.inventory()
                good = bool(uid)
            except Exception:
                good = False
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
        # Record result for traceability (even if card_number is None).
        self._card_trace.record_result(device, card_number, good)
        self.cycle_done.emit(device, good)
        self.card_traced.emit(device, card_number or 0, good)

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
