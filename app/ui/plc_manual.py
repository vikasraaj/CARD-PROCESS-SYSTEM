"""PLC Manual Control page: 12 output buttons with their signal names.

Each button toggles one output, OUT17-OUT28.  The manual control bits on
the PLC are MR200-MR211 (the PLC program drives the real outputs from
them).  The signal name (metadata) sits over the button; the button text
shows the point and its state.

Safety rules:
- Buttons are enabled only while the PLC is connected.
- Button state is kept in sync with the real PLC bits by polling while the
  page is visible; a bit being written is not overwritten by a poll.
- ALL OFF switches every one of the 12 bits off.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..devices import STATUS_CONNECTED, PlcController
from ..theme import set_class, set_status
from .plc_io import OUTPUT_NAMES
from .widgets import SectionLabel, button

#: Manual control bits: OUT17-OUT28 are driven by MR200-MR211.
BASE_PREFIX = "MR"
BASE_ADDRESS = 200
BASE_DEVICE = f"{BASE_PREFIX}{BASE_ADDRESS}"
BASE_OUTPUT_NUMBER = 17
OUTPUT_COUNT = 12

POLL_INTERVAL_MS = 400
COLUMNS = 4


class ManualOutput(QWidget):
    """Signal name over a checkable ON/OFF button for one output."""

    toggled = pyqtSignal(int, bool)  # bit index, requested state

    def __init__(self, bit: int, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bit = bit
        self._number = BASE_OUTPUT_NUMBER + bit

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        caption = QLabel(name)
        set_class(caption, "IoName")
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        caption.setWordWrap(True)
        layout.addWidget(caption)

        self._button = QPushButton()
        set_class(self._button, "ManualButton")
        self._button.setCheckable(True)
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.toggled.connect(self._on_toggled)
        layout.addWidget(self._button)
        self._refresh_text(False)

    def _refresh_text(self, on: bool) -> None:
        self._button.setText(f"OUT {self._number:02d} · {'ON' if on else 'OFF'}")

    def _on_toggled(self, checked: bool) -> None:
        self._refresh_text(checked)
        self.toggled.emit(self._bit, checked)

    def set_active(self, on: bool) -> None:
        """Reflect the real PLC state without emitting a write request."""
        if self._button.isChecked() == on:
            return
        self._button.blockSignals(True)
        self._button.setChecked(on)
        self._button.blockSignals(False)
        self._refresh_text(on)

    def set_enabled(self, enabled: bool) -> None:
        self._button.setEnabled(enabled)


class PlcManualPage(QWidget):
    """Manual ON/OFF control of OUT17-OUT32."""

    log_message = pyqtSignal(str, str)
    _bits_ready = pyqtSignal(object)        # list[bool] | error text
    _write_done = pyqtSignal(int, bool, str)  # bit, ok, error

    def __init__(self, plc: PlcController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plc = plc
        self._outputs: list[ManualOutput] = []
        self._dirty: set[int] = set()          # bits with a write in flight
        self._pending: dict[int, bool] = {}    # newest requested state per bit
        self._writer_lock = threading.Lock()
        self._writer_alive = False
        self._busy = False
        self._last_error = ""

        self._bits_ready.connect(self._on_bits)
        self._write_done.connect(self._on_write_done)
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
        header.addWidget(SectionLabel("PLC MANUAL CONTROL"))

        self._status = QLabel("○ PLC NOT CONNECTED")
        set_class(self._status, "Status")
        set_status(self._status, "disconnected")
        header.addWidget(self._status)

        header.addStretch(1)

        self._all_off = button("ALL OFF", "ToolButton")
        self._all_off.setProperty("tone", "danger")
        self._all_off.clicked.connect(self._all_off_clicked)
        header.addWidget(self._all_off)
        root.addLayout(header)

        hint = QLabel(
            f"Manual output control · OUT{BASE_OUTPUT_NUMBER}-OUT{BASE_OUTPUT_NUMBER + OUTPUT_COUNT - 1} "
            f"· PLC devices {BASE_PREFIX}{BASE_ADDRESS}-{BASE_PREFIX}{BASE_ADDRESS + OUTPUT_COUNT - 1} "
            f"· use with care"
        )
        set_class(hint, "Hint")
        root.addWidget(hint)

        grid = QGridLayout()
        grid.setSpacing(10)
        for bit in range(OUTPUT_COUNT):
            output = ManualOutput(bit, OUTPUT_NAMES[16 + bit])
            output.toggled.connect(self._queue_write)
            self._outputs.append(output)
            grid.addWidget(output, bit // COLUMNS, bit % COLUMNS)
        for row in range((OUTPUT_COUNT + COLUMNS - 1) // COLUMNS):
            grid.setRowStretch(row, 0)
        for column in range(COLUMNS):
            grid.setColumnStretch(column, 1)
        root.addLayout(grid)
        root.addStretch(1)

    # ── Writes ───────────────────────────────────────────────────────────
    def _queue_write(self, bit: int, on: bool) -> None:
        self._dirty.add(bit)
        with self._writer_lock:
            self._pending[bit] = on
            if not self._writer_alive:
                self._writer_alive = True
                threading.Thread(target=self._write_loop, daemon=True).start()

    def _write_loop(self) -> None:
        """Apply the newest requested state per bit, one write at a time."""
        while True:
            with self._writer_lock:
                if not self._pending:
                    self._writer_alive = False
                    return
                bit, on = self._pending.popitem()
            try:
                self._plc.write_device(f"{BASE_PREFIX}{BASE_ADDRESS + bit}", on)
            except Exception as exc:
                self._write_done.emit(bit, False, str(exc))
            else:
                self._write_done.emit(bit, True, "")

    def _on_write_done(self, bit: int, ok: bool, error: str) -> None:
        with self._writer_lock:
            still_pending = bit in self._pending
        if not still_pending:
            self._dirty.discard(bit)
        if not ok:
            self.log_message.emit(
                "ERROR", f"PLC write OUT{BASE_OUTPUT_NUMBER + bit} failed: {error}"
            )

    def _all_off_clicked(self) -> None:
        self.log_message.emit("INFO", "Manual control: ALL OFF requested.")
        for bit, output in enumerate(self._outputs):
            output.set_active(False)
            self._queue_write(bit, False)

    # ── Polling (keeps buttons in sync with the real outputs) ────────────
    def _poll(self) -> None:
        if self._busy or self._plc.status != STATUS_CONNECTED:
            return
        if not self.isVisible() or self.window().isMinimized():
            return
        self._busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            bits = self._plc.read_bits(BASE_DEVICE, OUTPUT_COUNT)
        except Exception as exc:
            self._bits_ready.emit(str(exc))
            return
        self._bits_ready.emit(bits)

    def _on_bits(self, payload: object) -> None:
        self._busy = False
        if isinstance(payload, str):
            if payload != self._last_error:
                self._last_error = payload
                self.log_message.emit("ERROR", f"PLC manual read failed: {payload}")
            return
        self._last_error = ""
        for bit, on in enumerate(payload):
            if bit in self._dirty:
                continue  # a write is in flight for this bit
            self._outputs[bit].set_active(bool(on))

    # ── Status ───────────────────────────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        connected = status == STATUS_CONNECTED
        if connected:
            self._status.setText("● PLC CONNECTED")
            set_status(self._status, "connected")
        else:
            self._status.setText("○ PLC NOT CONNECTED")
            set_status(self._status, "disconnected")
        for output in self._outputs:
            output.set_enabled(connected)
        self._all_off.setEnabled(connected)
