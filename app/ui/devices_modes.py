"""Devices & Modes page: device cards, connect controls and working modes."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

import threading

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import (
    QButtonGroup,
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..atr_parameters import read_atr_parameters as _fetch_atr_parameters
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
    """Popup dialog showing recorded PLC, Contact Reader, and NFC Reader errors."""

    def __init__(
        self,
        plc_errors: list[str],
        contact_errors: list[str] | None = None,
        nfc_errors: list[str] | None = None,
        parent: QWidget | None = None,
        flip_cb: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("PLC Error")
        self.resize(360, 260)
        self._plc_errors = list(plc_errors)
        self._on_right = False
        self._flip_cb = flip_cb

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QLabel("PLC ERROR")
        header.setStyleSheet("color: #d92d20; font-size: 13px; font-weight: bold;")
        layout.addWidget(header)

        box_style = (
            "font-family: Consolas; font-size: 12px; color: #475467;"
            "background: #f2f4f7; border: 1px solid #d0d5dd; border-radius: 4px; padding: 6px;"
        )

        self._text = QTextEdit()
        self._text.setReadOnly(True)
        self._text.setStyleSheet(box_style)
        self._text.setPlainText(
            "\n".join(self._plc_errors) if self._plc_errors else "No PLC errors recorded."
        )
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
    ) -> None:
        super().__init__("DeviceCard", parent)
        self.device = device
        self.inputs: dict[str, QWidget] = {}
        self._connect_cb = connect_cb
        self._footer = footer
        self.setMinimumHeight(150)
        self._build(fields)
        device.status_changed.connect(self._on_status)
        self._on_status(device.NAME, device.status, device.detail)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self, fields: list[tuple[str, QWidget]]) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        title = QLabel(self.device.NAME)
        set_class(title, "DeviceTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        layout.addStretch(1)

        field_row = QHBoxLayout()
        field_row.setSpacing(16)
        field_row.addStretch(1)
        for caption, widget in fields:
            self.inputs[caption] = widget
            field_row.addWidget(FieldColumn(caption, widget))
        field_row.addStretch(1)
        layout.addLayout(field_row)

        self._status = StatusLabel()
        layout.addWidget(self._status)

        self._detail = DetailLabel()
        layout.addWidget(self._detail)

        self._connect_btn = button("CONNECT", "ConnectButton")
        self._connect_btn.setCheckable(True)
        self._connect_btn.clicked.connect(self._toggle)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(self._connect_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        if self._footer is not None:
            footer_row = QHBoxLayout()
            footer_row.addStretch(1)
            footer_row.addWidget(self._footer)
            layout.addLayout(footer_row)

        layout.addStretch(1)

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


class DevicesModesPage(QWidget):
    """The first window: four device cards + the working-mode selector."""

    log_message = pyqtSignal(str, str)  # level, message
    _readers_ready = pyqtSignal(list)   # PC/SC reader names, from a worker
    _atr_params_ready = pyqtSignal(dict)  # ATR parameter strings, from a worker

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
        self._atr_dialog: QDialog | None = None
        self._readers_ready.connect(self._apply_readers)
        self._atr_params_ready.connect(self._fill_atr_parameters)
        self._build()
        self._contact.status_changed.connect(self._on_contact_status)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        # Scrollable so the page never clips on a short panel (1366x768 is the
        # smallest screen this runs on); scrollbars appear only when needed.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        scroll.setWidget(container)
        outer.addWidget(scroll)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        # ── DEVICES ──────────────────────────────────────────────────────
        layout.addWidget(SectionLabel("DEVICES"))

        grid = QGridLayout()
        grid.setSpacing(8)

        port_validator = QIntValidator(1, 65535, self)

        plc_ip = _input(PLC_DEFAULT_IP)
        plc_ip.setMinimumWidth(170)
        plc_ip.setToolTip("Keyence KV PLC · Host Link over TCP (port 8501)")
        plc_card = DeviceCard(self._plc, [("IP ADDRESS", plc_ip)], self._connect_plc)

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
        )

        self._reader_field = _input("Auto-detecting reader...", read_only=True)
        self._reader_field.setMinimumWidth(240)
        self._reader_field.setToolTip("PC/SC contact reader attached to this PC")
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
        )
        self._refresh_readers()

        nfc_ip = _input("192.168.1.200")
        nfc_ip.setMinimumWidth(170)
        nfc_port = _input("9090", port_validator)
        nfc_port.setMinimumWidth(120)
        nfc_card = DeviceCard(
            self._nfc,
            [("IP ADDRESS", nfc_ip), ("PORT NUMBER", nfc_port)],
            self._connect_nfc,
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
        modes_box.setMaximumHeight(84)
        modes_layout = QHBoxLayout(modes_box)
        modes_layout.setContentsMargins(10, 8, 10, 8)
        modes_layout.setSpacing(8)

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
    def _show_atr_parameters(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("ATR Parameters")
        dlg.resize(520, 280)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        title = QLabel("ATR PARAMETERS")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        form = QFormLayout()
        self._atr_value_labels = {}
        for key, caption in (
            ("atr_info", "ATR Info:"),
            ("protocol", "ATR Current Protocol:"),
            ("voltage", "ATR Current Voltage Level:"),
            ("frequency", "ATR Current Frequency:"),
            ("baud", "ATR Baud Speed:"),
        ):
            value = QLabel("Reading…")
            set_class(value, "DetailLabel")
            value.setWordWrap(True)
            value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self._atr_value_labels[key] = value
            form.addRow(caption, value)
        layout.addLayout(form)
        layout.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = button("Close", "ToolButton")
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._atr_dialog = dlg
        reader_name = self._contact.reader_name or None
        threading.Thread(
            target=self._read_atr_parameters_thread, args=(reader_name,), daemon=True
        ).start()
        try:
            dlg.exec()
        finally:
            self._atr_dialog = None
            self._atr_value_labels = {}

    def _read_atr_parameters_thread(self, reader_name: str | None) -> None:
        try:
            data = _fetch_atr_parameters(reader_name)
        except Exception as exc:  # factory-level failure guard
            data = {key: f"Unavailable ({exc})" for key in self._atr_value_labels}
        self._atr_params_ready.emit(data)

    def _fill_atr_parameters(self, data: dict) -> None:
        for key, label in self._atr_value_labels.items():
            if key in data:
                label.setText(str(data[key]))
        if self._atr_value_labels:
            unavailable = all(
                str(data.get(k, "")).startswith("Unavailable")
                for k in self._atr_value_labels
            )
            if unavailable:
                self.log_message.emit(
                    "WARN", "ATR parameters could not be read (see popup)."
                )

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
