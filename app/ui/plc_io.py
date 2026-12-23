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

POLL_INTERVAL_MS = 400
COLUMNS = 8


class IoTile(QFrame):
    """One IO point: indicator lamp + index + state."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_class(self, "IoTile")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)

        self._lamp = QLabel()
        set_class(self._lamp, "IoLamp")
        self._lamp.setFixedSize(16, 16)
        layout.addWidget(self._lamp)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(0)

        self._index = QLabel(label)
        set_class(self._index, "IoIndex")
        text_layout.addWidget(self._index)

        self._state = QLabel("--")
        set_class(self._state, "IoState")
        text_layout.addWidget(self._state)

        layout.addLayout(text_layout)
        layout.addStretch(1)
        self.set_active(None)

    def set_active(self, active: bool | None) -> None:
        on = active is True
        set_flag(self, "active", on)
        set_flag(self._lamp, "active", on)
        self._state.setText("ON" if on else ("OFF" if active is False else "--"))


class IoBank(QWidget):
    """A grid of IO_COUNT indicators for one bank (inputs or outputs)."""

    def __init__(self, prefix: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bits: list[bool] | None = None

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)

        self._tiles: list[IoTile] = []
        for index in range(IO_COUNT):
            tile = IoTile(f"{prefix} {index + 1:02d}")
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

        self._address = QLabel()
        set_class(self._address, "Hint")
        header.addWidget(self._address)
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
            btn.clicked.connect(lambda checked, i=index: self._show_bank(i))
            group.addButton(btn)
            switch.addWidget(btn)
            self._bank_buttons[bank] = btn
        switch.addStretch(1)
        root.addLayout(switch)

        self._stack = QStackedWidget()
        self._banks: dict[str, IoBank] = {
            "INPUT": IoBank("IN"),
            "OUTPUT": IoBank("OUT"),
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

    def _base_device(self, bank: str) -> str:
        devices = INPUT_DEVICES if bank == "INPUT" else OUTPUT_DEVICES
        return " + ".join(devices)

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
        self._address.setText(
            f"{'INPUT' if bank == 'INPUT' else 'OUTPUT'} DEVICES: {self._base_device(bank)}"
        )
