"""Card traceability on the transport belt.

Card numbers enter at the feeder (R1000 rising edge = new card at
INFEEDER) as 1, 2, 3 … and shift forward one station on every belt step
(80 mm per step, read from DM10.DF double float).  Card numbers are
never rejected or skipped — every card keeps its number through all
stations.  Only each device's good/bad result bit is set per card
number, so a card can be GOOD at ATR and BAD at Laser.

PLC devices used:
* ``R1000`` — feeder card-present sensor (rising edge = new card)
* ``DM10.DF`` — belt position (64-bit double float, 80 mm per step)

GLOBAL RULES
------------
- For modes other than TRANSPORT ONLY MODE: run only the subsystem(s)
  applicable to the active operating mode.
- Poll readiness bits every 5 ms while the machine is in RUNNING state.
- Result bits are mutually exclusive: on completion, set either *_good or
  *_bad (never both). On failure, set *_bad only.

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
Position 10  OUTFEEDER        (good cards leave here)
Position 11  REJECTION BUFFER  (bad cards are shifted here)

A card is never "rejected" in the sense of losing its number.  If a card
is BAD at station 10 it is shifted to position 11 (rejection).  If it
is GOOD at station 10 it disappears (completed successfully).
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .state import MACHINE_RUNNING, AppState

#: Feeder card-present sensor bit (rising edge = new card at feeder).
FEEDER_CARD_PRESENT = "R1000"
#: Belt position device (64-bit double float, DM10-DM13, low word first).
BELT_POSITION_DEVICE = "DM10.DF"

#: Poll interval for traceability (milliseconds).
POLL_INTERVAL_MS = 5

#: Belt step size in millimetres — one step moves cards one station.
STATION_STEP_MM = 80.0

#: Number of station positions tracked on the main belt (1..10).
STATION_POSITION_COUNT = 10
#: Rejection position (cards shifted here when BAD at station 10).
REJECTION_POSITION = 11

#: Station positions where devices process cards.
STATION_ATR = 4      # CONTACT READER / ATR
STATION_NFC = 7      # NFC READER
STATION_LASER = 8    # LASER CONTROLLER


class CardTraceability(QObject):
    """Tracks card numbers on the transport belt.

    Card numbers enter at the feeder (1, 2, 3 …) and shift forward one
    station on every belt step.  Each card number travels through all
    stations and is never rejected — only its per-device good/bad result
    bit is set.

    All public methods and the internal poll callback are protected by a
    lock so that worker threads (production engine) and the GUI thread
    (poll callback) never read/write the dictionaries at the same time.
    """

    card_entered = pyqtSignal(int)       # card number entered at feeder
    card_shifted = pyqtSignal(int, int)  # new_position, card_number
    card_result = pyqtSignal(str, int, bool)  # device, card_number, good/bad
    card_completed = pyqtSignal(int, bool)    # card_number, good/bad at station 10
    last_card_at_feeder = pyqtSignal(int)   # card number reached feeder (last card auto-empty)
    failed = pyqtSignal(str)             # human-readable error message

    _poll_done = pyqtSignal(object)  # (position_df: float, feeder: bool) | error text

    def __init__(
        self,
        plc: PlcController,
        state: AppState,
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
        #: running card number; increments on every new card at feeder
        self._next_card_number = 0
        #: total number of cards in the loaded data file (0 = unknown)
        self._total_cards = 0
        #: last belt position read from DM10.DF (for step detection)
        self._last_position_df: float | None = None
        #: last feeder sensor state (rising-edge detection)
        self._last_feeder_present = False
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

        Used when a data file is loaded: the first physical card that
        enters the feeder becomes card number ``number`` (normally 1).
        The counter is set to ``number - 1`` so the first increment in
        ``_enter_new_card`` yields ``number``.
        """
        with self._lock:
            self._next_card_number = int(number) - 1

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
        """Return how many cards are currently on the belt (positions 1-11)."""
        with self._lock:
            return len(self._card_numbers)

    # ── Polling (every 5 ms while RUNNING) ───────────────────────────────
    def _poll(self) -> None:
        if self._poll_busy or self._plc.status != STATUS_CONNECTED:
            return
        if self._state.machine_state != MACHINE_RUNNING:
            return
        self._poll_busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            position = self._plc.read_device(BELT_POSITION_DEVICE)
            feeder = self._plc.read_device(FEEDER_CARD_PRESENT)
        except Exception as exc:
            self._poll_done.emit(str(exc))
            return
        self._poll_done.emit((float(position), bool(feeder)))

    def _on_poll_done(self, payload: object) -> None:
        self._poll_busy = False
        if isinstance(payload, str):
            self.failed.emit(f"Traceability poll failed: {payload}")
            return
        position_df, feeder_present = payload

        # Feeder card present rising edge -> new card at position 1.
        if feeder_present and not self._last_feeder_present:
            self._enter_new_card()
        self._last_feeder_present = feeder_present

        # Belt step detected via DM10.DF position change (80 mm per step).
        if self._last_position_df is not None:
            delta = position_df - self._last_position_df
            if abs(delta) >= STATION_STEP_MM:
                steps = int(round(delta / STATION_STEP_MM))
                if steps > 0:
                    self._shift_cards_forward(steps)
                elif steps < 0:
                    self._shift_cards_backward(-steps)
        self._last_position_df = position_df

    # ── Card lifecycle (all called from GUI thread via _on_poll_done) ─────
    def _enter_new_card(self) -> None:
        """A new card arrives at the feeder (position 1)."""
        with self._lock:
            self._next_card_number += 1
            number = self._next_card_number
            self._card_numbers[1] = number
            total = self._total_cards
        self.card_entered.emit(number)
        # Last card reached the feeder -> auto-empty the machine (R415 ON)
        # so the feeder is freed for the next batch to load again.
        if total > 0 and number == total:
            self.last_card_at_feeder.emit(number)

    def _shift_cards_forward(self, steps: int) -> None:
        """Shift all card numbers forward *steps* stations on belt advance.

        Cards at position 10 (OUTFEEDER):
          * GOOD  -> card disappears (completed successfully)
          * BAD   -> card shifts to position 11 (REJECTION BUFFER)

        Cards at positions 1-9 move forward *steps* stations.
        Cards that would land at or past position 10 are evaluated:
          * below 10 -> moved forward normally
          * exactly 10 -> evaluated for good/bad completion
        """
        with self._lock:
            # First pass: handle cards at position 10 (outfeeder).
            card_at_10 = self._card_numbers.pop(10, None)
            if card_at_10 is not None:
                # Read results without deleting them so they remain
                # queryable after the card completes (output file generation).
                result = self._results.get(
                    ("laser", card_at_10), None
                )  # laser is the last device at station 08
                # If no laser result yet, check any device result for this card.
                if result is None:
                    for dev in ("atr", "nfc", "laser"):
                        r = self._results.get((dev, card_at_10), None)
                        if r is not None:
                            result = r
                            break
                # GOOD -> card disappears (completed). BAD -> rejection (pos 11).
                # No result yet -> treat as GOOD (disappear); laser should have
                # processed the card before it reaches the outfeeder.
                if result is None or result is True:
                    self.card_completed.emit(card_at_10, True)
                else:
                    # BAD -> shift to rejection position 11.
                    self._card_numbers[REJECTION_POSITION] = card_at_10
                    self.card_completed.emit(card_at_10, False)

            # Second pass: shift remaining cards forward.
            new_numbers: dict[int, int] = {}
            for pos in sorted(self._card_numbers.keys()):
                # Rejected cards stay at the rejection position.
                if pos == REJECTION_POSITION:
                    new_numbers[pos] = self._card_numbers[pos]
                    continue
                new_pos = pos + steps
                if new_pos < STATION_POSITION_COUNT:
                    new_numbers[new_pos] = self._card_numbers[pos]
                    self.card_shifted.emit(new_pos, self._card_numbers[pos])
                # Cards at position 9 stepping to 10 stay at 10 for next poll;
                # they will be evaluated on the next belt step.
                elif new_pos == STATION_POSITION_COUNT:
                    new_numbers[new_pos] = self._card_numbers[pos]
                    self.card_shifted.emit(new_pos, self._card_numbers[pos])
                # Cards that would land past position 10 are held at 10.
                else:
                    new_numbers[STATION_POSITION_COUNT] = self._card_numbers[pos]
                    self.card_shifted.emit(STATION_POSITION_COUNT, self._card_numbers[pos])
            self._card_numbers = new_numbers

    def _shift_cards_backward(self, steps: int) -> None:
        """Shift all card numbers backward *steps* stations (belt reversed)."""
        with self._lock:
            new_numbers: dict[int, int] = {}
            for pos in sorted(self._card_numbers.keys()):
                new_pos = pos - steps
                if new_pos >= 1:
                    new_numbers[new_pos] = self._card_numbers[pos]
                    self.card_shifted.emit(new_pos, self._card_numbers[pos])
            self._card_numbers = new_numbers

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
                self._last_feeder_present = False
                # Belt positions are unknown after a disconnect, so clear
                # them.  The card number counter is KEPT so that when the
                # PLC reconnects the job continues from where it left off
                # (the operator can still force-reset it if needed).
                self._card_numbers.clear()
                self._processed.clear()
