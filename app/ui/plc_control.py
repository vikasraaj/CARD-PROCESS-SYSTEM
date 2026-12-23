"""PLC Control page: the card transport station strip.

The machine is drawn as a row of stations from INFEED to REJECTION,
matching the operator's sketch.  Each station box carries the station name
as a tooltip and lights itself with its state:

    idle    neutral white
    good    green   a good card passed
    bad     red     a bad card passed

The states are set through ``set_station_state`` / ``reset_stations`` so the
PLC signals can drive them later.  The page is deliberately compact: the
strip and its legend only, not the whole window.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..theme import set_class, set_flag
from .widgets import Card, SectionLabel

#: Transport stations in machine flow order: infeed first, rejection last.
#: The machine physically runs RIGHT to LEFT, so the strip is drawn in
#: reverse: INFEEDER (station 01) on the right, REJECTION BUFFER on the left.
STATIONS: tuple[str, ...] = (
    "INFEEDER",
    "DOUBLE CARD",
    "COLOR SENSE",
    "ATR",
    "FLIPPER",
    "BUFFER",
    "NFC",
    "LASER",
    "BUFFER",
    "OUTFEEDER",
    "REJECTION BUFFER",
    "REJECTION BUFFER",
)

#: Station state values.
STATION_IDLE = "idle"
STATION_GOOD = "good"
STATION_BAD = "bad"
STATION_STATES = (STATION_IDLE, STATION_GOOD, STATION_BAD)

#: Legend entries: state, caption.
LEGEND = (
    (STATION_IDLE, "IDLE"),
    (STATION_GOOD, "GOOD CARD"),
    (STATION_BAD, "BAD CARD"),
)


class Station(QFrame):
    """One box of the transport strip; the box itself is the lamp."""

    def __init__(self, index: int, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._index = index
        self._name = name
        set_class(self, "Station")
        self.setMinimumHeight(56)

        tooltip = f"STATION {index + 1:02d} · {name}"
        self.setToolTip(tooltip)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        number = QLabel(f"{index + 1:02d}")
        set_class(number, "StationIndex")
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        number.setToolTip(tooltip)
        layout.addWidget(number)

        self.set_state(STATION_IDLE)

    @property
    def name(self) -> str:
        return self._name

    def set_state(self, state: str) -> None:
        set_flag(self, "station_state", state)


class PlcControlPage(QWidget):
    """Compact station-strip view of the machine transport."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stations: list[Station] = []
        self._build()

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        root.addWidget(SectionLabel("PLC CONTROL"))

        hint = QLabel(
            "Card transport overview · INFEED (right) → REJECTION (left) · "
            "hover a station for its name · a station lights for a good or bad card"
        )
        set_class(hint, "Hint")
        root.addWidget(hint)

        panel = Card("Panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 10, 12, 10)
        panel_layout.setSpacing(8)

        strip = QFrame()
        set_class(strip, "StationStrip")
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(0)
        # Physical layout: the card starts at the right (infeed) and moves
        # left, so station 01 is drawn rightmost.
        by_flow_index: dict[int, Station] = {}
        for position, flow_index in enumerate(reversed(range(len(STATIONS)))):
            station = Station(flow_index, STATIONS[flow_index])
            if position == len(STATIONS) - 1:
                set_flag(station, "last", True)
            strip_layout.addWidget(station, stretch=1)
            by_flow_index[flow_index] = station
        self._stations = [by_flow_index[i] for i in range(len(STATIONS))]
        panel_layout.addWidget(strip)

        # Legend
        legend_row = QHBoxLayout()
        legend_row.setSpacing(10)
        legend_row.addStretch(1)
        for state, caption in LEGEND:
            swatch = QFrame()
            set_class(swatch, "StationSwatch")
            set_flag(swatch, "station_state", state)
            swatch.setFixedSize(18, 12)
            text = QLabel(caption)
            set_class(text, "Hint")
            legend_row.addWidget(swatch)
            legend_row.addWidget(text)
            legend_row.addSpacing(14)
        legend_row.addStretch(1)
        panel_layout.addLayout(legend_row)

        root.addWidget(panel)
        root.addStretch(1)

    # ── Public API (for the PLC signal layer) ────────────────────────────
    def set_station_state(self, index: int, state: str) -> None:
        """Set one station's state (idle / good / bad)."""
        if not 0 <= index < len(self._stations):
            raise IndexError(f"station index out of range: {index}")
        if state not in STATION_STATES:
            raise ValueError(f"unknown station state: {state!r}")
        self._stations[index].set_state(state)

    def reset_stations(self) -> None:
        """Return every station to idle."""
        for station in self._stations:
            station.set_state(STATION_IDLE)
