"""Card traceability on the transport belt.

Card numbers enter at the feeder (1, 2, 3 ...) and shift forward one
station on every belt step.  Each card number travels through all stations
and is never rejected -- only its good/bad result bit per device is set.

PLC devices used:

* ``FEEDER_CARD_PRESENT`` (R30000 / IN1): rising edge = a new card arrives
  at the feeder.  The software assigns the next card number to position 1.
* ``CARD_COUNTER`` (DM40.U): running card-number counter.
* ``CARD_NUMBER_POSITION_BASE`` (DM41.U ...): card number at each station
  position (position 1 = DM41, position 2 = DM42, ...).  Written to the PLC
  so the PLC program can also read the card number at each station.
* ``BELT_POSITION_DEVICE`` (DM10.L): actual transport position.  Any change
  is treated as a belt step; all card numbers shift forward one station.

GLOBAL RULES
------------
- Card numbers are never rejected or skipped.  Every card that enters at the
  feeder gets a number and travels through every station.
- Good/bad bits are set per (device, card_number).  A card can be GOOD at
  ATR and BAD at Laser, for example.
- In two-device modes (CONTACT + LASER, NFC + LASER) the same card number
  is seen by both devices at their respective stations.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController
from .state import MACHINE_RUNNING, AppState

#: Feeder card-present sensor bit (rising edge = new card at feeder).
FEEDER_CARD_PRESENT = "R30000"
#: Card counter device (unsigned integer).
CARD_COUNTER = "DM40.U"
#: First card-number position device; position N is at DM(40 + N).U.
CARD_NUMBER_POSITION_BASE = 41
#: Belt position device (double, DM10-DM13).
BELT_POSITION_DEVICE = "DM10.L"

#: Poll interval for traceability (milliseconds).
POLL_INTERVAL_MS = 5

#: Number of station positions tracked (infeeder 01 through outfeeder 10).
STATION_POSITION_COUNT = 10

#: Station positions where devices process cards.
STATION_ATR = 4      # CONTACT READER / ATR
STATION_NFC = 7      # NFC READER
STATION_LASER = 8    # LASER CONTROLLER


class CardTraceability(QObject):
    """Tracks card numbers on the transport belt and records per-device
    good/bad results for each card number."""

    card_entered = pyqtSignal(int)       # card number entered at feeder
    card_shifted = pyqtSignal(int, int)  # new_position, card_number
    card_result = pyqtSignal(str, int, bool)  # device, card_number, good/bad
    failed = pyqtSignal(str)             # human-readable error message

    _poll_done = pyqtSignal(object)  # (position: float, feeder_present: bool) | error text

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
        self._last_position: float | None = None
        self._last_feeder_present = False
        #: position (1-based) -> card number
        self._card_numbers: dict[int, int] = {}
        #: running card number; increments on every new card at feeder
        self._next_card_number = 0
        #: (device, card_number) -> good/bad; processed pairs are skipped
        self._results: dict[tuple[str, int], bool] = {}
        self._processed: set[tuple[str, int]] = set()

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
        """Return the card number at *position* (1-based), or ``None``."""
        return self._card_numbers.get(position)

    def position_of(self, card_number: int) -> int | None:
        """Return the belt position of *card_number*, or ``None``."""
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
        position, feeder_present = payload

        # Belt step detected (position changed) -> shift all card numbers.
        if self._last_position is not None and position != self._last_position:
            self._shift_cards()
        self._last_position = position

        # Feeder card present rising edge -> new card number at position 1.
        if feeder_present and not self._last_feeder_present:
            self._enter_new_card()
        self._last_feeder_present = feeder_present

    # ── Card lifecycle ───────────────────────────────────────────────────
    def _enter_new_card(self) -> None:
        """A new card arrives at the feeder (position 1)."""
        self._next_card_number += 1
        number = self._next_card_number
        self._card_numbers[1] = number
        self._write_card_number(1, number)
        self.card_entered.emit(number)

    def _shift_cards(self) -> None:
        """Shift all card numbers forward one station on a belt step.

        Cards at position 10 fall off (outfeeder).  Cards at positions
        1-9 move forward one station.
        """
        # Card at outfeeder position 10 leaves the belt.
        if 10 in self._card_numbers:
            del self._card_numbers[10]
        # Shift positions 9 -> 10, 8 -> 9, ..., 1 -> 2.
        for pos in range(9, 0, -1):
            if pos in self._card_numbers:
                number = self._card_numbers.pop(pos)
                self._card_numbers[pos + 1] = number
                self._write_card_number(pos + 1, number)
                self.card_shifted.emit(pos + 1, number)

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

    # ── PLC writes ───────────────────────────────────────────────────────
    def _write_card_number(self, position: int, number: int) -> None:
        """Write *number* to the PLC DM register for *position*."""
        device = f"DM{CARD_NUMBER_POSITION_BASE + position - 1}.U"
        try:
            self._plc.write_device(device, number)
        except Exception as exc:
            self.failed.emit(
                f"Card number write failed (position {position}): {exc}"
            )

    # ── Machine state / PLC status ───────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._last_position = None
            self._last_feeder_present = False
            self._card_numbers.clear()
            self._next_card_number = 0
            self._processed.clear()
