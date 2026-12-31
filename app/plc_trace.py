"""Card traceability on the transport belt.

Card numbers are injected cleanly at the DOUBLE CARD station (position
02) whenever that station reports a GOOD card: bit ``R1001`` (station 02
good bit) ON.  A card that is not good at DOUBLE CARD does not enter the
process numbering sequence.  Numbers start from the configured first card
number and increase by one for every good card reaching DOUBLE CARD.
Loading a data file resets the sequence to card #1, while a manual
"LAST CARD COMPLETED" of N makes the next processed card #(N + 1).

Numbers shift forward one station at a time on every belt step (80 mm per
step, accumulated from DM10.DF double float).  Rejection routing is
managed by the PLC, so the CPS only maintains the sequential card numbers
on the main belt stations 02-10.  When a card leaves station 10 it is
reported as completed and its results remain queryable for output files.

PLC devices used:
* ``R1001`` — DOUBLE CARD (station 02) good bit (inject number when ON)
* ``DM10.DF`` — belt position (64-bit double float, 80 mm per step)

GLOBAL RULES
------------
- For modes other than TRANSPORT ONLY MODE: run only the subsystem(s)
  applicable to the active operating mode.
- Poll readiness bits every 5 ms while the machine is in RUNNING state.
- Result bits are mutually exclusive: on completion, set either *_good or
  *_bad (never both). On failure, set *_bad only.
- Card numbering is independent of the production mode and runs in every
  mode while the PLC is connected.

STATION MAP
-----------
Position 01  INFEEDER        (card enters here)
Position 02  DOUBLE CARD
Position 03  COLOR SENSE
Position 04  ATR
Position 05  FLIPPER
Position 06  BUFFER
Position 07  NFC
Position 08  LASER
Position 09  BUFFER
Position 10  OUTFEEDER        (cards leave here; PLC handles rejection)

Stations 11-12 are the PLC-managed rejection buffers and are not numbered
by the CPS.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .state import AppState

#: Station 02 (DOUBLE CARD) good bit: a card is injected into the
#: numbering sequence when this station reports GOOD (R1000 + (2 - 1)).
DOUBLE_CARD_GOOD_DEVICE = "R1001"
#: Belt position device (64-bit double float, DM10-DM13, low word first).
BELT_POSITION_DEVICE = "DM10.DF"

#: Poll interval for traceability (milliseconds).
POLL_INTERVAL_MS = 5

#: Belt step size in millimetres — one step moves cards one station.
STATION_STEP_MM = 80.0

#: Main belt station positions tracked with card numbers (1..10).
#: Positions 11-12 (rejection buffers) are managed by the PLC.
STATION_POSITION_COUNT = 10

#: Station positions where cards are numbered / devices process cards.
STATION_DOUBLE_CARD = 2  # DOUBLE CARD — good card injects next number
STATION_ATR = 4      # CONTACT READER / ATR
STATION_NFC = 7      # NFC READER
STATION_LASER = 8    # LASER CONTROLLER


class CardTraceability(QObject):
    """Tracks card numbers on the transport belt.

    Card numbers are injected at DOUBLE CARD (position 02) when it
    reports GOOD, then shift forward one station at a time on every belt
    step.  PLC rejection routing is left to the PLC; the CPS tracks the
    sequential numbers on stations 02..10.

    All public methods and the internal poll callback are protected by a
    lock so that worker threads (production engine) and the GUI thread
    (poll callback) never read/write the dictionaries at the same time.
    """

    card_entered = pyqtSignal(int)            # card number injected at DOUBLE CARD
    card_shifted = pyqtSignal(int, int)       # new_position, card_number
    belt_stepped = pyqtSignal(int, str)       # signed steps, station snapshot text
    card_result = pyqtSignal(str, int, bool)  # device, card_number, good/bad
    card_completed = pyqtSignal(int, bool)    # card_number, good/bad at station 10
    last_card_at_feeder = pyqtSignal(int)     # last card number injected (auto-empty)
    positions_changed = pyqtSignal()          # any station number changed
    failed = pyqtSignal(str)                  # human-readable error message

    _poll_done = pyqtSignal(object)  # (position_df: float, double_good: bool) | error text

    def __init__(
        self,
        plc: PlcController,
        state: AppState | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._state = state
        self._poll_busy = False
        # Lock protects all mutable state below.
        self._lock = threading.Lock()
        #: position (1-based station) -> card number
        self._card_numbers: dict[int, int] = {}
        #: last assigned card number; the next card becomes this + 1
        self._next_card_number = 0
        self._card_sequence: list[int] | None = None
        #: total number of cards in the loaded data file (0 = unknown)
        self._total_cards = 0
        #: belt position reference at the last complete 80 mm step
        self._last_position_df: float | None = None
        #: (device, card_number) pairs already recorded
        self._processed: set[tuple[str, int]] = set()
        #: (device, card_number) -> good/bad result
        self._results: dict[tuple[str, int], bool] = {}

        self._poll_done.connect(self._on_poll_done)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop polling (window closing)."""
        self._timer.stop()

    # ── Query (thread-safe) ─────────────────────────────────────────────
    def card_number_at(self, position: int) -> int | None:
        """Return the card number at *position* (1-based station), or
        ``None`` if no card is at that station."""
        with self._lock:
            return self._card_numbers.get(position)

    def position_of(self, card_number: int) -> int | None:
        """Return the belt station position of *card_number*, or ``None``."""
        with self._lock:
            for pos, num in self._card_numbers.items():
                if num == card_number:
                    return pos
        return None

    def station_snapshot(self) -> str:
        """Human-readable belt occupancy, e.g. ``st02=#3, st04=#1`` or ``empty``."""
        with self._lock:
            items = sorted(self._card_numbers.items())
        if not items:
            return "empty"
        return ", ".join(f"st{pos:02d}=#{num}" for pos, num in items)

    def result_for(self, device: str, card_number: int) -> bool | None:
        """Return the last good/bad result for *device* on *card_number*."""
        with self._lock:
            return self._results.get((device, card_number))

    def all_results(self) -> dict[tuple[str, int], bool]:
        """Return a copy of all recorded (device, card_number) -> good/bad."""
        with self._lock:
            return dict(self._results)

    def clear_results(self) -> None:
        """Clear all recorded results (e.g. at start of a new job)."""
        with self._lock:
            self._results.clear()
            self._processed.clear()

    def set_starting_card_number(self, number: int) -> None:
        """Set the next card number to be assigned at the feeder.

        The next card that enters the feeder becomes card number
        ``number`` (normally 1, or last-completed + 1).
        """
        with self._lock:
            self._next_card_number = max(0, int(number) - 1)

    def set_card_sequence(self, serials: list[int] | None) -> None:
        """Set explicit card serial numbers for each 1-based feeder position."""
        with self._lock:
            self._card_sequence = list(serials) if serials is not None else None

    def reset_tracking(self, starting_number: int = 1) -> None:
        """Start a fresh numbering sequence at *starting_number*.

        Clears the tracked belt positions and re-arms feeder edge
        detection so the next card entering the feeder is numbered
        *starting_number*.  Used when a data file is loaded (starting at
        #1) and when the operator manually sets LAST CARD COMPLETED
        (starting at N + 1).
        """
        with self._lock:
            self._next_card_number = max(0, int(starting_number) - 1)
            self._card_numbers.clear()
            self._processed.clear()
            # Numbers are reused by the new sequence: results recorded for the
            # previous sequence must not be attached to the new cards.
            self._results.clear()
        self.positions_changed.emit()

    def set_total_cards(self, count: int) -> None:
        """Set the total number of cards in the loaded data file.

        Used to detect when the last card reaches the feeder so the
        EMPTY (R415) bit can be triggered automatically.
        """
        with self._lock:
            self._total_cards = max(0, int(count))

    def current_card_number(self) -> int:
        """Return the last assigned card number."""
        with self._lock:
            return self._next_card_number

    def active_card_count(self) -> int:
        """Return how many cards are currently on the belt (positions 1-10)."""
        with self._lock:
            return len(self._card_numbers)

    # ── Polling (every 5 ms while PLC connected, in any machine mode) ─────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        self._poll_busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            position = self._plc.read_device(BELT_POSITION_DEVICE)
            double_good = self._plc.read_device(DOUBLE_CARD_GOOD_DEVICE)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit((float(position), bool(double_good)))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            self.failed.emit(f"Traceability poll failed: {payload}")
            return
        position_df, double_good = payload

        # 1) Process belt movement FIRST so existing cards shift forward
        #    before the card at DOUBLE CARD is injected at position 02.
        shifted = False
        if self._last_position_df is None:
            self._last_position_df = position_df
        else:
            delta = position_df - self._last_position_df
            if abs(delta) >= STATION_STEP_MM * (STATION_POSITION_COUNT + 1):
                # A jump larger than the whole belt is a counter reset or a
                # bad read, not movement.  Re-base without shifting, so cards
                # keep their stations instead of all leaving the belt.
                self._last_position_df = position_df
                self.failed.emit(
                    f"Belt position jumped {delta:+.0f} mm in one poll; card "
                    "numbers were not shifted (check the belt position register)."
                )
                return
            if delta >= STATION_STEP_MM:
                steps = int(delta // STATION_STEP_MM)
                self._last_position_df += steps * STATION_STEP_MM
                self._shift_cards_forward(steps)
                shifted = True
            elif delta <= -STATION_STEP_MM:
                steps = int((-delta) // STATION_STEP_MM)
                self._last_position_df -= steps * STATION_STEP_MM
                self._shift_cards_backward(steps)
                shifted = True

        # 2) Inject a number at DOUBLE CARD only when that station's good
        #    bit is ON for the card currently sitting there.  On a shift
        #    poll the PLC has not necessarily updated the bit for the new
        #    card yet, so wait for the next poll.
        if not shifted:
            self._process_double_card(double_good)

    # ── Card lifecycle (all called from GUI thread via _on_poll_done) ─────
    def _process_double_card(self, double_good: bool) -> None:
        """Inject the next card number at DOUBLE CARD (position 02).

        Only a GOOD card at DOUBLE CARD (``R1001`` ON) enters the process
        numbering sequence.  A card that is not good at DOUBLE CARD is
        left unnumbered / clean so it does not disturb the process numbers.
        """
        if not double_good:
            return
        entered: int | None = None
        with self._lock:
            if self._card_numbers.get(STATION_DOUBLE_CARD) is not None:
                return
            self._next_card_number += 1
            idx = self._next_card_number - 1
            if self._card_sequence is not None and 0 <= idx < len(self._card_sequence):
                entered = self._card_sequence[idx]
            else:
                entered = self._next_card_number
            self._card_numbers[STATION_DOUBLE_CARD] = entered
            total = self._total_cards
        self.card_entered.emit(entered)
        self.positions_changed.emit()
        # Last card injected -> auto-empty the machine (R415 ON).
        if total > 0 and entered == total:
            self.last_card_at_feeder.emit(entered)

    def _shift_cards_forward(self, steps: int) -> None:
        """Shift all card numbers forward one station at a time."""
        count = max(0, int(steps))
        for _ in range(count):
            self._shift_one_forward()
        if count:
            self.belt_stepped.emit(count, self.station_snapshot())

    def _shift_one_forward(self) -> None:
        """Shift every card forward by exactly one station."""
        moved: list[tuple[int, int]] = []
        leaving: int | None = None
        leaving_good = True
        with self._lock:
            # Card at the outfeeder (station 10) leaves the main belt.
            leaving = self._card_numbers.pop(STATION_POSITION_COUNT, None)
            new_numbers: dict[int, int] = {}
            # Move 9 -> 10, 8 -> 9, ... 1 -> 2 without collisions.
            for pos in range(STATION_POSITION_COUNT - 1, 0, -1):
                number = self._card_numbers.get(pos)
                if number is None:
                    continue
                new_pos = pos + 1
                new_numbers[new_pos] = number
                moved.append((new_pos, number))
            self._card_numbers = new_numbers
            if leaving is not None:
                leaving_good = self._completion_result_locked(leaving)

        for new_pos, number in sorted(moved):
            self.card_shifted.emit(new_pos, number)
        if leaving is not None:
            self.card_completed.emit(leaving, leaving_good)
        self.positions_changed.emit()

    def _completion_result_locked(self, card_number: int) -> bool:
        """Return True/False for the completed card (caller holds lock).

        Rejection routing is handled by the PLC; this result is only for
        the CPS trace/log display.  No recorded result counts as good.
        """
        result = self._results.get(("laser", card_number))
        if result is None:
            for dev in ("atr", "nfc", "laser"):
                result = self._results.get((dev, card_number))
                if result is not None:
                    break
        return True if result is None else bool(result)

    def _shift_cards_backward(self, steps: int) -> None:
        """Shift all card numbers backward one station at a time."""
        count = max(0, int(steps))
        for _ in range(count):
            self._shift_one_backward()
        if count:
            self.belt_stepped.emit(-count, self.station_snapshot())

    def _shift_one_backward(self) -> None:
        """Shift every card backward by exactly one station."""
        moved: list[tuple[int, int]] = []
        with self._lock:
            new_numbers: dict[int, int] = {}
            for pos in range(2, STATION_POSITION_COUNT + 1):
                number = self._card_numbers.get(pos)
                if number is None:
                    continue
                new_pos = pos - 1
                new_numbers[new_pos] = number
                moved.append((new_pos, number))
            # A card moved before station 1 drops off the feeder sensor.
            self._card_numbers = new_numbers
        for new_pos, number in sorted(moved):
            self.card_shifted.emit(new_pos, number)
        self.positions_changed.emit()

    def _device_position(self, device: str) -> int:
        """Return the belt station position for *device*."""
        return {
            "atr": STATION_ATR,
            "nfc": STATION_NFC,
            "laser": STATION_LASER,
        }[device]

    def record_result(self, device: str, card_number: int, good: bool) -> None:
        """Record a good/bad result for *device* on *card_number*.

        Each (device, card_number) pair is recorded only once; subsequent
        results for the same pair are ignored so a card does not get
        overwritten while it dwells at a station.
        """
        key = (device, card_number)
        with self._lock:
            if key in self._processed:
                return
            self._processed.add(key)
            self._results[key] = good
        self.card_result.emit(device, card_number, good)

    def clear_processed(self, device: str | None = None) -> None:
        """Clear the processed set so cards can be re-evaluated.

        Call this when a new job starts or when the machine leaves RUNNING
        and you want fresh result tracking.
        """
        with self._lock:
            if device is None:
                self._processed.clear()
            else:
                self._processed = {
                    k for k in self._processed if k[0] != device
                }

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            with self._lock:
                self._last_position_df = None
                # Belt positions are unknown after a disconnect, so clear
                # them.  The card number counter is KEPT so that when the
                # PLC reconnects the job continues from where it left off
                # (the operator can still force-reset it if needed).
                self._card_numbers.clear()
                self._processed.clear()
            self.positions_changed.emit()
