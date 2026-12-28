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

#: Number of station positions tracked (infeeder 01 through outfeeder 10).
STATION_POSITION_COUNT = 10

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

    Provides :meth:`card_number_at` so the production engine can look up
    which card number is at each device's station when that device
    becomes ready.
    """

    card_entered = pyqtSignal(int)       # card number entered at feeder
    card_shifted = pyqtSignal(int, int)  # new_position, card_number
    card_result = pyqtSignal(str, int, bool)  # device, card_number, good/bad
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
        #: position (1-based station) -> card number
        self._card_numbers: dict[int, int] = {}
        #: running card number; increments on every new card at feeder
        self._next_card_number = 0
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

    # ── Query ────────────────────────────────────────────────────────────
    def card_number_at(self, position: int) -> int | None:
        """Return the card number at *position* (1-based station), or
        ``None`` if no card is at that station."""
        return self._card_numbers.get(position)

    def position_of(self, card_number: int) -> int | None:
        """Return the belt station position of *card_number*, or
        ``None`` if the card is not on the belt."""
        for pos, num in self._card_numbers.items():
            if num == card_number:
                return pos
        return None

    def result_for(self, device: str, card_number: int) -> bool | None:
        """Return the last good/bad result for *device* on *card_number*."""
        return self._results.get((device, card_number))

    def all_results(self) -> dict[tuple[str, int], bool]:
        """Return a copy of all recorded (device, card_number) -> good/bad."""
        return dict(self._results)

    def clear_results(self) -> None:
        """Clear all recorded results (e.g. at start of a new job)."""
        self._results.clear()
        self._processed.clear()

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

    # ── Card lifecycle ───────────────────────────────────────────────────
    def _enter_new_card(self) -> None:
        """A new card arrives at the feeder (position 1)."""
        self._next_card_number += 1
        number = self._next_card_number
        self._card_numbers[1] = number
        self.card_entered.emit(number)

    def _shift_cards_forward(self, steps: int) -> None:
        """Shift all card numbers forward *steps* stations on belt advance.

        Cards at or past position 10 fall off (outfeeder).  Cards at
        positions 1-(10-steps) move forward *steps* stations.
        """
        # Cards at positions >= 10 fall off the outfeeder.
        for pos in list(self._card_numbers.keys()):
            if pos >= STATION_POSITION_COUNT:
                del self._card_numbers[pos]

        # Shift remaining cards forward.
        new_numbers: dict[int, int] = {}
        for pos in sorted(self._card_numbers.keys()):
            new_pos = pos + steps
            if new_pos < STATION_POSITION_COUNT:
                new_numbers[new_pos] = self._card_numbers[pos]
                self.card_shifted.emit(new_pos, self._card_numbers[pos])
            # Cards that would land at or past position 10 fall off.
        self._card_numbers = new_numbers

    def _shift_cards_backward(self, steps: int) -> None:
        """Shift all card numbers backward *steps* stations (belt reversed)."""
        new_numbers: dict[int, int] = {}
        for pos in sorted(self._card_numbers.keys()):
            new_pos = pos - steps
            if new_pos >= 1:
                new_numbers[new_pos] = self._card_numbers[pos]
                self.card_shifted.emit(new_pos, self._card_numbers[pos])
            # Cards shifted before position 1 fall off the infeeder.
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
        if device is None:
            self._processed.clear()
        else:
            self._processed = {
                k for k in self._processed if k[0] != device
            }

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._last_position_df = None
            self._last_feeder_present = False
            self._card_numbers.clear()
            self._next_card_number = 0
            self._processed.clear()
