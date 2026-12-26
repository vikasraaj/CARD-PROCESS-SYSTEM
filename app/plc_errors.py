"""Poll the PLC error bits (R2000-R2015, R2100-R2115) every 20 ms.

The 32 error bits live in two contiguous banks, read with one request
per bank on a worker thread (the GUI thread is never blocked).  Only
rising edges are reported: a bit that stays ON is reported once, when
it clears it is reported cleared, and if it comes back it is reported
again.  Bits already ON at the first successful read are reported once
as active errors; a disconnect or read failure resets the edge memory
without re-reporting errors that are still ON after reconnecting, so
the operator never sees duplicates or a flood.

If a read takes longer than the 20 ms tick (slow link), ticks are
skipped while it is in flight — reads never pile up behind each other.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .devices import STATUS_CONNECTED, PlcController

#: Error names in PLC order, with their bit devices (bank 1, then bank 2).
ERROR_BITS: tuple[tuple[str, str], ...] = (
    ("FEEDER DOWN ERROR", "R2000"),
    ("FEEDER UP ERROR", "R2001"),
    ("FEEDER VACCUM ERROR", "R2002"),
    ("CARD NOT AT DOUBLE CARD ERROR", "R2003"),
    ("DOUBLE CARD ERROR", "R2004"),
    ("CARD NOT AT COLOR SENSOR ERROR", "R2005"),
    ("COLOR SENSOR ERROR", "R2006"),
    ("CARD NOT AT ATR ERROR", "R2007"),
    ("ATR DOWN ERROR", "R2008"),
    ("ATR UP ERROR", "R2009"),
    ("CARD NOT AT FLIP ERROR", "R2010"),
    ("CARD FLIP DOWN ERROR", "R2011"),
    ("CARD FLIP UP ERROR", "R2012"),
    ("CARD NOT AT LASER ERROR", "R2013"),
    ("LASER NO RESPONSE ERROR", "R2014"),
    ("OUTFEEDER DOWN ERROR", "R2015"),
    ("OUTFEEDER UP ERROR", "R2100"),
    ("SERVO ERROR", "R2101"),
    ("SPARE ERROR 1", "R2102"),
    ("SPARE ERROR 2", "R2103"),
    ("SPARE ERROR 3", "R2104"),
    ("SPARE ERROR 4", "R2105"),
    ("SPARE ERROR 5", "R2106"),
    ("SPARE ERROR 6", "R2107"),
    ("SPARE ERROR 7", "R2108"),
    ("SPARE ERROR 8", "R2109"),
    ("ATR WAIT OUT ERROR", "R2110"),
    ("ATS RESPONSE WAIT ERROR", "R2111"),
    ("LASER WAIT RESPONSE ERROR", "R2112"),
    ("SPARE ERROR 9", "R2113"),
    ("SPARE ERROR 10", "R2114"),
    ("SPARE ERROR 11", "R2115"),
)

#: (first device, bit count) per contiguous bank, in poll order.
ERROR_BANKS: tuple[tuple[str, int], ...] = (
    ("R2000", 16),
    ("R2100", 16),
)

#: How often the PLC error bits are polled (milliseconds).
POLL_INTERVAL_MS = 20


class PlcErrorPoller(QObject):
    """Watch the PLC error bits and emit edge events (name, device)."""

    error_raised = pyqtSignal(str, str)   # error name, device
    error_cleared = pyqtSignal(str, str)  # error name, device
    read_failed = pyqtSignal(str)         # error text (de-duplicated)

    _bits_ready = pyqtSignal(object)      # list[bool] (32) | error text

    def __init__(self, plc: PlcController, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._plc = plc
        self._busy = False
        self._last_error = ""
        # Per-bit last-read value: True/False, or None while unknown
        # (never read, disconnected, or last read failed).
        self._known: list[bool | None] = [None] * len(ERROR_BITS)
        # Bits currently ON that have already been reported, so a
        # disconnect/reconnect cycle cannot re-report a still-ON error.
        self._reported_on: set[int] = set()

        self._bits_ready.connect(self._on_bits)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        """Stop polling (window closing). A read in flight finishes quietly."""
        self._timer.stop()

    # ── Polling ───────────────────────────────────────────────────────────
    def _poll(self) -> None:
        if self._busy or self._plc.status != STATUS_CONNECTED:
            return
        self._busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        bits: list[bool] = []
        try:
            for device, count in ERROR_BANKS:
                bits.extend(bool(b) for b in self._plc.read_bits(device, count))
        except Exception as exc:
            self._bits_ready.emit(str(exc))
            return
        self._bits_ready.emit(bits)

    def _on_bits(self, payload: object) -> None:
        self._busy = False
        if isinstance(payload, str):
            # Unknown state until the next good read; reported-ON set is
            # kept so still-active errors are not reported twice.
            self._known = [None] * len(ERROR_BITS)
            if payload != self._last_error:
                self._last_error = payload
                self.read_failed.emit(payload)
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            self._known = [None] * len(ERROR_BITS)
            return
        bits = payload  # type: ignore[assignment]
        for index, on in enumerate(bits):
            name, device = ERROR_BITS[index]
            was = self._known[index]
            if on and was is not True and index not in self._reported_on:
                self._reported_on.add(index)
                self.error_raised.emit(name, device)
            elif not on and was is True:
                self._reported_on.discard(index)
                self.error_cleared.emit(name, device)
            elif not on:
                self._reported_on.discard(index)
            self._known[index] = on

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self._known = [None] * len(ERROR_BITS)

    # ── Introspection (tests / diagnostics) ───────────────────────────────
    @property
    def active_errors(self) -> tuple[str, ...]:
        """Names of errors currently ON and already reported."""
        return tuple(ERROR_BITS[i][0] for i in sorted(self._reported_on))
