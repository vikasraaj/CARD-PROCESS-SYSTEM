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
- A GOOD result bit is pulsed ON for 100 ms then OFF. A BAD result bit is
  turned ON when the device wait time ends (deadline from the ready edge,
  using that device's PLC wait register) and then latched ON until the belt
  moves (the engine then writes it OFF) or the PLC itself turns it OFF, in
  every working mode.

SUBSYSTEMS
----------
ATR (contact reader):
  Condition: mode allows ATR  AND atr_ready  == ON  (rising edge)
  Action:    run the loaded APDU script on the card at station 04; its
             first GET DATA (Q) response is the chip number
  Result:    script OK     -> atr_good = ON, chip number recorded
             script failed -> atr_bad  = ON (only)

NFC:
  Condition: mode allows NFC  AND nfc_ready  == ON  (rising edge)
  Action:    scan card at station 07
  Result:    status OK   -> nfc_good  = ON
             status NOT_OK -> nfc_bad  = ON (only)

LASER:
  Condition: mode allows LASER AND laser_ready == ON AND laser_trigger_ready == ON
             (rising edge of the two together)
  Action:    send the card's PNUMBER from the loaded data file to the laser
             for the card at station 08
  Result:    sent OK        -> laser_good = ON
             not sent       -> laser_bad  = ON (only)

Card numbers and job data are captured on the poll that sees the ready
edge, so a worker thread always reports against the card that triggered
it even if the belt moves on while the device is working.

Busy bits (R1200-R1208) are NOT used by the production engine.  They are
available for other purposes.  Ready bits alone trigger each subsystem.
"""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from typing import Protocol

from .apdu import APDUScript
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
    WAIT_DEFAULT_MS,
    WAIT_DEVICE,
    WAIT_MAX_MS,
    WAIT_MIN_MS,
    active_device_names,
    active_devices,
)
from .plc_trace import CardTraceability, STATION_ATR, STATION_LASER, STATION_NFC
from .state import MACHINE_IDLE, MACHINE_PAUSED, MACHINE_READY, MACHINE_RUNNING, AppState


class JobSource(Protocol):
    """The loaded job the production engine reads (implemented by CONTROLS)."""

    @property
    def apdu_script(self) -> APDUScript | None: ...

    def pnumber_for(self, card_number: int) -> str: ...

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

#: How long a GOOD result bit is held ON (seconds) before being pulsed OFF.
#: BAD result bits are latched ON until the next belt move (or until the PLC
#: clears them itself).
RESULT_PULSE_S = 0.1

#: NFC scan bad-result window (seconds).  A BAD result bit is only asserted
#: after this full window has elapsed, even when the reader call blocks
#: until timeout or returns a failure early.  Derived from the shared
#: blocking constant so the PLC wait-time minimum stays in sync.
NFC_SCAN_TIMEOUT_S = NFC_BAD_BLOCKING_MS / 1000.0


class _Cycle:
    """Per-card device cycle state shared by the task and wait-time watchdog."""

    __slots__ = (
        "device",
        "card_number",
        "started",
        "lock",
        "finished",
        "good",
        "pending_bad",
        "bit_handled",
        "cancelled",
        "wait_ready",
        "wait_ms",
        "deadline",
        "generation",
    )

    def __init__(
        self, device: str, card_number: int | None, generation: int
    ) -> None:
        self.device = device
        self.card_number = card_number
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.finished = False
        self.good = True
        self.pending_bad = False
        self.bit_handled = False
        self.cancelled = False
        self.wait_ready = threading.Event()
        self.wait_ms = WAIT_DEFAULT_MS
        self.deadline = self.started
        self.generation = generation


class ProductionEngine(QObject):
    """Polls device ready bits every 5 ms in RUNNING mode and runs the
    active subsystem(s).  Each subsystem result is recorded against the card
    number currently at the device's station position.  GUI thread is never
    blocked: all PLC I/O runs on worker threads.

    Busy bits (R1200-R1208) are not read or used by this engine.
    """

    cycle_done = pyqtSignal(str, bool)          # device name, True=good / False=bad
    #: device, card_number, True=good / False=bad, chip number ("" if none)
    card_traced = pyqtSignal(str, int, bool, str)
    #: level, human-readable lifecycle/debug message for the main software log
    debug_event = pyqtSignal(str, str)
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
        job: JobSource,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._contact = contact
        self._nfc = nfc
        self._laser = laser
        self._state = state
        self._card_trace = card_trace
        self._job = job
        self._poll_busy = False
        self._last_error = ""
        self._last_machine_state = state.machine_state
        self._plc_was_connected = plc.status == STATUS_CONNECTED
        self._warned_no_script = False
        # Last known ready state per device (rising-edge detection).
        self._last_ready: dict[str, bool] = {"atr": False, "nfc": False, "laser": False}
        # Serialise result-bit write/pulse sequences between worker threads.
        self._result_lock = threading.Lock()
        # Devices whose BAD result bit is currently latched ON by CPS until
        # the belt moves (or until the PLC clears the bit itself).
        self._bad_latches: set[str] = set()
        # Generation bumped on any belt move / reset / disconnect so pending
        # wait-time BAD assertions for older belt positions are cancelled.
        self._generation_lock = threading.Lock()
        self._cycle_generation = 0
        self._cycle_lock = threading.Lock()
        self._current_cycles: dict[str, _Cycle] = {}
        self._wait_error_logged: set[str] = set()
        # (device, card_number) cycles started but not yet resulted.  Guards
        # against running a device twice for one card (e.g. a ready bit that
        # re-rises while the first cycle is still in progress).
        self._in_flight: set[tuple[str, int]] = set()
        self._flight_started: dict[tuple[str, int], float] = {}
        self._flight_lock = threading.Lock()
        # Set on stop() so wait-time watchdog threads exit promptly.
        self._stop_event = threading.Event()

        self._poll_done.connect(self._on_poll_done)
        plc.status_changed.connect(self._on_plc_status)
        state.machine_state_changed.connect(self._on_machine_state)
        belt_stepped = getattr(card_trace, "belt_stepped", None)
        if belt_stepped is not None:
            belt_stepped.connect(self._on_belt_stepped)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop polling and wait-time watchdogs (window closing)."""
        self._stop_event.set()
        self._cancel_pending_results()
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
            # De-duplicate read errors: a failing link is polled every 5 ms
            # and must not emit dozens of identical warnings per second.
            if payload != self._last_error:
                self._last_error = payload
                self.failed.emit(f"Production poll failed: {payload}")
            return
        if self._last_error:
            self._last_error = ""
            self.debug_event.emit("OK", "Production poll recovered — ready-bit reads working again.")
        ready_bits = payload

        ready = {
            "atr": ready_bits[READY_ATR],
            "nfc": ready_bits[READY_NFC],
            # Laser cycle starts when laser ready and trigger ready are both ON.
            "laser": ready_bits[READY_LASER] and ready_bits[READY_LASER_TRIGGER],
        }

        active = active_devices(self._state.mode)

        for name in ("atr", "nfc", "laser"):
            if not active.get(name, False):
                continue
            current = bool(ready.get(name, False))
            last = self._last_ready.get(name, False)
            self._last_ready[name] = current
            # Rising edge only: fire once per ready OFF->ON transition.
            if current and not last:
                card_number = self._card_number_for_device(name)
                if self._cycle_already_started(name, card_number):
                    card_label = f"card #{card_number}" if card_number is not None else "unnumbered card"
                    self.debug_event.emit(
                        "WARN",
                        f"Skipped duplicate {name.upper()} trigger for {card_label} "
                        "(already resulted or in-flight).",
                    )
                    continue
                self._announce_start(name, card_number)
                self._run_subsystem(name, card_number)

    @staticmethod
    def _station_for(name: str) -> str:
        station = DEVICE_STATION_POSITION.get(name, 0)
        return f"station {station:02d}"

    def _announce_start(self, name: str, card_number: int | None) -> None:
        card_label = f"card #{card_number}" if card_number is not None else "unnumbered card"
        station = self._station_for(name)
        if name == "atr":
            has_script = self._job.apdu_script is not None
            action = "running APDU script" if has_script else "checking ATR (no script loaded)"
        elif name == "nfc":
            action = f"scanning (timeout {NFC_BAD_BLOCKING_MS} ms)"
        else:
            pnumber = self._job.pnumber_for(card_number) if card_number else ""
            action = f"sending PNUMBER '{pnumber}'" if pnumber else "missing PNUMBER"
        self.debug_event.emit("INFO", f"{name.upper()} ready -> {action} for {card_label} at {station}.")

    def _cycle_already_started(self, name: str, card_number: int | None) -> bool:
        """True when *name* already has a result or a running cycle for the
        card, so the card is never processed twice by the same device."""
        if card_number is None:
            return False
        if self._card_trace.result_for(name, card_number) is not None:
            return True
        with self._flight_lock:
            if (name, card_number) in self._in_flight:
                return True
            self._in_flight.add((name, card_number))
            self._flight_started[(name, card_number)] = time.monotonic()
        return False

    # ── Subsystem runners ────────────────────────────────────────────────
    def _run_subsystem(self, name: str, card_number: int | None) -> None:
        """Start one device cycle.  Card number and job data were read on the
        GUI thread at the moment the ready edge was seen."""
        with self._generation_lock:
            generation = self._cycle_generation
        cycle = _Cycle(name, card_number, generation)
        with self._cycle_lock:
            previous = self._current_cycles.get(name)
            if previous is not None:
                previous.cancelled = True
            self._current_cycles[name] = cycle
        threading.Thread(
            target=self._watch_wait_time, args=(cycle,), daemon=True
        ).start()
        if name == "atr":
            self._run_atr(card_number, self._job.apdu_script, cycle)
        elif name == "nfc":
            self._run_nfc(card_number, cycle)
        elif name == "laser":
            pnumber = self._job.pnumber_for(card_number) if card_number else ""
            self._run_laser(card_number, pnumber, cycle)

    def _card_number_for_device(self, device: str) -> int | None:
        """Return the card number currently at *device*'s station position."""
        position = DEVICE_STATION_POSITION[device]
        return self._card_trace.card_number_at(position)

    def _run_atr(
        self,
        card_number: int | None,
        script: APDUScript | None,
        cycle: _Cycle | None = None,
    ) -> None:
        """Run the loaded APDU script on the contact card at station 04."""

        def task() -> None:
            chip_no = ""
            if script is None:
                if not self._warned_no_script:
                    self._warned_no_script = True
                    self.failed.emit(
                        "No APDU script loaded: ATR station checks the ATR only "
                        "and records no chip number."
                    )
                try:
                    good = bool(self._contact.get_atr())
                except Exception:
                    good = False
            else:
                outcome = self._contact.run_script(script)
                good = outcome.ok
                chip_no = outcome.chip_no
                if not good:
                    where = f" at {outcome.failed_step}" if outcome.failed_step else ""
                    self.failed.emit(
                        f"ATR script failed for card #{card_number}{where}: "
                        f"{outcome.error or 'no response'}"
                    )
            detail = f"chip='{chip_no}'" if chip_no else "no chip number"
            self._set_result(
                "atr", card_number, good, chip_no, detail=detail, cycle=cycle
            )

        threading.Thread(target=task, daemon=True).start()

    def _run_nfc(
        self, card_number: int | None, cycle: _Cycle | None = None
    ) -> None:
        """Scan for an NFC card at station 07."""

        def task() -> None:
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
            if not good:
                # Never assert BAD before the full NFC scan window elapsed
                # (covers both a blocking timeout and an early reader error).
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
            detail = f"UID='{uid}'" if uid else "no UID read"
            self._set_result(
                "nfc", card_number, good, uid, detail=detail, cycle=cycle
            )

        threading.Thread(target=task, daemon=True).start()

    def _run_laser(
        self,
        card_number: int | None,
        pnumber: str,
        cycle: _Cycle | None = None,
    ) -> None:
        """Send the card's PNUMBER to the laser at station 08 when the
        laser trigger is ready."""

        def task() -> None:
            good = False
            if card_number is None:
                self.failed.emit("Laser not sent: no card at the laser station.")
            elif not pnumber:
                self.failed.emit(
                    f"Laser not sent: card #{card_number} has no PNUMBER in the data file."
                )
            else:
                try:
                    ok, detail = self._laser.send(pnumber)
                except Exception as exc:
                    ok, detail = False, str(exc)
                good = bool(ok)
                if not good:
                    self.failed.emit(f"Laser send failed for card #{card_number}: {detail}")
            detail = f"PNUMBER '{pnumber}'" if pnumber else "no PNUMBER in data file"
            self._set_result(
                "laser", card_number, good, "", detail=detail, cycle=cycle
            )

        threading.Thread(target=task, daemon=True).start()

    def _wait_time_ms(self, device: str) -> int:
        """Read the device wait time (ms) from the PLC and clamp it safely."""
        try:
            raw = self._plc.read_device(WAIT_DEVICE[device])
            ms = int(raw)
        except Exception as exc:
            with self._cycle_lock:
                first = device not in self._wait_error_logged
                if first:
                    self._wait_error_logged.add(device)
            if first:
                self.debug_event.emit(
                    "WARN",
                    f"{device.upper()} wait time read failed; using default "
                    f"{WAIT_DEFAULT_MS} ms: {exc}",
                )
            return WAIT_DEFAULT_MS
        with self._cycle_lock:
            self._wait_error_logged.discard(device)
        return max(WAIT_MIN_MS, min(WAIT_MAX_MS, ms))

    def _generation_changed(self, generation: int) -> bool:
        with self._generation_lock:
            return generation != self._cycle_generation

    def _cancel_pending_results(self) -> None:
        """Invalidate deferred BAD assertions for cycles already finished."""
        with self._generation_lock:
            self._cycle_generation += 1
        with self._cycle_lock:
            cycles = list(self._current_cycles.values())
            self._current_cycles.clear()
        for cycle in cycles:
            with cycle.lock:
                cycle.cancelled = True

    def _watch_wait_time(self, cycle: _Cycle) -> None:
        """Turn a completed BAD result bit ON when the device wait time ends.

        The deadline is measured from the ready edge (cycle start) using the
        device wait time from the PLC (ATR/NFC/laser register).  GOOD results
        pulse immediately and end this watchdog.  A pending BAD assertion is
        cancelled if the belt moves, a new cycle for the device starts, or
        the machine is reset before the deadline.
        """
        try:
            wait_ms = int(self._wait_time_ms(cycle.device))
        except Exception as exc:
            wait_ms = WAIT_DEFAULT_MS
            self.debug_event.emit(
                "WARN",
                f"{cycle.device.upper()} wait time unavailable; using default "
                f"{WAIT_DEFAULT_MS} ms: {exc}",
            )
        if wait_ms < 0:
            wait_ms = 0
        cycle.wait_ms = wait_ms
        cycle.deadline = cycle.started + (wait_ms / 1000.0)
        cycle.wait_ready.set()

        assert_now = False
        while not self._stop_event.is_set():
            if cycle.cancelled or self._generation_changed(cycle.generation):
                return
            with cycle.lock:
                if cycle.bit_handled or (cycle.finished and cycle.good):
                    return
                now = time.monotonic()
                if now >= cycle.deadline:
                    if cycle.finished and not cycle.good and cycle.pending_bad:
                        cycle.bit_handled = True
                        assert_now = True
                    break
                remaining = cycle.deadline - now
            self._stop_event.wait(min(remaining, 0.01))

        if not assert_now or self._stop_event.is_set():
            return
        if cycle.cancelled or self._generation_changed(cycle.generation):
            return
        self._assert_bad_bit(
            cycle.device,
            cycle.card_number,
            wait_ms=cycle.wait_ms,
            cycle=cycle,
            deferred=True,
        )

    def _assert_bad_bit(
        self,
        device: str,
        card_number: int | None,
        *,
        wait_ms: int = 0,
        cycle: _Cycle | None = None,
        deferred: bool = False,
    ) -> bool:
        """Latch the device's BAD result bit ON (serialised with clears)."""
        bad_device = DEVICE_BAD[device]
        card_label = (
            f"card #{card_number}" if card_number is not None else "unnumbered card"
        )
        with self._result_lock:
            if self._stop_event.is_set():
                return False
            if cycle is not None:
                with cycle.lock:
                    cancelled = cycle.cancelled
                if cancelled or self._generation_changed(cycle.generation):
                    return False
            try:
                self._plc.write_device(bad_device, True)
            except Exception as exc:
                self.failed.emit(f"Result write failed ({device}): {exc}")
                self.debug_event.emit(
                    "ERROR",
                    f"{device.upper()} BAD result write FAILED for {card_label}: {exc}",
                )
                return False
            self._bad_latches.add(device)
        if deferred:
            self.debug_event.emit(
                "INFO",
                f"{device.upper()} BAD result bit ON at wait time end "
                f"({wait_ms} ms) for {card_label}.",
            )
        return True

    def _set_result(
        self,
        device: str,
        card_number: int | None,
        good: bool,
        chip_no: str = "",
        *,
        detail: str = "",
        cycle: _Cycle | None = None,
    ) -> None:
        """Set the good or bad result bit.

        A GOOD result bit is pulsed ON for ~100 ms then OFF immediately.  A
        BAD result bit is latched ON when the device wait time ends (measured
        from the ready edge) and stays ON until the belt moves
        (``_on_belt_stepped`` clears it) or the PLC itself turns it OFF.  Good
        and bad are never ON at the same time.  The result is recorded against
        *card_number* for traceability, together with the chip number read for
        that card (if any).
        """
        good_device = DEVICE_GOOD[device]
        bad_device = DEVICE_BAD[device]
        started = 0.0
        if card_number is not None:
            with self._flight_lock:
                started = self._flight_started.get((device, card_number), 0.0)
        card_label = f"card #{card_number}" if card_number is not None else "unnumbered card"
        scheduled_bad = False
        try:
            if good:
                if cycle is not None:
                    with cycle.lock:
                        cycle.finished = True
                        cycle.good = True
                        cycle.pending_bad = False
                try:
                    with self._result_lock:
                        # Keep good/bad mutually exclusive: a new GOOD result
                        # clears an older latched BAD bit for this device.
                        if device in self._bad_latches:
                            self._plc.write_device(bad_device, False)
                            self._bad_latches.discard(device)
                        self._plc.write_device(good_device, True)
                        time.sleep(RESULT_PULSE_S)
                        self._plc.write_device(good_device, False)
                except Exception as exc:
                    self.failed.emit(f"Result write failed ({device}): {exc}")
                    self.debug_event.emit(
                        "ERROR",
                        f"{device.upper()} result write FAILED for {card_label}: {exc}",
                    )
                    return
            elif cycle is None:
                # Direct call (no device cycle): latch BAD immediately.
                self._assert_bad_bit(device, card_number)
            else:
                immediate = False
                with cycle.lock:
                    cycle.finished = True
                    cycle.good = False
                    if cycle.bit_handled:
                        immediate = False
                    elif (
                        cycle.wait_ready.is_set()
                        and time.monotonic() >= cycle.deadline
                    ):
                        cycle.bit_handled = True
                        immediate = True
                    else:
                        cycle.pending_bad = True
                        scheduled_bad = True
                if immediate:
                    self._assert_bad_bit(
                        device,
                        card_number,
                        wait_ms=cycle.wait_ms,
                        cycle=cycle,
                    )
            # Record result for traceability (skip when no card at station).
            if card_number is not None:
                self._card_trace.record_result(device, card_number, good)
            elapsed_ms = int((time.monotonic() - started) * 1000) if started else 0
            outcome = "GOOD" if good else "BAD"
            parts = [f"{device.upper()} cycle {outcome} for {card_label} at {self._station_for(device)}"]
            if elapsed_ms:
                parts.append(f"{elapsed_ms} ms")
            if detail:
                parts.append(detail)
            if not good:
                if scheduled_bad:
                    parts.append("marked for rejection; BAD bit at wait time end")
                else:
                    parts.append("marked for rejection")
            self.debug_event.emit("OK" if good else "WARN", " · ".join(parts))
            self.cycle_done.emit(device, good)
            if card_number is not None:
                self.card_traced.emit(device, card_number, good, chip_no)
        finally:
            if card_number is not None:
                with self._flight_lock:
                    self._in_flight.discard((device, card_number))
                    self._flight_started.pop((device, card_number), None)

    def _on_belt_stepped(self, steps: int, snapshot: str = "") -> None:
        """Clear latched BAD result bits when the belt moves.

        Runs on the GUI thread (the traceability signal source), so the PLC
        writes are handed to a short-lived worker thread and never block the
        UI.  Any BAD result still waiting for its wait-time deadline is
        cancelled first.  If the PLC already turned a BAD bit OFF itself,
        writing OFF is harmless; the latch is simply released.
        """
        self._cancel_pending_results()
        threading.Thread(
            target=self._clear_latched_bad_bits,
            args=(int(steps),),
            daemon=True,
        ).start()

    def _clear_latched_bad_bits(self, steps: int) -> None:
        """Write OFF every currently latched BAD result bit (worker thread)."""
        with self._result_lock:
            devices = sorted(self._bad_latches)
            if not devices:
                return
            cleared: list[str] = []
            for device in devices:
                try:
                    self._plc.write_device(DEVICE_BAD[device], False)
                except Exception as exc:
                    self.failed.emit(f"Bad-result clear failed ({device}): {exc}")
                    self.debug_event.emit(
                        "ERROR",
                        f"{device.upper()} BAD result clear FAILED after belt move: {exc}",
                    )
                    continue
                self._bad_latches.discard(device)
                cleared.append(device.upper())
        if cleared:
            self.debug_event.emit(
                "INFO",
                f"Cleared latched BAD result ({', '.join(cleared)}) after belt move "
                f"({steps:+d} station step(s)).",
            )

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_machine_state(self, state: str) -> None:
        """Start a fresh production run only on IDLE / READY.

        PAUSED keeps the edge memory and the per-card guards: a ready bit
        that is still ON when the machine resumes must not look like a new
        card (that would run the laser or ATR twice on the same card).
        """
        previous = self._last_machine_state
        self._last_machine_state = state
        if state == MACHINE_RUNNING:
            active = "+".join(active_device_names(self._state.mode)) or "NONE (transport only)"
            if previous == MACHINE_PAUSED:
                self.debug_event.emit(
                    "STATE",
                    f"Production engine RESUMED (mode={self._state.mode}, active={active}) — "
                    "ready-edge memory and in-flight guards preserved.",
                )
            else:
                self.debug_event.emit(
                    "STATE",
                    f"Production engine ARMED for RUNNING (mode={self._state.mode}, active={active}).",
                )
        elif state == MACHINE_PAUSED:
            self.debug_event.emit(
                "STATE",
                "Production engine PAUSED — ready-edge memory and in-flight guards preserved.",
            )
        elif state in (MACHINE_IDLE, MACHINE_READY):
            self._card_trace.clear_processed()
            self._last_ready = {"atr": False, "nfc": False, "laser": False}
            self._cancel_pending_results()
            with self._flight_lock:
                self._in_flight.clear()
                self._flight_started.clear()
            self.debug_event.emit(
                "STATE",
                f"Production engine reset on {state} — ready-edge memory and in-flight guards cleared.",
            )

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        connected = status == STATUS_CONNECTED
        was_connected = self._plc_was_connected
        self._plc_was_connected = connected
        if not connected:
            # Reset edge tracking on disconnect so we re-fire on reconnect.
            self._last_ready = {"atr": False, "nfc": False, "laser": False}
            self._cancel_pending_results()
            if was_connected:
                self.debug_event.emit(
                    "WARN",
                    "PLC disconnected — production ready-edge memory reset; polling paused.",
                )
