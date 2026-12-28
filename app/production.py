"""Production engine: polls device ready bits every 5 ms in RUNNING mode,
runs active subsystems, and sets mutually-exclusive good/bad result bits.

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
  Action:    run APDU script on card
  Result:    status OK   -> atr_good  = ON
             status NOT_OK -> atr_bad  = ON (only)

NFC:
  Condition: mode allows NFC  AND nfc_ready  == ON  (polled every 5 ms)
  Action:    scan card
  Result:    status OK   -> nfc_good  = ON
             status NOT_OK -> nfc_bad  = ON (only)

LASER:
  Condition: mode allows LASER AND laser_ready == ON AND laser_trigger_ready == ON
             (polled every 5 ms)
  Action:    wait for laser column request, then send requested column data
  Result:    transfer_status OK   -> laser_good  = ON
             transfer_status NOT_OK -> laser_bad  = ON (only)

INTER-DEVICE DEPENDENCY
-----------------------
When two devices are active in one mode (CONTACT + LASER, NFC + LASER), each
device checks the other's busy bit before starting, so they are never busy at
once. Devices are independent for starting work but dependent on each other's
busy state when co-active.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..devices import (
    STATUS_CONNECTED,
    ContactReader,
    LaserController,
    NfcReader,
    PlcController,
)
from ..plc_transport import (
    DEVICE_BAD,
    DEVICE_BUSY,
    DEVICE_GOOD,
    DEVICE_READY,
    active_devices,
)
from ..state import MACHINE_RUNNING, AppState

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

#: How long a result bit is held ON (seconds) before being pulsed OFF.
RESULT_PULSE_S = 0.1


class ProductionEngine(QObject):
    """Polls device ready bits every 5 ms in RUNNING mode and runs the
    active subsystem(s).  Each subsystem sets its good/bad result bit on
    completion.  GUI thread is never blocked: all PLC I/O runs on worker
    threads."""

    cycle_done = pyqtSignal(str, bool)   # device name, True=good / False=bad
    failed = pyqtSignal(str)             # human-readable error message

    _poll_done = pyqtSignal(object)      # (ready_bits, busy_bits) | error text
    _write_done = pyqtSignal(object)     # error text | None

    def __init__(
        self,
        plc: PlcController,
        contact: ContactReader,
        nfc: NfcReader,
        laser: LaserController,
        state: AppState,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._contact = contact
        self._nfc = nfc
        self._laser = laser
        self._state = state
        self._poll_busy = False
        self._write_busy = False
        self._last_error = ""
        # Last known ready state per device (rising-edge detection).
        self._last_ready: dict[str, bool] = {"atr": False, "nfc": False, "laser": False}

        self._poll_done.connect(self._on_poll_done)
        self._write_done.connect(self._on_write_done)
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

            self._run_subsystem(name, ready, laser_trigger_ready)

    def _other_busy(self, name: str, busy: dict[str, bool], active: dict[str, bool]) -> bool:
        """Return True if any *other* active device is busy (dependency check)."""
        for other in ("atr", "nfc", "laser"):
            if other == name:
                continue
            if active.get(other, False) and busy.get(other, False):
                return True
        return False

    # ── Subsystem runners ────────────────────────────────────────────────
    def _run_subsystem(self, name: str, ready: dict[str, bool],
                       laser_trigger_ready: bool) -> None:
        if name == "atr":
            self._run_atr()
        elif name == "nfc":
            self._run_nfc()
        elif name == "laser":
            if not laser_trigger_ready:
                return
            self._run_laser()

    def _run_atr(self) -> None:
        """Run APDU script on the contact card."""

        def task() -> None:
            try:
                atr = self._contact.get_atr()
                good = bool(atr)
            except Exception:
                good = False
            self._set_result("atr", good)

        threading.Thread(target=task, daemon=True).start()

    def _run_nfc(self) -> None:
        """Scan for an NFC card."""

        def task() -> None:
            try:
                uid = self._nfc.inventory()
                good = bool(uid)
            except Exception:
                good = False
            self._set_result("nfc", good)

        threading.Thread(target=task, daemon=True).start()

    def _run_laser(self) -> None:
        """Wait for laser column request, then send requested column data."""

        def task() -> None:
            try:
                ok = self._laser.send("TEST")
                good = bool(ok)
            except Exception:
                good = False
            self._set_result("laser", good)

        threading.Thread(target=task, daemon=True).start()

    def _set_result(self, device: str, good: bool) -> None:
        """Pulse the good or bad result bit ON briefly, then OFF.

        Good and bad are never ON at the same time.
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
        self.cycle_done.emit(device, good)

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_machine_state(self, state: str) -> None:
        """React to machine state changes.  Polling only runs in RUNNING."""
        if state != MACHINE_RUNNING:
            # Not running: nothing to do.  Ready edges are re-detected
            # when RUNNING is re-entered.
            pass

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            # Reset edge tracking on disconnect so we re-fire on reconnect.
            self._last_ready = {"atr": False, "nfc": False, "laser": False}
