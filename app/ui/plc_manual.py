"""PLC Manual Control page: machine mode switch + 12 output buttons.

Machine mode is read from the PLC bit ``MR000``:
    MR000 OFF -> MANUAL mode
    MR000 ON  -> AUTO mode

The AUTO / MANUAL buttons at the top let the operator choose the mode
(writing MR000).  Manual output control is only enabled while the machine
is in MANUAL mode and the PLC is connected.

Each output button toggles one output, OUT17-OUT28; the manual control bits
on the PLC are ``R200``-``R211`` (the PLC program drives the real outputs
from them).  The signal name (metadata) sits over the button; the button
text shows the point and its state.

Safety rules:
- Output buttons are enabled only when the PLC is connected AND the
  machine mode is MANUAL.
- Button state is kept in sync with the real PLC bits by polling while the
  page is visible; a bit being written is not overwritten by a poll.
- ALL OFF switches every one of the 12 output bits off.
"""

from __future__ import annotations

import threading

import math

from PyQt6.QtCore import Qt, QLocale, QTimer, pyqtSignal
from PyQt6.QtGui import QDoubleValidator
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..devices import STATUS_CONNECTED, PlcController
from ..plc.floats import (
    FLOAT64_LONGS,
    decode_float64,
    encode_float64,
    format_float64,
)
from ..theme import set_class, set_status
from .plc_io import OUTPUT_NAMES
from .widgets import Card, FieldColumn, SectionLabel, button

#: Machine mode bit: OFF = manual, ON = automatic.
MODE_DEVICE = "MR000"

#: Manual control bits: OUT17-OUT28 are driven by R200-R211.
BASE_PREFIX = "R"
BASE_ADDRESS = 200
BASE_DEVICE = f"{BASE_PREFIX}{BASE_ADDRESS}"
BASE_OUTPUT_NUMBER = 17
OUTPUT_COUNT = 12

#: IN16 FLIP UP input (IN1-IN16 live on R30000-R30015).
FLIP_UP_DEVICE = "R30015"
#: Outputs that stay locked until the FLIP UP input is ON in MANUAL mode.
FLIP_SIDE_BITS = frozenset(
    bit
    for bit in range(OUTPUT_COUNT)
    if OUTPUT_NAMES[16 + bit] in ("FLIP SIDE 1", "FLIP SIDE 2")
)

#: Transport devices (all 64-bit IEEE-754 doubles: 4 DM words, low word first).
POSITION_DEVICE = "DM10.L"   # actual transport position (DM10-DM13)
OFFSET_DEVICE = "DM20.L"     # transport offset (DM20-DM23)
SPEED_DEVICE = "DM30.L"      # transport step speed (DM30-DM33)
JOG_PLUS_DEVICE = "R000"
JOG_MINUS_DEVICE = "R001"
HOME_DEVICE = "R010"
STEP_DEVICE = "R012"

#: How long the HOME / STEP signal stays ON (seconds).
PULSE_SECONDS = 0.4

POLL_INTERVAL_MS = 400
COLUMNS = 4

#: Friendly log labels instead of raw PLC device names in operator messages.
_DEVICE_LABELS: dict[str, str] = {
    MODE_DEVICE: "Machine mode",
    FLIP_UP_DEVICE: "FLIP UP input",
    OFFSET_DEVICE: "Transport offset",
    SPEED_DEVICE: "Transport step speed",
    JOG_PLUS_DEVICE: "Transport JOG +",
    JOG_MINUS_DEVICE: "Transport JOG -",
    HOME_DEVICE: "Transport HOME",
    STEP_DEVICE: "Transport STEP",
}
_DEVICE_LABELS.update(
    {
        f"{BASE_PREFIX}{BASE_ADDRESS + bit}": (
            f"OUT{BASE_OUTPUT_NUMBER + bit:02d}"
        )
        for bit in range(OUTPUT_COUNT)
    }
)


def _friendly_device_name(device: str) -> str:
    return _DEVICE_LABELS.get(device, "PLC device")


_MANUAL_BORDERS = (
    "#3b82f6",  # blue
    "#06b6d4",  # cyan
    "#10b981",  # emerald
    "#f59e0b",  # amber
    "#8b5cf6",  # violet
    "#ec4899",  # pink
    "#0ea5e9",  # sky
    "#6366f1",  # indigo
)


class ManualOutput(QWidget):
    """Signal name over a checkable ON/OFF button for one output."""

    toggled = pyqtSignal(int, bool)  # bit index, requested state

    def __init__(self, bit: int, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bit = bit
        self._name = name
        self._number = BASE_OUTPUT_NUMBER + bit

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        border = _MANUAL_BORDERS[bit % len(_MANUAL_BORDERS)]
        self._button = QPushButton()
        set_class(self._button, "ManualButton")
        self._button.setMinimumHeight(44)
        self._button.setStyleSheet(
            f"QPushButton {{ border: 2px solid {border}; border-radius: 12px; "
            "background-color: #ffffff; color: #000000; padding: 6px; font-weight: bold; } "
            "QPushButton:checked { background-color: #dcfce7; } "
            "QPushButton:disabled { color: #94a3b8; background-color: #f8fafc; }"
        )
        self._button.setCheckable(True)
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.toggled.connect(self._on_toggled)
        layout.addWidget(self._button)
        self._refresh_text(False)

    def _refresh_text(self, on: bool) -> None:
        self._button.setText(f"{self._name}\nOUT {self._number:02d} · {'ON' if on else 'OFF'}")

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

    def set_tooltip(self, text: str) -> None:
        self.setToolTip(text)
        self._button.setToolTip(text)


class PlcManualPage(QWidget):
    """Machine mode switch and manual ON/OFF control of OUT17-OUT28."""

    log_message = pyqtSignal(str, str)
    _bits_ready = pyqtSignal(object)          # dict | error text
    _write_done = pyqtSignal(str, bool, str)  # device, ok, error

    def __init__(self, plc: PlcController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plc = plc
        self._outputs: list[ManualOutput] = []
        self._auto_mode: bool | None = None     # None until the PLC tells us
        self._flip_up: bool | None = None       # None until the FLIP UP input is read
        self._step_speed = 1000.0              # transport step speed (float64)
        self._dirty: set[str] = set()           # devices with a write in flight
        self._pending: list[tuple[str, object]] = []  # FIFO of (device, value)
        self._writer_lock = threading.Lock()
        self._writer_alive = False
        self._jog_held: set[str] = set()        # jog devices currently held ON
        self._momentary_retried: set[str] = set()  # OFF retry already queued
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

        self._mode_status = QLabel("● MODE UNKNOWN")
        set_class(self._mode_status, "Status")
        set_status(self._mode_status, "disconnected")
        header.addWidget(self._mode_status)

        self._mode_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for label in ("MANUAL",):
            btn = button(label, "IoBankButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet("border-radius: 12px; padding: 4px 14px;")
            btn.clicked.connect(
                lambda checked, name=label: self._on_mode_clicked(name)
            )
            group.addButton(btn)
            header.addWidget(btn)
            self._mode_buttons[label] = btn

        self._all_off = button("ALL OFF", "ToolButton")
        self._all_off.setProperty("tone", "danger")
        self._all_off.setStyleSheet("border-radius: 12px; padding: 4px 14px;")
        self._all_off.clicked.connect(self._all_off_clicked)
        header.addWidget(self._all_off)
        root.addLayout(header)

        hint = QLabel(
            f"Manual output control · "
            f"OUT{BASE_OUTPUT_NUMBER}-OUT{BASE_OUTPUT_NUMBER + OUTPUT_COUNT - 1} "
            f"· FLIP SIDE 1/2 require FLIP UP ON"
        )
        set_class(hint, "Hint")
        root.addWidget(hint)

        grid = QGridLayout()
        grid.setSpacing(10)
        for bit in range(OUTPUT_COUNT):
            output = ManualOutput(bit, OUTPUT_NAMES[16 + bit])
            if bit in FLIP_SIDE_BITS:
                output.set_tooltip(
                    "Enabled only when the PLC is connected, the machine is "
                    "in MANUAL mode and the FLIP UP input is ON."
                )
            output.toggled.connect(self._on_output_toggled)
            self._outputs.append(output)
            grid.addWidget(output, bit // COLUMNS, bit % COLUMNS)
        for column in range(COLUMNS):
            grid.setColumnStretch(column, 1)
        root.addLayout(grid)

        root.addWidget(self._build_transport_panel())
        root.addStretch(1)

    # ── Transport panel ─────────────────────────────────────────────────
    def _build_transport_panel(self) -> QWidget:
        panel = Card("TransportPanel")
        panel.setStyleSheet(
            "Card { border-radius: 14px; } "
            "Card QPushButton, Card QLineEdit, Card QLabel { border-radius: 10px; }"
        )
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(10)

        title = QLabel("TRANSPORT")
        set_class(title, "PanelTitle")
        title.setStyleSheet("color: #027a48; font-weight: bold;")
        layout.addWidget(title)

        # Row 1: position readout | offset | step speed (equal columns)
        body = QHBoxLayout()
        body.setSpacing(16)

        readout = QFrame()
        readout.setObjectName("ActualPosBox")
        readout.setStyleSheet("#ActualPosBox { border: 1px solid #155eef; }")
        set_class(readout, "PositionBox")
        readout_layout = QVBoxLayout(readout)
        readout_layout.setContentsMargins(12, 0, 12, 0)
        readout_layout.setSpacing(0)

        self._position = QLabel("--")
        set_class(self._position, "PositionValue")
        self._position.setAlignment(Qt.AlignmentFlag.AlignCenter)
        readout_layout.addWidget(self._position)
        readout.setStyleSheet("border-radius: 10px;")
        pos_col = FieldColumn("ACTUAL POSITION", readout)
        pos_col.setStyleSheet("QWidget { background: transparent; } QLabel { color: #0052a5; }")
        body.addWidget(pos_col, stretch=1)

        offset_row = QWidget()
        offset_row.setStyleSheet("background: transparent;")
        offset_layout = QHBoxLayout(offset_row)
        offset_layout.setContentsMargins(0, 0, 0, 0)
        offset_layout.setSpacing(6)
        self._offset_input = QLineEdit("0")
        self._offset_input.setStyleSheet("border: 1px solid #155eef;")
        set_class(self._offset_input, "DeviceInput")
        self._offset_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._offset_input.setValidator(self._float_validator())
        self._offset_set = button("SET", "ToolButton")
        self._offset_set.setStyleSheet("color: #000000; border: 1px solid #800080;")
        self._offset_set.clicked.connect(self._write_offset)
        offset_col = FieldColumn("OFFSET", self._offset_input)
        offset_col.setStyleSheet("QWidget { background: transparent; } QLabel { color: #0052a5; }")
        offset_layout.addWidget(offset_col, stretch=1)
        offset_layout.addWidget(self._offset_set, alignment=Qt.AlignmentFlag.AlignBottom)
        body.addWidget(offset_row, stretch=1)

        self._speed_input = QLineEdit("1000")
        self._speed_input.setStyleSheet("border: 1px solid #155eef;")
        set_class(self._speed_input, "DeviceInput")
        self._speed_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._speed_input.setValidator(self._float_validator())
        self._speed_input.editingFinished.connect(self._speed_changed)
        speed_col = FieldColumn("STEP SPEED", self._speed_input)
        speed_col.setStyleSheet("QWidget { background: transparent; } QLabel { color: #0052a5; }")
        body.addWidget(speed_col, stretch=1)

        layout.addLayout(body)

        # Row 2: jog / home / step
        jog_row = QHBoxLayout()
        jog_row.setSpacing(8)
        self._jog_minus = button("JOG -", "ManualButton")
        self._jog_plus = button("JOG +", "ManualButton")
        self._home = button("TRANSPORT HOME", "ManualButton")
        self._step = button("STEP", "ManualButton")
        for widget in (self._jog_plus, self._jog_minus, self._home, self._step):
            widget.setStyleSheet("color: #000000; border: 1px solid #800080;")
            jog_row.addWidget(widget, stretch=1)
        layout.addLayout(jog_row)

        # Jog is momentary (ON while held); HOME / STEP are 0.4 s pulses.
        self._jog_plus.pressed.connect(lambda: self._jog_pressed(JOG_PLUS_DEVICE))
        self._jog_plus.released.connect(lambda: self._jog_released(JOG_PLUS_DEVICE))
        self._jog_minus.pressed.connect(lambda: self._jog_pressed(JOG_MINUS_DEVICE))
        self._jog_minus.released.connect(lambda: self._jog_released(JOG_MINUS_DEVICE))
        self._home.clicked.connect(lambda: self._pulse(HOME_DEVICE))
        self._step.clicked.connect(lambda: self._pulse(STEP_DEVICE))
        return panel

    def _float_validator(self) -> QDoubleValidator:
        validator = QDoubleValidator(
            -1.7976931348623157e308, 1.7976931348623157e308, 15, self
        )
        validator.setNotation(QDoubleValidator.Notation.StandardNotation)
        validator.setLocale(QLocale.c())
        return validator

    def _parse_float(self, text: str, label: str) -> float | None:
        """Parse a finite float entered by the operator, logging errors."""
        try:
            value = float(text.strip())
        except ValueError:
            self.log_message.emit("ERROR", f"Invalid {label} value: {text!r}")
            return None
        if not math.isfinite(value):
            self.log_message.emit(
                "ERROR", f"Invalid {label} value: {text!r} (must be finite)"
            )
            return None
        try:
            encode_float64(value)
        except ValueError as exc:
            self.log_message.emit("ERROR", f"Invalid {label} value: {exc}")
            return None
        return value

    def _write_offset(self) -> None:
        text = self._offset_input.text().strip()
        value = self._parse_float(text, "offset")
        if value is None:
            return
        self._offset_input.setText(format_float64(value))
        self._queue_write(OFFSET_DEVICE, encode_float64(value))
        self.log_message.emit(
            "INFO",
            f"Transport offset set to {format_float64(value)}.",
        )

    def _speed_changed(self) -> None:
        """Write the transport step speed to the PLC when it changed."""
        text = self._speed_input.text().strip()
        value = self._parse_float(text, "step speed")
        if value is None:
            return
        value = max(100.0, min(5000.0, value))
        if value == self._step_speed:
            self._speed_input.setText(format_float64(value))
            return
        self._step_speed = value
        self._speed_input.setText(format_float64(value))
        self._queue_write(SPEED_DEVICE, encode_float64(value))
        self.log_message.emit(
            "INFO",
            f"Transport step speed set to {format_float64(value)}.",
        )

    # ── Mode switch ──────────────────────────────────────────────────────
    def _on_mode_clicked(self, label: str) -> None:
        if self._plc.status != STATUS_CONNECTED:
            return
        manual = label == "MANUAL"
        # MR000 OFF = manual, ON = auto.
        self._apply_mode(manual)
        self._queue_write(MODE_DEVICE, not manual)

    def _apply_mode(self, manual: bool, *, from_plc: bool = False) -> None:
        """Update the mode widgets and the manual-control interlock."""
        if from_plc:
            if self._auto_mode is not None and self._auto_mode == (not manual):
                return
            self._auto_mode = not manual
        else:
            # Optimistic while the write is on its way.
            self._auto_mode = not manual

        self._mode_buttons["MANUAL"].setChecked(manual)
        if manual:
            self._mode_status.setText("● MANUAL MODE")
            set_status(self._mode_status, "waiting")
        else:
            self._mode_status.setText("● AUTO MODE")
            set_status(self._mode_status, "connected")
        self._update_enabled()

    # ── Output writes ────────────────────────────────────────────────────
    def _flip_side_allowed(self) -> bool:
        """FLIP SIDE outputs need connected + MANUAL + FLIP UP input ON."""
        return (
            self._plc.status == STATUS_CONNECTED
            and self._auto_mode is False
            and self._flip_up is True
        )

    def _on_output_toggled(self, bit: int, on: bool) -> None:
        if bit in FLIP_SIDE_BITS and not self._flip_side_allowed():
            self._outputs[bit].set_active(not on)
            self.log_message.emit(
                "WARN",
                "FLIP SIDE output is enabled only when FLIP UP is ON in MANUAL mode.",
            )
            return
        self._queue_write(f"{BASE_PREFIX}{BASE_ADDRESS + bit}", on)

    def _queue_write(self, device: str, value: object) -> None:
        self._dirty.add(device)
        with self._writer_lock:
            self._pending.append((device, value))
            if not self._writer_alive:
                self._writer_alive = True
                threading.Thread(target=self._write_loop, daemon=True).start()

    def _write_loop(self) -> None:
        """Apply queued writes in order, one at a time."""
        while True:
            with self._writer_lock:
                if not self._pending:
                    self._writer_alive = False
                    return
                device, value = self._pending.pop(0)
            try:
                if isinstance(value, (list, tuple)):
                    self._plc.write_many(device, value)
                else:
                    self._plc.write_device(device, value)
            except Exception as exc:
                self._write_done.emit(device, False, str(exc))
            else:
                self._write_done.emit(device, True, "")

    # Momentary devices (jog / home / step) must never be left ON by a
    # failed OFF write, so a failed write to one queues exactly one
    # safety OFF retry (cleared by the next successful write).
    _MOMENTARY_DEVICES = frozenset(
        {JOG_PLUS_DEVICE, JOG_MINUS_DEVICE, HOME_DEVICE, STEP_DEVICE}
    )

    def _jog_pressed(self, device: str) -> None:
        self._jog_held.add(device)
        self._queue_write(device, True)

    def _jog_released(self, device: str) -> None:
        self._jog_held.discard(device)
        self._queue_write(device, False)

    def _on_write_done(self, device: str, ok: bool, error: str) -> None:
        with self._writer_lock:
            still_pending = any(d == device for d, _ in self._pending)
        if not still_pending:
            self._dirty.discard(device)
        if ok:
            self._momentary_retried.discard(device)
            return
        self.log_message.emit(
            "ERROR",
            f"PLC write failed ({_friendly_device_name(device)}): {error}",
        )
        if device in self._MOMENTARY_DEVICES and device not in self._momentary_retried:
            # The bit may be (or become) ON with its OFF lost: drive it
            # OFF once more. One retry only — no spin loop while the
            # link is down; the held-jog flush on reconnect covers jog.
            self._momentary_retried.add(device)
            self._queue_write(device, False)

    def _pulse(self, device: str) -> None:
        """Switch *device* ON, then OFF after PULSE_SECONDS."""
        self._queue_write(device, True)
        timer = threading.Timer(
            PULSE_SECONDS, self._queue_write, args=(device, False)
        )
        timer.daemon = True
        timer.start()

    def _all_off_clicked(self) -> None:
        self.log_message.emit("INFO", "Manual control: ALL OFF requested.")
        for bit, output in enumerate(self._outputs):
            if output._button.isChecked():
                output.set_active(False)
            self._queue_write(f"{BASE_PREFIX}{BASE_ADDRESS + bit}", False)

    # ── Polling (keeps buttons in sync with the real PLC bits) ───────────
    def _poll(self) -> None:
        if self._busy or self._plc.status != STATUS_CONNECTED:
            return
        if not self.isVisible() or self.window().isMinimized():
            return
        self._busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            mode = self._plc.read_bits(MODE_DEVICE, 1)[0]
            bits = self._plc.read_bits(BASE_DEVICE, OUTPUT_COUNT)
            flip_up = self._plc.read_bits(FLIP_UP_DEVICE, 1)[0]
            position = decode_float64(
                self._plc.read_many(POSITION_DEVICE, FLOAT64_LONGS)
            )
            offset = decode_float64(
                self._plc.read_many(OFFSET_DEVICE, FLOAT64_LONGS)
            )
            speed = decode_float64(
                self._plc.read_many(SPEED_DEVICE, FLOAT64_LONGS)
            )
        except Exception as exc:
            self._bits_ready.emit(str(exc))
            return
        self._bits_ready.emit(
            {
                "mode": bool(mode),
                "bits": bits,
                "flip_up": bool(flip_up),
                "position": position,
                "offset": offset,
                "speed": speed,
            }
        )

    def _on_bits(self, payload: object) -> None:
        self._busy = False
        if isinstance(payload, str):
            # A failed read means the displayed values are unknown: clear
            # flip/mode state so controls lock until a good read returns,
            # instead of trusting (and acting on) stale indications.
            if self._flip_up is not None or self._auto_mode is not None:
                self._flip_up = None
                self._auto_mode = None
                self._mode_status.setText("● MODE UNKNOWN")
                set_status(self._mode_status, "disconnected")
                self._update_enabled()
            if payload != self._last_error:
                self._last_error = payload
                self.log_message.emit("ERROR", f"PLC manual read failed: {payload}")
            return
        self._last_error = ""

        if self._plc.status != STATUS_CONNECTED:
            # Result raced with a disconnect: drop it, show unknown.
            self._flip_up = None
            self._update_enabled()
            return

        if "position" in payload:
            self._position.setText(format_float64(payload["position"]))

        if "offset" in payload and OFFSET_DEVICE not in self._dirty:
            if not self._offset_input.isModified():
                self._offset_input.setText(format_float64(payload["offset"]))

        if "speed" in payload and SPEED_DEVICE not in self._dirty:
            self._step_speed = payload["speed"]
            if not self._speed_input.isModified():
                self._speed_input.setText(format_float64(payload["speed"]))

        flip_changed = False
        if "flip_up" in payload:
            flip_up = bool(payload["flip_up"])
            if flip_up != self._flip_up:
                self._flip_up = flip_up
                flip_changed = True

        if MODE_DEVICE not in self._dirty:
            # MR000 ON = auto mode.
            self._apply_mode(not payload["mode"], from_plc=True)
        if flip_changed:
            self._update_enabled()

        for bit, on in enumerate(payload["bits"]):
            device = f"{BASE_PREFIX}{BASE_ADDRESS + bit}"
            if device in self._dirty:
                continue  # a write is in flight for this bit
            self._outputs[bit].set_active(bool(on))

    # ── Status ───────────────────────────────────────────────────────────
    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        connected = status == STATUS_CONNECTED
        if connected:
            self._status.setText("● PLC CONNECTED")
            set_status(self._status, "connected")
            # A jog held across a lost link may still be ON in the PLC
            # (its release write never landed): drive held jogs OFF now.
            for device in sorted(self._jog_held):
                self._queue_write(device, False)
            self._jog_held.clear()
        else:
            self._status.setText("○ PLC NOT CONNECTED")
            set_status(self._status, "disconnected")
            self._auto_mode = None
            self._flip_up = None
            self._mode_status.setText("● MODE UNKNOWN")
            set_status(self._mode_status, "disconnected")
            # Indications from a dead link are unknown, not "last known".
            for output in self._outputs:
                output.set_active(False)
            self._position.setText("--")
        self._update_enabled()

    def _update_enabled(self) -> None:
        connected = self._plc.status == STATUS_CONNECTED
        manual = self._auto_mode is False
        flip_up = self._flip_up is True
        for bit, output in enumerate(self._outputs):
            enabled = connected and manual
            if bit in FLIP_SIDE_BITS:
                enabled = enabled and flip_up
            output.set_enabled(enabled)
        self._all_off.setEnabled(connected and manual)
        for widget in (
            self._offset_input, self._offset_set, self._speed_input,
            self._jog_minus, self._jog_plus, self._home, self._step,
        ):
            widget.setEnabled(connected and manual)
        for btn in self._mode_buttons.values():
            btn.setEnabled(connected)
