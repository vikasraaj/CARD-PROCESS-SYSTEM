"""Devices & Modes page: device cards, connect controls and working modes."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

import json
import threading

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIntValidator, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..atr_parameters import DEFAULT_SETTINGS, load_kept_settings, save_kept_settings
from ..nfc_parameters import apply_nfc_settings as _apply_nfc_settings
from ..nfc_parameters import read_nfc_parameters as _fetch_nfc_parameters
from ..atr_parameters import apply_atr_settings as _apply_atr_settings
from ..atr_parameters import read_atr_settings as _fetch_atr_settings
from ..devices import (
    STATUS_CONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    ContactReader,
    Device,
    LaserController,
    NfcReader,
    PLC_DEFAULT_IP,
    PlcController,
)
from ..resources import resource_path
from ..state import MODES, AppState
from ..theme import set_class, set_flag
from .widgets import (
    Card,
    DetailLabel,
    FieldColumn,
    SectionLabel,
    StatusLabel,
    button,
)

#: Line-broken labels for the mode buttons (as in the sketch).
MODE_LABELS = {
    "TRANSPORT ONLY MODE": "TRANSPORT\nONLY MODE",
    "CONTACT MODE ONLY": "CONTACT\nMODE ONLY",
    "NFC MODE ONLY": "NFC\nMODE ONLY",
    "LASER MODE ONLY": "LASER\nMODE ONLY",
    "CONTACT + LASER MODE": "CONTACT +\nLASER MODE",
    "NFC + LASER MODE": "NFC +\nLASER MODE",
}


def _input(
    text: str = "",
    validator: QIntValidator | None = None,
    read_only: bool = False,
) -> QLineEdit:
    field = QLineEdit(text)
    # readOnly must be set before the class property is polished, so the
    # QSS [readOnly="true"] rule applies.
    field.setReadOnly(read_only)
    set_class(field, "DeviceInput")
    field.setAlignment(Qt.AlignmentFlag.AlignCenter)
    if validator is not None:
        field.setValidator(validator)
    return field


class DeviceErrorDialog(QDialog):
    """Popup dialog showing only PLC errors (R2000-R2015, R2100-R2115).

    Errors are split into two sections with timestamps:
      * ACTIVE  (RED)   — bit still ON, needs attention
      * RESOLVED (GREEN) — bit went OFF, cleared
    Errors stay visible until the PLC bit clears.
    """

    def __init__(
        self,
        plc_errors: dict[str, tuple[str, str]],  # name -> ("active"|"resolved", "HH:MM:SS")
        parent: QWidget | None = None,
        flip_cb: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("PLC Error")
        self.resize(420, 300)
        self._plc_errors = dict(plc_errors)
        self._on_right = False
        self._flip_cb = flip_cb

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QLabel("PLC ERROR")
        header.setStyleSheet("color: #d92d20; font-size: 13px; font-weight: bold;")
        layout.addWidget(header)

        hint = QLabel(
            '<span style="color:#b53a2f; font-weight:600;">Red = error active</span>'
            ' &nbsp;&middot;&nbsp; '
            '<span style="color:#157a3c; font-weight:600;">Green = resolved</span>'
        )
        set_class(hint, "Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        box_style = (
            "font-family: Consolas; font-size: 12px;"
            "background: #f2f4f7; border: 1px solid #d0d5dd; border-radius: 4px; padding: 6px;"
        )

        self._text = QTextEdit()
        self._text.setReadOnly(True)
        self._text.setStyleSheet(box_style)
        self._refresh_text()
        layout.addWidget(self._text, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        flip_btn = QPushButton("⇄ Flip")
        flip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        flip_btn.clicked.connect(self._flip)
        btn_row.addWidget(flip_btn)

        save_btn = QPushButton("💾 Save")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        hide_btn = QPushButton("Hide")
        hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hide_btn.clicked.connect(self.accept)
        btn_row.addWidget(hide_btn)

        layout.addLayout(btn_row)

    def _flip(self) -> None:
        if self._flip_cb is not None:
            x, y = self._flip_cb()
            self.move(x, y)
            return
        self._on_right = not self._on_right
        parent = self.parentWidget()
        if parent is not None:
            geo = parent.frameGeometry()
            if self._on_right:
                x = geo.right() - self.width() - 24
            else:
                x = geo.left() + 28
            self.move(x, self.y())

    def _refresh_text(self) -> None:
        """Rebuild the error list with two sections: ACTIVE (red) then RESOLVED (green)."""
        active = [
            (name, ts) for name, (status, ts) in self._plc_errors.items()
            if status == "active"
        ]
        resolved = [
            (name, ts) for name, (status, ts) in self._plc_errors.items()
            if status == "resolved"
        ]

        lines: list[str] = []

        # ── ACTIVE ERRORS (red) ──────────────────────────────────────
        lines.append('<span style="color:#b53a2f;"><b>● ACTIVE ERRORS</b></span>')
        if active:
            for name, ts in sorted(active):
                lines.append(
                    f'<span style="color:#475467;">[{ts}]</span>  '
                    f'<span style="color:#b53a2f;"><b>ACTIVE</b></span>  '
                    f'<span style="color:#1d2b3a;">{name}</span>'
                )
        else:
            lines.append('<span style="color:#475467;">  (none)</span>')
        lines.append("")

        # ── RESOLVED ERRORS (green) ──────────────────────────────────
        lines.append('<span style="color:#157a3c;"><b>● RESOLVED ERRORS</b></span>')
        if resolved:
            for name, ts in sorted(resolved):
                lines.append(
                    f'<span style="color:#475467;">[{ts}]</span>  '
                    f'<span style="color:#157a3c;"><b>RESOLVED</b></span>  '
                    f'<span style="color:#1d2b3a;">{name}</span>'
                )
        else:
            lines.append('<span style="color:#475467;">  (none)</span>')

        self._text.setHtml("<br>".join(lines))

    def update_errors(self, plc_errors: dict[str, tuple[str, str]]) -> None:
        """Replace the error dict and refresh the display (live update)."""
        self._plc_errors = dict(plc_errors)
        self._refresh_text()

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save PLC Errors", "plc_errors.txt", "Text Files (*.txt);;All Files (*)"
        )
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self._text.toPlainText() + "\n")


class DeviceCard(Card):
    """One device: title, address fields, live status and connect toggle."""

    def __init__(
        self,
        device: Device,
        fields: list[tuple[str, QWidget]],
        connect_cb: Callable[["DeviceCard"], None],
        parent: QWidget | None = None,
        footer: QWidget | None = None,
        icon_path: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__("DeviceCard", parent)
        self.device = device
        self.inputs: dict[str, QWidget] = {}
        self._connect_cb = connect_cb
        self._footer = footer
        self._icon_path = icon_path
        self.setMinimumHeight(220)
        self._build(fields)
        device.status_changed.connect(self._on_status)
        self._on_status(device.NAME, device.status, device.detail)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self, fields: list[tuple[str, QWidget]]) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel(self.device.NAME)
        set_class(title, "DeviceTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(title)
        header.addStretch(1)
        self._status = StatusLabel()
        header.addWidget(self._status)
        layout.addLayout(header)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet("color: #ffffff; background: #ffffff; max-height: 1px;")
        layout.addWidget(divider)

        body_row = QHBoxLayout()
        body_row.setSpacing(16)

        if self._icon_path is not None:
            icon_lbl = QLabel()
            pix = QPixmap(resource_path(*self._icon_path))
            if not pix.isNull():
                icon_lbl.setPixmap(
                    pix.scaled(
                        96,
                        96,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                icon_lbl.setFixedSize(104, 104)
                icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                body_row.addWidget(icon_lbl, alignment=Qt.AlignmentFlag.AlignVCenter)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_col.addStretch(1)

        field_row = QHBoxLayout()
        field_row.setSpacing(16)
        field_row.addStretch(1)
        for caption, widget in fields:
            self.inputs[caption] = widget
            if isinstance(widget, QLineEdit):
                widget.setStyleSheet(
                    "background-color: #ffffff; color: #000000; font-weight: bold; border: 1.5px solid #000000; border-radius: 6px;"
                )
            field_row.addWidget(FieldColumn(caption, widget))
        field_row.addStretch(1)
        right_col.addLayout(field_row)

        self._detail = DetailLabel()
        self._detail.setStyleSheet("color: #000000; font-weight: bold;")
        right_col.addWidget(self._detail)

        self._connect_btn = button("CONNECT", "ConnectButton")
        self._connect_btn.setCheckable(True)
        self._connect_btn.clicked.connect(self._toggle)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        btn_row.addWidget(self._connect_btn)
        if self._footer is not None:
            btn_row.addWidget(self._footer)
        btn_row.addStretch(1)
        right_col.addLayout(btn_row)
        right_col.addStretch(1)

        body_row.addLayout(right_col, stretch=1)
        if self._icon_path is not None:
            body_row.addSpacing(104)
        layout.addLayout(body_row, stretch=1)

    # ── Behaviour ─────────────────────────────────────────────────────────
    def _toggle(self) -> None:
        if self.device.status in (STATUS_CONNECTED, STATUS_WAITING):
            self.device.disconnect()
        else:
            self._connect_cb(self)

    def request_connect(self) -> None:
        """Connect using the current field values (used by INITIALIZE too)."""
        self._connect_cb(self)

    def _on_status(self, name: str, status: str, detail: str) -> None:
        set_flag(self, "status", status)
        self._status.set_status(status, detail)
        self._detail.show_detail(detail)
        active = status in (STATUS_CONNECTED, STATUS_WAITING)
        self._connect_btn.setChecked(active)
        self._connect_btn.setText("DISCONNECT" if active else "CONNECT")
        if status == STATUS_CONNECTED:
            bg, border = "#b0cef7", "#1d4ed8"
        else:
            bg, border = "#f9b4b4", "#b91c1c"
        conn_bg, conn_hover = ("#dc2626", "#b91c1c") if active else ("#2563eb", "#1d4ed8")
        self.setStyleSheet(
            f'QFrame[class="DeviceCard"] {{ background: {bg}; border: 2px solid {border}; border-radius: 10px; }}'
            'QFrame[class="DeviceCard"] QLabel { color: #000000; font-weight: bold; }'
            'QFrame[class="DeviceCard"] QLabel[class="DetailLabel"] { color: #000000; font-weight: bold; }'
            'QFrame[class="DeviceCard"] QLineEdit[class="DeviceInput"] { background: #ffffff; color: #000000; font-weight: bold; border: 1.5px solid #000000; border-radius: 6px; }'
            'QFrame[class="DeviceCard"] QLineEdit[class="DeviceInput"][readOnly="true"] { background: #f8fafc; color: #000000; border: 1.5px solid #000000; }'
            'QFrame[class="DeviceCard"] QPushButton { background: #2563eb; color: #ffffff; border: 1px solid #1d4ed8; border-radius: 6px; font-weight: bold; padding: 6px 14px; }'
            'QFrame[class="DeviceCard"] QPushButton:hover { background: #1d4ed8; }'
            f'QFrame[class="DeviceCard"] QPushButton[class="ConnectButton"] {{ background: {conn_bg}; border-color: {conn_hover}; }}'
            f'QFrame[class="DeviceCard"] QPushButton[class="ConnectButton"]:hover {{ background: {conn_hover}; }}'
        )


class DevicesModesPage(QWidget):
    """The first window: four device cards + the working-mode selector."""

    log_message = pyqtSignal(str, str)  # level, message
    nfc_auto_inventory_changed = pyqtSignal(str)  # message for Testing NFC EXCHANGE LOG
    _readers_ready = pyqtSignal(list)   # PC/SC reader names, from a worker
    _atr_params_ready = pyqtSignal(dict)  # ATR settings dict, from a worker
    _atr_apply_done = pyqtSignal(dict)    # apply errors {field: message}
    _nfc_params_ready = pyqtSignal(dict)  # NFC parameter dict, from a worker
    _nfc_apply_done = pyqtSignal(dict)    # NFC apply errors {field: message}
    _nfc_beep_done = pyqtSignal(bool)     # NFC beep test result

    def __init__(
        self,
        state: AppState,
        plc: PlcController,
        laser: LaserController,
        nfc: NfcReader,
        contact: ContactReader,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._plc = plc
        self._laser = laser
        self._nfc = nfc
        self._contact = contact
        self._cards: list[DeviceCard] = []
        self._mode_buttons: dict[str, QPushButton] = {}
        self._refreshing_readers = False
        self._atr_value_labels: dict[str, QLabel] = {}
        self._atr_snapshot: dict = {}
        self._atr_dialog: QDialog | None = None
        self._readers_ready.connect(self._apply_readers)
        self._atr_params_ready.connect(self._fill_atr_parameters)
        self._atr_apply_done.connect(self._on_atr_applied)
        self._nfc_params_ready.connect(self._fill_nfc_parameters)
        self._nfc_apply_done.connect(self._on_nfc_applied)
        self._nfc_beep_done.connect(self._on_nfc_beep_done)
        self._build()
        self._contact.status_changed.connect(self._on_contact_status)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        # ── DEVICES ──────────────────────────────────────────────────────
        layout.addWidget(SectionLabel("DEVICES"))

        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        port_validator = QIntValidator(1, 65535, self)

        plc_ip = _input(PLC_DEFAULT_IP, read_only=True)
        plc_ip.setMinimumWidth(170)
        plc_ip.setToolTip("Keyence KV PLC · Host Link over TCP (port 8501)")
        plc_card = DeviceCard(
            self._plc,
            [("IP ADDRESS", plc_ip)],
            self._connect_plc,
            icon_path=("assets", "devices", "plc_icon.png"),
        )

        laser_ip = _input("127.0.0.1", read_only=True)
        laser_ip.setMinimumWidth(170)
        laser_ip.setToolTip(
            "Address of this PC. The laser software connects to this machine; "
            "only the port is used."
        )
        laser_port = _input("1000", port_validator)
        laser_port.setMinimumWidth(120)
        laser_card = DeviceCard(
            self._laser,
            [("IP ADDRESS", laser_ip), ("PORT NUMBER", laser_port)],
            self._connect_laser,
            icon_path=("assets", "devices", "laser_icon.png"),
        )

        self._reader_field = _input("Auto-detecting reader...", read_only=True)
        self._reader_field.setMinimumWidth(240)
        self._parameter_btn = button("PARAMETER", "ToolButton")
        self._parameter_btn.setMinimumWidth(150)
        self._parameter_btn.setMinimumHeight(36)
        self._parameter_btn.setToolTip(
            "Show ATR information, protocol, voltage, frequency and baud speed"
        )
        self._parameter_btn.clicked.connect(self._show_atr_parameters)
        contact_card = DeviceCard(
            self._contact,
            [("DETECTED DEVICE", self._reader_field)],
            self._connect_contact,
            footer=self._parameter_btn,
            icon_path=("assets", "devices", "contact_icon.png"),
        )
        self._refresh_readers()

        nfc_ip = _input("192.168.1.200")
        nfc_ip.setMinimumWidth(170)
        nfc_port = _input("9090", port_validator)
        nfc_port.setMinimumWidth(120)
        self._nfc_parameter_btn = button("PARAMETER", "ToolButton")
        self._nfc_parameter_btn.setMinimumWidth(150)
        self._nfc_parameter_btn.setMinimumHeight(36)
        self._nfc_parameter_btn.setToolTip(
            "Show and edit NFC reader parameters (RF power, auto-inventory)"
        )
        self._nfc_parameter_btn.clicked.connect(self._show_nfc_parameters)
        nfc_card = DeviceCard(
            self._nfc,
            [("IP ADDRESS", nfc_ip), ("PORT NUMBER", nfc_port)],
            self._connect_nfc,
            footer=self._nfc_parameter_btn,
            icon_path=("assets", "devices", "nfc_icon.png"),
        )

        for card, (row, col) in zip(
            [plc_card, laser_card, contact_card, nfc_card],
            [(0, 0), (0, 1), (1, 0), (1, 1)],
        ):
            self._cards.append(card)
            grid.addWidget(card, row, col)

        layout.addLayout(grid, stretch=1)

        # ── MODES ───────────────────────────────────────────────────────
        layout.addWidget(SectionLabel("MODES"))

        modes_box = Card("ModesBox")
        modes_box.setStyleSheet(
            'QFrame[class="ModesBox"] { background: #e0e7ff; border: 2px solid #818cf8; border-radius: 10px; }'
        )
        modes_box.setMinimumHeight(76)
        modes_box.setMaximumHeight(92)
        modes_layout = QHBoxLayout(modes_box)
        modes_layout.setContentsMargins(12, 10, 12, 10)
        modes_layout.setSpacing(10)

        group = QButtonGroup(self)
        group.setExclusive(True)
        for mode in MODES:
            btn = button(MODE_LABELS.get(mode, mode), "ModeButton")
            btn.setCheckable(True)
            btn.setChecked(mode == self._state.mode)
            btn.clicked.connect(lambda checked, m=mode: self._state.set_mode(m))
            group.addButton(btn)
            modes_layout.addWidget(btn, stretch=1)
            self._mode_buttons[mode] = btn

        layout.addWidget(modes_box)

        self._state.mode_changed.connect(self._on_mode_changed)

    # ── Device connect callbacks ─────────────────────────────────────────
    def _port_of(self, card: DeviceCard, caption: str, fallback: int) -> int:
        text = card.inputs[caption].text().strip()
        try:
            port = int(text)
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            self.log_message.emit("ERROR", f"Invalid port number '{text}'.")
            return fallback
        return port

    def _connect_plc(self, card: DeviceCard) -> None:
        self._plc.connect(card.inputs["IP ADDRESS"].text())

    def _connect_laser(self, card: DeviceCard) -> None:
        port = self._port_of(card, "PORT NUMBER", 1000)
        self._laser.start(port)

    def _connect_contact(self, card: DeviceCard) -> None:
        text = self._reader_field.text().strip()
        self._contact.connect("" if text == "Auto-detecting reader..." else text)

    def _connect_nfc(self, card: DeviceCard) -> None:
        ip = card.inputs["IP ADDRESS"].text().strip()
        port = self._port_of(card, "PORT NUMBER", 9090)
        self._nfc.connect(ip, port)

    # ── Helpers ──────────────────────────────────────────────────────────
    # ── ATR parameters popup (PARAMETER button, extended ATR library) ─────
    _CLOCK_OPTIONS = (
        (12, "4.0 MHz (÷12)"),
        (10, "4.8 MHz (÷10)"),
        (8, "6.0 MHz (÷8)"),
        (7, "6.8 MHz (÷7)"),
        (6, "8.0 MHz (÷6)"),
        (5, "9.6 MHz (÷5)"),
        (4, "12.0 MHz (÷4)"),
        (3, "16.0 MHz (÷3)"),
    )

    def _show_atr_parameters(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("ATR Parameters")
        dlg.resize(640, 520)
        dlg.setMinimumSize(560, 420)
        dlg.setStyleSheet(
            "QDialog, QScrollArea, QWidget { background: #eff6ff; }"
            "QLabel { color: #000000; font-weight: bold; }"
            "QLabel[class=\"PanelTitle\"] { color: #1d4ed8; font-size: 13px; font-weight: 800; letter-spacing: 1px; padding-top: 4px; }"
            "QLineEdit, QComboBox, QSpinBox { background: #ffffff; color: #000000; border: 1px solid #93c5fd; border-radius: 6px; padding: 4px 8px; }"
            "QLineEdit[readOnly=\"true\"] { background: #dbeafe; color: #1e3a8a; }"
            "QPushButton { background: #2563eb; color: #ffffff; border: 1px solid #1d4ed8; border-radius: 6px; padding: 6px 14px; font-weight: 700; }"
            "QPushButton:hover { background: #1d4ed8; }"
        )
        # Scrollable content, centred on the main window (like NFC popup).
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        scroll.setWidget(content)
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        title = QLabel("ATR PARAMETERS")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        # Card fact readouts (read-only).
        card_form = QFormLayout()
        card_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._atr_readouts: dict[str, QLineEdit] = {}
        atr_field = QLineEdit("Reading…")
        set_class(atr_field, "DeviceInput")
        atr_field.setReadOnly(True)
        atr_field.setCursorPosition(0)
        self._atr_readouts["atr_info"] = atr_field
        card_form.addRow("ATR READER INFO:", atr_field)
        supported_field = QLineEdit("Reading…")
        set_class(supported_field, "DeviceInput")
        supported_field.setReadOnly(True)
        supported_field.setCursorPosition(0)
        supported_field.setToolTip(
            "Protocols offered by the inserted card, parsed from its ATR interface bytes."
        )
        self._atr_readouts["supported_protocol"] = supported_field
        card_form.addRow("CARD SUPPORTED PROTOCOL:", supported_field)
        layout.addLayout(card_form)

        # Editable reader settings.
        settings_title = QLabel("READER PARAMETERS")
        set_class(settings_title, "PanelTitle")
        layout.addWidget(settings_title)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self._atr_mode_combo = QComboBox()
        set_class(self._atr_mode_combo, "DeviceInput")
        for name, value in (("ISO", 0), ("EMV", 1), ("SYNCHRONOUS", 2)):
            self._atr_mode_combo.addItem(name, value)
        form.addRow("Reader Mode:", self._atr_mode_combo)

        self._atr_protocol_combo = QComboBox()
        set_class(self._atr_protocol_combo, "DeviceInput")
        self._atr_protocol_combo.addItems(["T0", "T1"])
        self._atr_protocol_combo.setCurrentIndex(-1)
        self._atr_protocol_combo.setPlaceholderText("Reading…")
        self._atr_protocol_combo.setToolTip(
            "Negotiated card protocol. Select T0 or T1 and press Apply "
            "to renegotiate the connection at that protocol."
        )
        form.addRow("ATR READER CURRENT PROTOCOL:", self._atr_protocol_combo)

        voltage_row = QHBoxLayout()
        self._atr_voltage_checks: dict[int, QCheckBox] = {}
        for bit, label in ((1, "5V (Class A)"), (2, "3V (Class B)"), (4, "1.8V (Class C)")):
            check = QCheckBox(label)
            check.setChecked(True)
            self._atr_voltage_checks[bit] = check
            voltage_row.addWidget(check)
        voltage_row.addStretch(1)
        form.addRow("ATR Current Voltage Level:", voltage_row)
        voltage_hint = QLabel(
            "All three classes can be enabled together — the reader tries "
            "each in its power-up sequence until the card answers."
        )
        set_class(voltage_hint, "Hint")
        voltage_hint.setWordWrap(True)
        form.addRow("", voltage_hint)

        self._atr_clock_combo = QComboBox()
        set_class(self._atr_clock_combo, "DeviceInput")
        for divisor, label in self._CLOCK_OPTIONS:
            self._atr_clock_combo.addItem(label, divisor)
        self._atr_clock_combo.setCurrentIndex(1)  # 4.8 MHz default
        form.addRow("ATR Current Frequency:", self._atr_clock_combo)

        etu_row = QHBoxLayout()
        self._atr_etu_spin = QSpinBox()
        set_class(self._atr_etu_spin, "DeviceInput")
        self._atr_etu_spin.setRange(1, 1_000_000)
        self._atr_etu_spin.setValue(372)
        self._atr_etu_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._atr_baud_lbl = QLabel("—")
        set_class(self._atr_baud_lbl, "DetailLabel")
        etu_row.addWidget(self._atr_etu_spin)
        baud_caption = QLabel("ATR Baud Speed:")
        set_class(baud_caption, "FieldLabel")
        etu_row.addWidget(baud_caption)
        etu_row.addWidget(self._atr_baud_lbl, stretch=1)
        form.addRow("ETU:", etu_row)
        layout.addLayout(form)
        self._atr_clock_combo.currentIndexChanged.connect(self._update_baud_preview)
        self._atr_etu_spin.valueChanged.connect(self._update_baud_preview)
        self._update_baud_preview()

        self._atr_status = QLabel("Reading parameters from reader…")
        set_class(self._atr_status, "Hint")
        self._atr_status.setWordWrap(True)
        layout.addWidget(self._atr_status)

        btn_row = QHBoxLayout()
        btn_grid = QGridLayout()
        btn_grid.setSpacing(8)
        read_btn = button("Read from Reader", "ToolButton")
        read_btn.clicked.connect(lambda: self._start_atr_read())
        apply_btn = button("Apply to Reader", "ToolButton")
        apply_btn.setProperty("tone", "start")
        apply_btn.clicked.connect(self._apply_atr_from_dialog)
        defaults_btn = button("Restore Defaults", "ToolButton")
        defaults_btn.setToolTip(
            "Load factory defaults into the controls (ISO, all voltages, "
            "4.8 MHz, ETU 372). Nothing is written until Apply."
        )
        defaults_btn.clicked.connect(self._restore_atr_defaults)
        save_btn = button("Save to File…", "ToolButton")
        save_btn.clicked.connect(self._save_atr_parameters)
        load_btn = button("Load from File…", "ToolButton")
        load_btn.clicked.connect(self._load_atr_parameters)
        close_btn = button("Close", "ToolButton")
        close_btn.clicked.connect(dlg.accept)
        for col, widget in enumerate((read_btn, apply_btn, defaults_btn)):
            btn_grid.addWidget(widget, 0, col)
        for col, widget in enumerate((save_btn, load_btn, close_btn)):
            btn_grid.addWidget(widget, 1, col)
        layout.addLayout(btn_grid)

        self._atr_dialog = dlg
        self._atr_snapshot = {}
        # Prefill from the settings this software keeps, then refresh live.
        kept_current = load_kept_settings().get("current")
        if kept_current:
            try:
                self._set_atr_controls(kept_current)
            except (TypeError, ValueError):
                pass  # a stale/corrupt kept file must never break the popup
        window_geo = self.window().geometry()
        dlg.move(window_geo.center() - dlg.rect().center())
        self._start_atr_read()
        try:
            dlg.exec()
        finally:
            self._atr_dialog = None

    def _update_baud_preview(self) -> None:
        divisor = self._atr_clock_combo.currentData()
        mhz = {12: 4.0, 10: 4.8, 8: 6.0, 7: 6.8, 6: 8.0, 5: 9.6, 4: 12.0, 3: 16.0}.get(divisor)
        etu = self._atr_etu_spin.value()
        if mhz and etu > 0:
            self._atr_baud_lbl.setText(f"{int(round(mhz * 1_000_000 / etu))} bps")
        else:
            self._atr_baud_lbl.setText("—")

    def _current_atr_settings(self) -> dict:
        mask = 0
        for bit, check in self._atr_voltage_checks.items():
            if check.isChecked():
                mask |= bit
        divisor = int(self._atr_clock_combo.currentData())
        mhz = {12: 4.0, 10: 4.8, 8: 6.0, 7: 6.8, 6: 8.0, 5: 9.6, 4: 12.0, 3: 16.0}.get(divisor)
        etu = int(self._atr_etu_spin.value())
        return {
            "reader_mode_value": int(self._atr_mode_combo.currentData()),
            "reader_mode": self._atr_mode_combo.currentText(),
            "protocol": self._atr_protocol_combo.currentText()
            if self._atr_protocol_combo.currentIndex() >= 0
            else None,
            "voltage_mask": mask,
            "clock_divisor": divisor,
            "frequency_mhz": mhz,
            "etu": etu,
            "baud_bps": int(round(mhz * 1_000_000 / etu)) if mhz and etu else None,
        }

    def _start_atr_read(self) -> None:
        self._atr_status.setText("Reading parameters from reader…")
        reader_name = self._contact.reader_name or None
        threading.Thread(
            target=self._read_atr_thread, args=(reader_name,), daemon=True
        ).start()

    def _read_atr_thread(self, reader_name: str | None) -> None:
        # Reuse the already-open main connection when there is one: a
        # second SCardConnect fails while it holds the reader.  Its
        # ATR/protocol are also passed as a fallback for the card facts.
        connection = self._contact.connection
        card_atr = None
        atr_text = self._contact.get_atr()
        if atr_text:
            try:
                card_atr = bytes.fromhex(atr_text.replace(" ", ""))
            except ValueError:
                card_atr = None
        card_protocol = self._contact.get_protocol()
        try:
            data = _fetch_atr_settings(
                reader_name, connection=connection,
                card_atr=card_atr, card_protocol=card_protocol,
            )
        except Exception as exc:  # factory-level failure guard
            data = {"atr_info": f"Unavailable ({exc})", "protocol": f"Unavailable ({exc})"}
        self._atr_params_ready.emit(data)

    def _set_atr_controls(self, settings: dict) -> None:
        """Fill the editable controls from a settings/read dict (no I/O)."""
        protocol = str(settings.get("protocol") or "").replace("=", "")
        if protocol in ("T0", "T1"):
            self._atr_protocol_combo.setCurrentText(protocol)
        if settings.get("reader_mode_value") is not None:
            index = self._atr_mode_combo.findData(int(settings["reader_mode_value"]))
            if index >= 0:
                self._atr_mode_combo.setCurrentIndex(index)
        if settings.get("voltage_mask") is not None:
            mask = int(settings["voltage_mask"])
            for bit, check in self._atr_voltage_checks.items():
                check.setChecked(bool(mask & bit))
        if settings.get("clock_divisor") is not None:
            index = self._atr_clock_combo.findData(int(settings["clock_divisor"]))
            if index >= 0:
                self._atr_clock_combo.setCurrentIndex(index)
        if settings.get("etu") is not None:
            self._atr_etu_spin.setValue(max(1, int(settings["etu"])))
        self._update_baud_preview()

    def _keep_current_settings(self, partial: dict) -> None:
        """Persist the latest known current settings (merge + save)."""
        current = {
            k: partial[k]
            for k in ("reader_mode_value", "voltage_mask", "clock_divisor", "etu", "protocol")
            if partial.get(k) is not None
        }
        if not current:
            return
        try:
            kept = load_kept_settings().get("current") or {}
            kept.update(current)
            save_kept_settings(kept)
        except Exception:
            pass  # persistence must never break the popup

    def _restore_atr_defaults(self) -> None:
        self._set_atr_controls(dict(DEFAULT_SETTINGS))
        self._atr_status.setText(
            "Factory defaults loaded into controls (ISO, all voltages, "
            "4.8 MHz, ETU 372) — press Apply to Reader to write them."
        )

    def _fill_atr_parameters(self, data: dict) -> None:
        for key in ("atr_info", "supported_protocol"):
            if key in self._atr_readouts and data.get(key):
                field = self._atr_readouts[key]
                field.setText(str(data[key]))
                field.setToolTip(str(data[key]))
                field.setCursorPosition(0)
        protocol_text = str(data.get("protocol") or "").replace("=", "")
        if protocol_text in ("T0", "T1"):
            self._atr_protocol_combo.setCurrentText(protocol_text)
            self._atr_protocol_combo.setPlaceholderText("")
        elif protocol_text:
            # Shared/unknown negotiation (e.g. "T0 / T1"): show it as a
            # placeholder instead of guessing one protocol as current.
            self._atr_protocol_combo.setCurrentIndex(-1)
            self._atr_protocol_combo.setPlaceholderText(protocol_text)
        self._set_atr_controls(data)
        # Snapshot actual reader values: the baseline for changed-only
        # applies and rollback; also kept persistently by the software.
        # Protocol is snapshotted only when exactly T0/T1 is known, so
        # an unchanged Apply never spuriously renegotiates the card.
        self._atr_snapshot = {
            k: data[k]
            for k in ("reader_mode_value", "voltage_mask", "clock_divisor", "etu")
            if data.get(k) is not None
        }
        if protocol_text in ("T0", "T1"):
            self._atr_snapshot["protocol"] = protocol_text
        self._keep_current_settings(self._atr_snapshot)
        failed = str(data.get("atr_info", "")).startswith("Unavailable") or str(
            data.get("voltage", "")
        ).startswith("Unavailable")
        if failed:
            self._atr_status.setText(
                "Could not read parameters from the reader — see fields. "
                "You can still set values and press Apply, or load a saved file."
            )
            self.log_message.emit(
                "WARN", "ATR parameters could not be read (see popup)."
            )
        else:
            self._atr_status.setText("Parameters read from reader.")

    def _apply_atr_from_dialog(self) -> None:
        settings = self._current_atr_settings()
        if settings["voltage_mask"] == 0:
            self._atr_status.setText("Apply failed: enable at least one voltage class (5V/3V/1.8V).")
            return
        # Write only what changed vs the last actual read (snapshot);
        # the snapshot also enables rollback if a write fails midway.
        if self._atr_snapshot:
            changed = {
                k: v
                for k, v in settings.items()
                if k in ("reader_mode_value", "voltage_mask", "clock_divisor", "etu", "protocol")
                and v is not None
                and self._atr_snapshot.get(k) != v
            }
            if not changed:
                self._atr_status.setText(
                    "No changes to apply — controls already match the reader."
                )
                return
        else:
            changed = {
                k: settings[k]
                for k in ("reader_mode_value", "voltage_mask", "clock_divisor", "etu", "protocol")
                if settings.get(k) is not None
            }
        self._atr_status.setText("Applying changed parameters to reader…")
        reader_name = self._contact.reader_name or None
        threading.Thread(
            target=self._apply_atr_thread,
            args=(changed, reader_name, dict(self._atr_snapshot), self._contact.connection, self._contact.reconnect_protocol),
            daemon=True,
        ).start()

    def _apply_atr_thread(self, settings: dict, reader_name: str | None, snapshot: dict | None = None, connection=None, protocol_reconnect=None) -> None:
        try:
            errors = _apply_atr_settings(settings, reader_name, snapshot=snapshot, connection=connection, protocol_reconnect=protocol_reconnect)
        except Exception as exc:  # factory-level failure guard
            errors = {"connect": str(exc)}
        self._atr_apply_done.emit(errors)

    def _on_atr_applied(self, errors: dict) -> None:
        if errors:
            detail = "; ".join(f"{k}: {v}" for k, v in errors.items())
            self._atr_status.setText(f"Apply failed — {detail}")
            self.log_message.emit("ERROR", f"ATR parameter apply failed: {detail}")
        else:
            self.log_message.emit("OK", "ATR parameters applied to reader.")
        # Always read back: shows verified actuals (and the rollback, if any).
        self._start_atr_read()

    def _save_atr_parameters(self) -> None:
        settings = self._current_atr_settings()
        data = {
            "format": "atr-parameters",
            "version": 1,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "reader_name": self._contact.reader_name,
            "atr_info": self._atr_readouts["atr_info"].text(),
            "supported_protocol": self._atr_readouts["supported_protocol"].text(),
            **settings,
        }
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save ATR Parameters",
            "atr_parameters.json",
            "Parameter Files (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
        except OSError as exc:
            self._atr_status.setText(f"Save failed: {exc}")
            self.log_message.emit("ERROR", f"ATR parameters could not be saved: {exc}")
            return
        self._atr_status.setText(f"Saved parameters to {path}")
        self._keep_current_settings(settings)
        self.log_message.emit("OK", f"ATR parameters saved to {path}")

    def _load_atr_parameters(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load ATR Parameters", "", "Parameter Files (*.json);;All Files (*)"
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict) or data.get("format") != "atr-parameters":
                raise ValueError("not an ATR parameters file")
        except (OSError, ValueError) as exc:
            self._atr_status.setText(f"Load failed: {exc}")
            self.log_message.emit("ERROR", f"ATR parameters could not be loaded: {exc}")
            return
        # Fill controls only; nothing is written to the reader until Apply.
        # Guard malformed values in the file (wrong types must not crash).
        try:
            self._set_atr_controls(data)
        except (TypeError, ValueError) as exc:
            self._atr_status.setText(f"Load failed: invalid parameter values ({exc})")
            self.log_message.emit("ERROR", f"ATR parameters could not be loaded: {exc}")
            return
        if data.get("atr_info"):
            self._atr_readouts["atr_info"].setText(str(data["atr_info"]))
            self._atr_readouts["atr_info"].setToolTip(str(data["atr_info"]))
        if data.get("supported_protocol"):
            field = self._atr_readouts["supported_protocol"]
            field.setText(str(data["supported_protocol"]))
            field.setToolTip(str(data["supported_protocol"]))
        self._update_baud_preview()
        self._atr_status.setText(
            "Parameters loaded from file — press Apply to Reader to write them."
        )
        self.log_message.emit("INFO", f"ATR parameters loaded from {path}")

    # ── NFC parameters popup (PARAMETER button, RRHFOEM04 library) ────────
    def _show_nfc_parameters(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("NFC Parameters")
        dlg.resize(680, 620)
        dlg.setMinimumSize(600, 440)
        dlg.setStyleSheet(
            "QDialog, QScrollArea, QWidget { background: #eff6ff; }"
            "QLabel { color: #000000; font-weight: bold; }"
            "QLabel[class=\"PanelTitle\"] { color: #1d4ed8; font-size: 13px; font-weight: 800; letter-spacing: 1px; padding-top: 4px; }"
            "QLineEdit, QComboBox, QSpinBox { background: #ffffff; color: #000000; border: 1px solid #93c5fd; border-radius: 6px; padding: 4px 8px; }"
            "QLineEdit[readOnly=\"true\"] { background: #dbeafe; color: #1e3a8a; }"
            "QPushButton { background: #2563eb; color: #ffffff; border: 1px solid #1d4ed8; border-radius: 6px; padding: 6px 14px; font-weight: 700; }"
            "QPushButton:hover { background: #1d4ed8; }"
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        scroll.setWidget(content)

        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        title = QLabel("NFC PARAMETERS")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        # Card fact readout (read-only).
        card_form = QFormLayout()
        card_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._nfc_readouts: dict[str, QLineEdit] = {}
        info_field = QLineEdit("Reading…")
        set_class(info_field, "DeviceInput")
        info_field.setReadOnly(True)
        info_field.setCursorPosition(0)
        self._nfc_readouts["reader_info"] = info_field
        card_form.addRow("NFC READER INFO:", info_field)
        layout.addLayout(card_form)

        # Editable reader settings.
        settings_title = QLabel("READER PARAMETERS")
        set_class(settings_title, "PanelTitle")
        layout.addWidget(settings_title)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self._nfc_rf_combo = QComboBox()
        set_class(self._nfc_rf_combo, "DeviceInput")
        self._nfc_rf_combo.addItem("100 mW", 1)
        self._nfc_rf_combo.addItem("200 mW", 2)
        form.addRow("RF Power:", self._nfc_rf_combo)

        auto_row = QHBoxLayout()
        self._nfc_auto_15693 = QCheckBox("ISO 15693 Auto-Inventory")
        self._nfc_auto_14443 = QCheckBox("ISO 14443A Auto-Inventory")
        self._nfc_auto_15693.toggled.connect(
            lambda checked: self.nfc_auto_inventory_changed.emit(
                f"ISO 15693 Auto-Inventory {'ENABLED' if checked else 'DISABLED'}"
            )
        )
        self._nfc_auto_14443.toggled.connect(
            lambda checked: self.nfc_auto_inventory_changed.emit(
                f"ISO 14443A Auto-Inventory {'ENABLED' if checked else 'DISABLED'}"
            )
        )
        auto_row.addWidget(self._nfc_auto_15693)
        auto_row.addWidget(self._nfc_auto_14443)
        auto_row.addStretch(1)
        form.addRow("Auto-Inventory:", auto_row)

        self._nfc_auto_status_field = QLineEdit("Reading…")
        set_class(self._nfc_auto_status_field, "DeviceInput")
        self._nfc_auto_status_field.setReadOnly(True)
        form.addRow("Auto-Inventory Status:", self._nfc_auto_status_field)

        relay_row = QHBoxLayout()
        self._nfc_relay1 = QCheckBox("Relay 1 ON")
        self._nfc_relay2 = QCheckBox("Relay 2 ON")
        self._nfc_relay_auto_off = QSpinBox()
        set_class(self._nfc_relay_auto_off, "DeviceInput")
        self._nfc_relay_auto_off.setRange(0, 255)
        self._nfc_relay_auto_off.setValue(0)
        self._nfc_relay_auto_off.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._nfc_relay_auto_off.setToolTip("Relay auto-off timer (units, 0-255)")
        relay_row.addWidget(self._nfc_relay1)
        relay_row.addWidget(self._nfc_relay2)
        relay_row.addWidget(QLabel("Auto-Off:"))
        relay_row.addWidget(self._nfc_relay_auto_off)
        relay_row.addStretch(1)
        form.addRow("Relays:", relay_row)
        layout.addLayout(form)

        # Network settings (read-only reader identity; not editable here).
        net_title = QLabel("NETWORK SETTINGS")
        set_class(net_title, "PanelTitle")
        layout.addWidget(net_title)

        net_form = QFormLayout()
        net_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._nfc_net_fields: dict[str, QLineEdit] = {}
        for key, caption in (
            ("ip", "IP Address:"),
            ("subnet_mask", "Subnet Mask:"),
            ("gateway", "Gateway:"),
            ("primary_dns", "Primary DNS:"),
            ("secondary_dns", "Secondary DNS:"),
            ("server_ip", "Server IP:"),
            ("mac_address", "MAC Address:"),
            ("client_port", "Client Port:"),
            ("server_port", "Server Port:"),
        ):
            field = QLineEdit("Reading…")
            set_class(field, "DeviceInput")
            field.setReadOnly(True)
            field.setCursorPosition(0)
            self._nfc_net_fields[key] = field
            net_form.addRow(caption, field)
        layout.addLayout(net_form)

        self._nfc_status = QLabel("Reading parameters from reader…")
        set_class(self._nfc_status, "Hint")
        self._nfc_status.setWordWrap(True)
        layout.addWidget(self._nfc_status)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        read_btn = button("Read from Reader", "ToolButton")
        read_btn.clicked.connect(lambda: self._start_nfc_read())
        apply_btn = button("Apply to Reader", "ToolButton")
        apply_btn.setProperty("tone", "start")
        apply_btn.clicked.connect(self._apply_nfc_from_dialog)
        beep_btn = button("Beep Test", "ToolButton")
        beep_btn.clicked.connect(self._beep_nfc_from_dialog)
        close_btn = button("Close", "ToolButton")
        close_btn.clicked.connect(dlg.accept)
        for widget in (read_btn, apply_btn, beep_btn):
            btn_row.addWidget(widget)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        layout.addStretch(1)

        self._nfc_dialog = dlg
        self._nfc_snapshot = {}
        # Open centred on the main window, not at the top of the screen.
        window_geo = self.window().geometry()
        dlg.move(window_geo.center() - dlg.rect().center())
        self._start_nfc_read()
        try:
            dlg.exec()
        finally:
            self._nfc_dialog = None

    def _current_nfc_settings(self) -> dict:
        # Only the editable settings; network fields are read-only display.
        return {
            "rf_power": int(self._nfc_rf_combo.currentData()),
            "auto_15693": self._nfc_auto_15693.isChecked(),
            "auto_14443": self._nfc_auto_14443.isChecked(),
            "relay1": self._nfc_relay1.isChecked(),
            "relay2": self._nfc_relay2.isChecked(),
            "relay_auto_off": int(self._nfc_relay_auto_off.value()),
        }

    def _set_nfc_controls(self, settings: dict) -> None:
        if settings.get("rf_power") is not None:
            index = self._nfc_rf_combo.findData(int(settings["rf_power"]))
            if index >= 0:
                self._nfc_rf_combo.setCurrentIndex(index)
        # Only real booleans may tick the boxes (never "Unavailable" text).
        if isinstance(settings.get("auto_15693"), bool):
            self._nfc_auto_15693.setChecked(settings["auto_15693"])
        if isinstance(settings.get("auto_14443"), bool):
            self._nfc_auto_14443.setChecked(settings["auto_14443"])
        for key, field in getattr(self, "_nfc_net_fields", {}).items():
            value = settings.get(key)
            if value is None:
                continue
            field.setText(str(value))
            field.setToolTip(str(value))
            field.setCursorPosition(0)

    def _start_nfc_read(self) -> None:
        self._nfc_status.setText("Reading parameters from reader…")
        threading.Thread(target=self._read_nfc_thread, daemon=True).start()

    def _read_nfc_thread(self) -> None:
        try:
            data = _fetch_nfc_parameters(self._nfc.client)
        except Exception as exc:  # failure guard
            data = {"reader_info": f"Unavailable ({exc})"}
        self._nfc_params_ready.emit(data)

    def _fill_nfc_parameters(self, data: dict) -> None:
        for key, field in self._nfc_readouts.items():
            if data.get(key):
                field.setText(str(data[key]))
                field.setToolTip(str(data[key]))
                field.setCursorPosition(0)
        if data.get("auto_status"):
            self._nfc_auto_status_field.setText(str(data["auto_status"]))
            self._nfc_auto_status_field.setToolTip(
                str(data.get("auto_status_raw") or data["auto_status"])
            )
        self._set_nfc_controls(data)
        # Snapshot of the editable settings only (network is read-only).
        # Relay state cannot be read back (the library has no relay
        # getter), so snapshot the relay controls as shown: untouched
        # relays are then not rewritten on Apply, while a toggle the
        # operator actually moves is written.
        self._nfc_snapshot = {
            k: data[k]
            for k in ("rf_power", "auto_15693", "auto_14443")
            if data.get(k) is not None
        }
        current = self._current_nfc_settings()
        for key in ("relay1", "relay2", "relay_auto_off"):
            self._nfc_snapshot[key] = current[key]
        failed = str(data.get("reader_info", "")).startswith("Unavailable") or str(
            data.get("ip", "")
        ).startswith("Unavailable")
        if failed:
            self._nfc_status.setText(
                "Could not read parameters from the reader — see fields. "
                "Connect the NFC reader and press Read from Reader."
            )
            self.log_message.emit(
                "WARN", "NFC parameters could not be read (see popup)."
            )
        else:
            self._nfc_status.setText("Parameters read from reader.")

    def _apply_nfc_from_dialog(self) -> None:
        settings = self._current_nfc_settings()
        # Only keys with a known snapshot baseline can be "changed";
        # a failed read must not turn control defaults into writes.
        changed = {
            k: v for k, v in settings.items()
            if k in self._nfc_snapshot and self._nfc_snapshot[k] != v
        }
        if not changed:
            self._nfc_status.setText("No changes to apply — controls already match the reader.")
            return
        self._nfc_status.setText("Applying parameters to reader…")
        threading.Thread(
            target=self._apply_nfc_thread,
            args=(changed, self._nfc.client),
            daemon=True,
        ).start()

    def _apply_nfc_thread(self, settings: dict, client) -> None:
        try:
            errors = _apply_nfc_settings(settings, client)
        except Exception as exc:  # failure guard
            errors = {"connect": str(exc)}
        self._nfc_apply_done.emit(errors)

    def _on_nfc_applied(self, errors: dict) -> None:
        if errors:
            detail = "; ".join(f"{k}: {v}" for k, v in errors.items())
            self._nfc_status.setText(f"Apply failed — {detail}")
            self.log_message.emit("ERROR", f"NFC parameter apply failed: {detail}")
            self._start_nfc_read()  # show verified actuals
            return
        self.log_message.emit("OK", "NFC parameters applied to reader.")
        self._start_nfc_read()  # read back actual values to verify

    def _beep_nfc_from_dialog(self) -> None:
        self._nfc_status.setText("Beeping reader…")
        threading.Thread(target=self._beep_nfc_thread, daemon=True).start()

    def _beep_nfc_thread(self) -> None:
        self._nfc_beep_done.emit(bool(self._nfc.beep()))

    def _on_nfc_beep_done(self, ok: bool) -> None:
        if ok:
            self._nfc_status.setText("Beep OK — buzzer sounded.")
            self.log_message.emit("OK", "NFC beep test OK.")
        else:
            detail = self._nfc.io_error or "no response"
            self._nfc_status.setText(f"Beep failed — {detail}")
            self.log_message.emit("ERROR", f"NFC beep test failed: {detail}")

    def _refresh_readers(self) -> None:
        """Enumerate PC/SC readers off the GUI thread (it can stall)."""
        if self._refreshing_readers:
            return
        self._refreshing_readers = True

        def task() -> None:
            self._readers_ready.emit(ContactReader.list_readers())

        threading.Thread(target=task, daemon=True).start()

    def _apply_readers(self, names: list[str]) -> None:
        self._refreshing_readers = False
        self._reader_field.setText(names[0] if names else "Auto-detecting reader...")

    def _on_contact_status(self, name: str, status: str, detail: str) -> None:
        """Keep the field in step with a self-connected reader."""
        if status != STATUS_CONNECTED:
            return
        reader = self._contact.reader_name
        if reader:
            self._reader_field.setText(reader)

    def selected_contact_reader(self, readers: list[str]) -> str:
        """Pick the reader AutoConnector should attach to."""
        current = self._reader_field.text().strip()
        return current if current in readers else readers[0]

    def set_modes_enabled(self, enabled: bool) -> None:
        """Enable or disable all working-mode buttons (disabled while machine is RUNNING)."""
        for btn in self._mode_buttons.values():
            btn.setEnabled(enabled)

    def _on_mode_changed(self, mode: str) -> None:
        btn = self._mode_buttons.get(mode)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def connect_all(self) -> None:
        """Connect every device with the values currently in the fields."""
        for card in self._cards:
            if card.device.status not in (STATUS_CONNECTED, STATUS_WAITING):
                card.request_connect()

    def disconnect_all(self) -> None:
        for card in self._cards:
            card.device.disconnect()
