"""PLC Control page: the card transport station strip.

The machine is drawn as a row of stations, left to right (outfeed side to
infeed side), matching the operator's sketch. Each station box carries the
station name as a tooltip and a state indicator:

    idle    grey    nothing at the station
    active  blue    a card is at / the station is working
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

#: Transport stations, left to right as drawn (outfeed -> infeed).
STATIONS: tuple[str, ...] = (
    "REJECTION BUFFER",
    "REJECTION BUFFER",
    "OUTFEEDER",
    "BUFFER",
    "LASER",
    "NFC",
    "BUFFER",
    "FLIPPER",
    "ATR",
    "COLOR SENSE",
    "DOUBLE CARD",
    "INFEEDER",
)

#: Station state values.
STATION_IDLE = "idle"
STATION_ACTIVE = "active"
STATION_GOOD = "good"
STATION_BAD = "bad"
STATION_STATES = (STATION_IDLE, STATION_ACTIVE, STATION_GOOD, STATION_BAD)

#: Legend entries: state, caption.
LEGEND = (
    (STATION_IDLE, "IDLE"),
    (STATION_ACTIVE, "ACTIVE"),
    (STATION_GOOD, "GOOD CARD"),
    (STATION_BAD, "BAD CARD"),
)


class StationLamp(QLabel):
    """Small round indicator coloured by the station state."""

    def __init__(self, state: str = STATION_IDLE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_class(self, "StationLamp")
        self.setFixedSize(12, 12)
        self.set_state(state)

    def set_state(self, state: str) -> None:
        set_flag(self, "station_state", state)


class Station(QFrame):
    """One box of the transport strip: index, lamp and name tooltip."""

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
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        number = QLabel(f"{index + 1:02d}")
        set_class(number, "StationIndex")
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        number.setToolTip(tooltip)
        layout.addWidget(number)

        self._lamp = StationLamp()
        self._lamp.setToolTip(tooltip)
        lamp_row = QHBoxLayout()
        lamp_row.addStretch(1)
        lamp_row.addWidget(self._lamp)
        lamp_row.addStretch(1)
        layout.addLayout(lamp_row)

    @property
    def name(self) -> str:
        return self._name

    def set_state(self, state: str) -> None:
        self._lamp.set_state(state)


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
            "Card transport overview · hover a station for its name · "
            "states follow the machine and card results"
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
        for index, name in enumerate(STATIONS):
            station = Station(index, name)
            if index == len(STATIONS) - 1:
                set_flag(station, "last", True)
            strip_layout.addWidget(station, stretch=1)
            self._stations.append(station)
        panel_layout.addWidget(strip)

        # Legend
        legend_row = QHBoxLayout()
        legend_row.setSpacing(16)
        legend_row.addStretch(1)
        for state, caption in LEGEND:
            lamp = StationLamp(state)
            text = QLabel(caption)
            set_class(text, "Hint")
            legend_row.addWidget(lamp)
            legend_row.addWidget(text)
        legend_row.addStretch(1)
        panel_layout.addLayout(legend_row)

        root.addWidget(panel)
        root.addStretch(1)

    # ── Public API (for the PLC signal layer) ────────────────────────────
    def set_station_state(self, index: int, state: str) -> None:
        """Set one station's state (idle / active / good / bad)."""
        if not 0 <= index < len(self._stations):
            raise IndexError(f"station index out of range: {index}")
        if state not in STATION_STATES:
            raise ValueError(f"unknown station state: {state!r}")
        self._stations[index].set_state(state)

    def reset_stations(self) -> None:
        """Return every station to idle."""
        for station in self._stations:
            station.set_state(STATION_IDLE)
