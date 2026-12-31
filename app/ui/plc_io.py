"""PLC Input & Output page: 32 inputs and 32 outputs with live indicators.

The two banks are shown one at a time with the INPUT / OUTPUT buttons, so the
page stays readable on any screen size.

Memory map (16 bits per group, two groups per bank):

    IN 1-16   R30000-R30015      OUT 1-16   R30100-R30115
    IN 17-32  R33000-R33015      OUT 17-32  R33100-R33115

The visible bank is polled continuously while this page is shown (there is no
rate or usage limit; the KV client serialises concurrent requests safely).
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..devices import STATUS_CONNECTED, PlcController
from ..theme import set_class, set_flag, set_status
from .widgets import SectionLabel

#: PLC memory map: two groups of 16 consecutive bits per bank.
BITS_PER_GROUP = 16
INPUT_DEVICES = ("R30000", "R33000")   # IN 1-16, IN 17-32
OUTPUT_DEVICES = ("R30100", "R33100")  # OUT 1-16, OUT 17-32
IO_COUNT = BITS_PER_GROUP * 2

#: Signal name of every IO point (index 0 = IN1 / OUT1).
INPUT_NAMES = (
    "EMERGENCY PB",                 # 1
    "START PB",                     # 2
    "PAUSE PB",                     # 3
    "FEEDER DOWN",                  # 4
    "FEEDER UP",                    # 5
    "FEEDER VACCUM",                # 6
    "CARD PRESENCE AT DOUBLE CARD",  # 7
    "DOUBLE CARD SENSOR",           # 8
    "CARD AT COLOR SENSOR",         # 9
    "COLOR SENSOR",                 # 10
    "SPARE",                        # 11
    "ATR UP",                       # 12
    "ATR DOWN",                     # 13
    "CARD AT FLIP",                 # 14
    "FLIP DOWN",                    # 15
    "FLIP UP",                      # 16
    "CARD AT LASER",                # 17
    "SPARE",                        # 18
    "SPARE",                        # 19
    "OUTFEEDER DOWN",               # 20
    "OUTFEED UP",                   # 21
    "CARD AT ATR",                  # 22
    "SPARE",                        # 23
    "SPARE",                        # 24
    "SPARE",                        # 25
    "SPARE",                        # 26
    "SPARE",                        # 27
    "SPARE",                        # 28
    "LASER DONE",                   # 29
    "LASER DONE",                   # 30
    "SPARE",                        # 31
    "SPARE",                        # 32
)

OUTPUT_NAMES = (
    "SPARE",                        # 1
    "SPARE",                        # 2
    "SPARE",                        # 3
    "SPARE",                        # 4
    "SPARE",                        # 5
    "SPARE",                        # 6
    "SPARE",                        # 7
    "SPARE",                        # 8
    "SPARE",                        # 9
    "SPARE",                        # 10
    "SPARE",                        # 11
    "SPARE",                        # 12
    "SPARE",                        # 13
    "SPARE",                        # 14
    "SPARE",                        # 15
    "SPARE",                        # 16
    "MAIN AIR",                     # 17
    "FEEDER UP DOWN CYLINDER",       # 18
    "FEEDER VACCUM CYLINDER",        # 19
    "FLIP CENTERING",               # 20
    "ATR UP DOWN CYLINDER",          # 21
    "CENTERING",                    # 22
    "FLIP UP DOWN CYLINDER",         # 23
    "OUTFEEDER UP DOWN CYLINDER",    # 24
    "OUTFEEDER VACCUM CYLINDER",     # 25
    "FLIP SIDE 1",                  # 26
    "FLIP SIDE 2",                  # 27
    "FEEDER BLOWING",               # 28
    "SPARE",                        # 29
    "SPARE",                        # 30
    "SPARE",                        # 31
    "SPARE",                        # 32
)

POLL_INTERVAL_MS = 400
COLUMNS = 8


_TILE_BORDERS = (
    "#3b82f6",  # blue
    "#06b6d4",  # cyan
    "#10b981",  # emerald
    "#f59e0b",  # amber
    "#8b5cf6",  # violet
    "#ec4899",  # pink
    "#0ea5e9",  # sky
    "#6366f1",  # indigo
)


class IoTile(QFrame):
    """One IO point: indicator lamp, index, signal name and state."""

    def __init__(
        self,
        label: str,
        name: str,
        parent: QWidget | None = None,
        color_idx: int = 0,
    ) -> None:
        super().__init__(parent)
        set_class(self, "IoTile")
        self._border_color = _TILE_BORDERS[color_idx % len(_TILE_BORDERS)]
        self.setToolTip(f"{label} · {name}")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 5, 4, 5)
        layout.setSpacing(6)

        self._lamp = QLabel()
        set_class(self._lamp, "IoLamp")
        self._lamp.setFixedSize(16, 16)
        layout.addWidget(self._lamp, alignment=Qt.AlignmentFlag.AlignTop)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)

        first_line = QHBoxLayout()
        first_line.setContentsMargins(0, 0, 0, 0)
        first_line.setSpacing(4)

        self._index = QLabel(label)
        set_class(self._index, "IoIndex")
        self._index.setAlignment(Qt.AlignmentFlag.AlignCenter)
        first_line.addStretch(1)
        first_line.addWidget(self._index)
        first_line.addStretch(1)

        self._state = QLabel("--")
        set_class(self._state, "IoState")
        first_line.addWidget(self._state)
        text_layout.addLayout(first_line)

        self._name = QLabel(name)
        set_class(self._name, "IoName")
        self._name.setWordWrap(True)
        self._name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text_layout.addWidget(self._name)

        layout.addLayout(text_layout, stretch=1)
        self.set_active(None)

    def set_active(self, active: bool | None) -> None:
        on = active is True
        set_flag(self, "active", on)
        set_flag(self._lamp, "active", on)
        self._state.setText("ON" if on else ("OFF" if active is False else "--"))
        bg = "#dcfce7" if on else "#ffffff"
        self.setStyleSheet(
            f"IoTile {{ border: 2px solid {self._border_color}; "
            f"border-radius: 8px; background-color: {bg}; }}"
        )


class IoBank(QWidget):
    """A grid of IO_COUNT indicators for one bank (inputs or outputs)."""

    def __init__(self, prefix: str, names: tuple[str, ...],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bits: list[bool] | None = None

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)

        self._tiles: list[IoTile] = []
        for index in range(IO_COUNT):
            tile = IoTile(f"{prefix} {index + 1:02d}", names[index], color_idx=index)
            self._tiles.append(tile)
            grid.addWidget(tile, index // COLUMNS, index % COLUMNS)

        for column in range(COLUMNS):
            grid.setColumnStretch(column, 1)

    def set_bits(self, bits) -> None:
        self._bits = list(bits) if bits is not None else None
        for index, tile in enumerate(self._tiles):
            tile.set_active(self._bits[index] if self._bits is not None else None)

    @property
    def on_count(self) -> int:
        return sum(1 for bit in (self._bits or []) if bit)


class PlcIoPage(QWidget):
    """Live monitor of the PLC input and output banks."""

    log_message = pyqtSignal(str, str)   # level, message
    _bits_ready = pyqtSignal(str, object)  # bank, list[bool] | error text

    BANKS = ("INPUT", "OUTPUT")

    def __init__(self, plc: PlcController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plc = plc
        self._busy = False
        self._last_error = ""

        self._bits_ready.connect(self._on_bits)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

        self._build()
        self._on_plc_status(plc.NAME, plc.status, plc.detail)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(SectionLabel("PLC INPUT & OUTPUT"))

        self._status = QLabel("○ PLC NOT CONNECTED")
        set_class(self._status, "Status")
        set_status(self._status, "disconnected")
        header.addWidget(self._status)

        header.addStretch(1)

        self._counter = QLabel("ON 0 / 32")
        set_class(self._counter, "CounterLabel")
        header.addWidget(self._counter)
        root.addLayout(header)

        # Bank switch: INPUT / OUTPUT
        switch = QHBoxLayout()
        switch.setSpacing(6)
        self._bank_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for index, bank in enumerate(self.BANKS):
            btn = QPushButton(bank)
            set_class(btn, "IoBankButton")
            btn.setCheckable(True)
            btn.setChecked(index == 0)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { border-radius: 14px; padding: 6px 18px; font-weight: bold; "
                "border: 1px solid #94a3b8; background-color: #ffffff; color: #334155; } "
                "QPushButton:checked { background-color: #0ea5e9; border-color: #0284c7; color: #ffffff; }"
            )
            btn.clicked.connect(lambda checked, i=index: self._show_bank(i))
            group.addButton(btn)
            switch.addWidget(btn)
            self._bank_buttons[bank] = btn
        switch.addStretch(1)
        root.addLayout(switch)

        self._stack = QStackedWidget()
        self._banks: dict[str, IoBank] = {
            "INPUT": IoBank("IN", INPUT_NAMES),
            "OUTPUT": IoBank("OUT", OUTPUT_NAMES),
        }
        for bank in self.BANKS:
            self._stack.addWidget(self._banks[bank])
        root.addWidget(self._stack, stretch=1)

        self._show_bank(0)

    # ── Bank switching ───────────────────────────────────────────────────
    def _show_bank(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        self._update_summary()

    def _current_bank(self) -> str:
        return self.BANKS[self._stack.currentIndex()]

    # ── Polling ──────────────────────────────────────────────────────────
    def _poll(self) -> None:
        """Poll only while this page is actually on screen."""
        if self._busy or self._plc.status != STATUS_CONNECTED:
            return
        if not self.isVisible() or self.window().isMinimized():
            return
        bank = self._current_bank()
        devices = INPUT_DEVICES if bank == "INPUT" else OUTPUT_DEVICES
        self._busy = True
        threading.Thread(
            target=self._read, args=(bank, devices), daemon=True
        ).start()

    def _read(self, bank: str, devices: tuple[str, ...]) -> None:
        bits: list[bool] = []
        try:
            for device in devices:
                bits.extend(self._plc.read_bits(device, BITS_PER_GROUP))
        except Exception as exc:
            self._bits_ready.emit(bank, str(exc))
            return
        self._bits_ready.emit(bank, bits)

    def _on_bits(self, bank: str, payload: object) -> None:
        """GUI thread: apply a read result (or error text) to the bank."""
        self._busy = False

        if self._plc.status != STATUS_CONNECTED:
            # Result raced with a disconnect: drop it and show unknown,
            # never resurrect indications from a dead link.
            self._banks[bank].set_bits(None)
            self._update_summary()
            return

        if isinstance(payload, str):
            if payload != self._last_error:
                self._last_error = payload
                self.log_message.emit("ERROR", f"PLC IO read failed: {payload}")
            self._banks[bank].set_bits(None)
        else:
            self._last_error = ""
            self._banks[bank].set_bits(payload)
        self._update_summary()

    # ── Status ──────────────────────────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status == STATUS_CONNECTED:
            self._status.setText("● PLC CONNECTED")
            set_status(self._status, "connected")
        else:
            self._status.setText("○ PLC NOT CONNECTED")
            set_status(self._status, "disconnected")
            for bank in self._banks.values():
                bank.set_bits(None)
            self._update_summary()

    def _update_summary(self) -> None:
        bank = self._current_bank()
        io_bank = self._banks[bank]
        self._counter.setText(f"ON {io_bank.on_count} / {IO_COUNT}")
