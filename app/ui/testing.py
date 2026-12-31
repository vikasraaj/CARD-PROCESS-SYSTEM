"""Devices Testing page.

A dedicated testing module, in the spirit of the Card Perso System testing
page: it exercises the devices independently of the production pipeline.

- Module selector (contact reader, NFC reader, laser controller, PLC).
- START TEST runs one exchange per selected module every second and shows
  every exchange (command / response / status) in a live log table.
- The laser print test sends an operator-supplied value straight to the
  connected laser; it is manual only and never runs automatically.
- RESET LOG clears the table.

The page only talks to the device objects through their public methods, so
it stays independent of how each driver works.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import threading
import time

from PyQt6.QtCore import QSettings, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import ezcad
from ..apdu import APDUScript, APDUScriptRunner
from ..devices import (
    STATUS_CONNECTED,
    ContactReader,
    Device,
    LaserController,
    NfcReader,
    PlcController,
)
from ..theme import PALETTE, set_class, set_status
from .widgets import Card, SectionLabel, button

DEFAULT_PLC_DEVICE = "DM100"
DEFAULT_LASER_VALUE = "TEST12345"

#: Module checkbox label -> device it tests.
MODULES = (
    ("CONTACT READER", ContactReader),
    ("NFC READER", NfcReader),
    ("LASER CONTROLLER", LaserController),
    ("PLC CONTROLLER", PlcController),
)


class TestingPage(QWidget):
    """Device testing console (never touches the production pipeline)."""

    log_message = pyqtSignal(str, str)          # level, message (to ERRORS)
    ezd_selected = pyqtSignal(str)            # .ezd file path
    _row = pyqtSignal(str, str, str, str, str)  # time, device, command, response, status
    _cycle_done = pyqtSignal()
    _laser_result_ready = pyqtSignal(bool, str, str)  # ok, value, detail

    COLUMNS = ("#", "TIME", "DEVICE", "COMMAND", "RESPONSE", "STATUS")

    def __init__(
        self,
        plc: PlcController,
        laser: LaserController,
        nfc: NfcReader,
        contact: ContactReader,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._devices: dict[str, Device] = {
            "PLC CONTROLLER": plc,
            "LASER CONTROLLER": laser,
            "NFC READER": nfc,
            "CONTACT READER": contact,
        }
        self._running = False
        self._busy = False
        self._laser_sending = False
        self._rows = 0
        self._ok = 0
        self._errors = 0
        self._apdu_script: APDUScript | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        self._row.connect(self._append_row)
        self._cycle_done.connect(self._on_cycle_done)
        self._laser_result_ready.connect(self._on_laser_result)
        self._build()
        saved_ezd = QSettings("Techware", "CardProcessSystem").value("last_ezd_path", "")
        if isinstance(saved_ezd, str) and saved_ezd and os.path.isfile(saved_ezd):
            self.set_ezd_path(saved_ezd)

    # ══════════════════════════════════════════════════════════════════════
    # Build
    # ══════════════════════════════════════════════════════════════════════
    def _build(self) -> None:
        self.setStyleSheet(
            "QWidget, QScrollArea { background: #eef6ff; }"
            "Card { background: #e0f2fe; border: 2px solid #38bdf8; border-radius: 14px; }"
            "QLabel { color: #000000; font-weight: bold; background: transparent; }"
            "QLabel[class=\"SectionLabel\"], QLabel[class=\"PanelTitle\"] { color: #000000; font-weight: 800; background: transparent; }"
            "QCheckBox { color: #000000; font-weight: bold; background: transparent; }"
            "QLineEdit { background: #ffffff; color: #000000; border: 1.5px solid #3b82f6; border-radius: 10px; padding: 4px 8px; font-weight: 600; }"
            "QTextEdit, QPlainTextEdit { background: #fef9c3; color: #000000; border: 2px solid #eab308; border-radius: 12px; padding: 6px; font-family: Consolas, monospace; font-size: 14px; font-weight: 600; }"
            "QPushButton { background: #bae6fd; color: #0c4a6e; border: 1.5px solid #0284c7; border-radius: 10px; font-weight: bold; padding: 5px 12px; }"
            "QPushButton[class=\"LogIconBtn\"] { background: #ffffff; color: #0c4a6e; border: 1.5px solid #0284c7; border-radius: 5px; padding: 0px; }"
            "QPushButton:hover { background: #7dd3fc; }"
            "QPushButton:disabled { background: #e9d5ff; color: #6b21a8; border-color: #c084fc; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        scroll.setWidget(container)
        outer.addWidget(scroll)

        root = QVBoxLayout(container)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        # ── Upper row: EzCad Control + Laser Print Test ──────────────────
        upper = QHBoxLayout()
        upper.setSpacing(8)
        upper.addWidget(self._build_ezecad_panel(), stretch=1)
        upper.addWidget(self._build_laser_panel(), stretch=1)
        root.addLayout(upper)

        # ── Lower row: Contact Reader (left) + NFC Reader (right) ────────
        readers = QHBoxLayout()
        readers.setSpacing(12)
        contact_wrap = QWidget()
        contact_wrap.setMinimumWidth(0)
        contact_wrap.setLayout(self._build_contact_column())
        nfc_wrap = QWidget()
        nfc_wrap.setMinimumWidth(0)
        nfc_wrap.setLayout(self._build_nfc_column())
        readers.addWidget(contact_wrap, stretch=1)
        readers.addWidget(nfc_wrap, stretch=1)
        root.addLayout(readers, stretch=1)

    def _build_ezecad_panel(self) -> QFrame:
        panel = Card("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("EZECAD CONTROL")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        file_row = QHBoxLayout()
        file_row.setSpacing(6)
        self._ezd_field = QLineEdit()
        self._ezd_field.setReadOnly(True)
        self._ezd_field.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._ezd_field.setPlaceholderText("No .ezd file selected")
        set_class(self._ezd_field, "DeviceInput")
        file_row.addWidget(self._ezd_field, stretch=1)

        browse_btn = button("BROWSE", "RefreshButton")
        browse_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        browse_btn.clicked.connect(self._browse_ezd)
        file_row.addWidget(browse_btn)
        layout.addLayout(file_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._open_ezd_btn = button("OPEN TO EZECAD", "RefreshButton")
        self._open_ezd_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        self._open_ezd_btn.setEnabled(False)
        self._open_ezd_btn.clicked.connect(self._open_in_ezecad)
        btn_row.addWidget(self._open_ezd_btn)

        self._send_data_btn = button("SEND TO TEST DATA", "RefreshButton")
        self._send_data_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        self._send_data_btn.setEnabled(False)
        self._send_data_btn.clicked.connect(self._send_test_data)
        btn_row.addWidget(self._send_data_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addStretch(1)
        return panel

    def _browse_ezd(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select EzCad File", "", "EzCad Files (*.ezd);;All Files (*)"
        )
        if path:
            self.set_ezd_path(path)
            self.ezd_selected.emit(path)

    def set_ezd_path(self, path: str) -> None:
        if path:
            self._ezd_field.setText(path)
            self._open_ezd_btn.setEnabled(True)
            self._send_data_btn.setEnabled(True)
            self._laser_send.setEnabled(True)
            QSettings("Techware", "CardProcessSystem").setValue("last_ezd_path", path)

    def _open_in_ezecad(self) -> None:
        path = self._ezd_field.text().strip()
        if not path or not os.path.isfile(path):
            self.log_message.emit("ERROR", "No valid .ezd file selected.")
            return
        settings = QSettings("Techware", "CardProcessSystem")
        exe = ezcad.find_ezcad_exe(settings.value("last_ezcad_exe", ""))
        if not exe:
            # No known EZCAD executable: let Windows' .ezd association try,
            # then ask the operator where EzCad2.exe is.
            try:
                os.startfile(path)
                self.log_message.emit("INFO", f"Opened in EzCad: {path}")
                return
            except OSError:
                pass
            exe, _ = QFileDialog.getOpenFileName(
                self, "Select EzCad Executable", "", "Executable (*.exe);;All Files (*)"
            )
            if not exe:
                self.log_message.emit("ERROR", "EzCad executable was not selected.")
                return
        try:
            # cwd must be the EZCAD folder: it loads its DLLs/config from there.
            subprocess.Popen([exe, path], cwd=os.path.dirname(exe))
            settings.setValue("last_ezcad_exe", exe)
            self.log_message.emit("INFO", f"Opened in EzCad: {path}")
        except OSError as exc:
            self.log_message.emit("ERROR", f"Failed to open EzCad: {exc}")

    def _build_contact_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(SectionLabel("CONTACT READER"))

        script_row = QHBoxLayout()
        script_row.setSpacing(6)
        lbl = QLabel("ATR TEST SCRIPT")
        set_class(lbl, "FieldLabel")
        script_row.addWidget(lbl)

        self._script_field = QLineEdit()
        self._script_field.setReadOnly(True)
        self._script_field.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._script_field.setPlaceholderText("No APDU script — ATR only")
        set_class(self._script_field, "DeviceInput")
        script_row.addWidget(self._script_field, stretch=1)

        load_btn = button("LOAD SCRIPT", "RefreshButton")
        load_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        load_btn.clicked.connect(self._load_script)
        script_row.addWidget(load_btn)
        col.addLayout(script_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        ctrl_row.addWidget(SectionLabel("EXCHANGE LOG"))

        for label, handler in (
            ("ATR INFO", self._test_contact_info),
            ("ATR SCAN", self._test_contact),
            ("ATR TEST", self._atr_test_action),
        ):
            btn = button(label, "RefreshButton")
            btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
            btn.clicked.connect(handler)
            ctrl_row.addWidget(btn)

        clear_btn = button("CLEAR", "RefreshButton")
        clear_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        clear_btn.clicked.connect(self._clear_contact_log)
        ctrl_row.addWidget(clear_btn)
        ctrl_row.addStretch(1)

        c_save_btn = QPushButton("💾")
        set_class(c_save_btn, "LogIconBtn")
        c_save_btn.setFixedSize(32, 32)
        c_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        c_save_btn.setToolTip("Save logs")
        c_save_btn.clicked.connect(lambda: self._save_log_text(self._contact_log, "contact_reader_logs.txt"))
        ctrl_row.addWidget(c_save_btn)

        c_copy_btn = QPushButton("📋")
        set_class(c_copy_btn, "LogIconBtn")
        c_copy_btn.setFixedSize(32, 32)
        c_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        c_copy_btn.setToolTip("Copy logs")
        c_copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._contact_log.toPlainText()))
        ctrl_row.addWidget(c_copy_btn)
        col.addLayout(ctrl_row)

        contact_frame, self._contact_log = self._make_log_box(
            "contact reader logs", "contact_reader_logs.txt"
        )
        col.addWidget(contact_frame, stretch=1)
        return col

    def _build_nfc_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(SectionLabel("NFC READER"))

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        lbl = QLabel("QUICK TEST")
        set_class(lbl, "FieldLabel")
        quick_row.addWidget(lbl)

        for label, handler in (
            ("NFC INFO", self._test_nfc_info),
            ("NFC BEEP", self._test_nfc_beep),
            ("NFC SCAN", self._test_nfc),
        ):
            btn = button(label, "RefreshButton")
            btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
            btn.clicked.connect(handler)
            quick_row.addWidget(btn)

        clear_btn = button("CLEAR", "RefreshButton")
        clear_btn.setStyleSheet("padding: 8px 16px; border: 1.5px solid #1d2939; color: #000000;")
        clear_btn.clicked.connect(lambda: self._nfc_log.clear())
        quick_row.addWidget(clear_btn)
        quick_row.addStretch(1)
        col.addLayout(quick_row)

        nfc_log_hdr = QWidget()
        nfc_log_hdr.setFixedHeight(42)
        nfc_log_hdr_layout = QHBoxLayout(nfc_log_hdr)
        nfc_log_hdr_layout.setContentsMargins(0, 0, 0, 0)
        nfc_log_hdr_layout.addWidget(SectionLabel("EXCHANGE LOG"))
        nfc_log_hdr_layout.addStretch(1)

        n_save_btn = QPushButton("💾")
        set_class(n_save_btn, "LogIconBtn")
        n_save_btn.setFixedSize(32, 32)
        n_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        n_save_btn.setToolTip("Save logs")
        n_save_btn.clicked.connect(lambda: self._save_log_text(self._nfc_log, "nfc_reader_logs.txt"))
        nfc_log_hdr_layout.addWidget(n_save_btn)

        n_copy_btn = QPushButton("📋")
        set_class(n_copy_btn, "LogIconBtn")
        n_copy_btn.setFixedSize(32, 32)
        n_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        n_copy_btn.setToolTip("Copy logs")
        n_copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._nfc_log.toPlainText()))
        nfc_log_hdr_layout.addWidget(n_copy_btn)
        col.addWidget(nfc_log_hdr)
        nfc_frame, self._nfc_log = self._make_log_box(
            "nfc reader logs", "nfc_reader_logs.txt"
        )
        col.addWidget(nfc_frame, stretch=1)
        return col

    def _make_log_box(self, placeholder: str, default_filename: str) -> tuple[QFrame, QTextEdit]:
        frame = QFrame()
        frame.setStyleSheet(
            "QFrame { background: #ffffff; border: 1.5px solid #1d2939; border-radius: 12px; }"
        )
        grid = QGridLayout(frame)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(0)

        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        text_edit.setPlaceholderText(placeholder)
        text_edit.setStyleSheet(
            "QTextEdit { font-family: Consolas; font-size: 12px; background: #ffffff; border: none; border-radius: 10px; }"
        )
        grid.addWidget(text_edit, 0, 0)

        icon_bar = QWidget()
        icon_bar.setStyleSheet("background: transparent; border: none;")
        icon_row = QHBoxLayout(icon_bar)
        icon_row.setContentsMargins(0, 2, 22, 0)
        icon_row.setSpacing(4)

        save_btn = QPushButton("💾")
        set_class(save_btn, "LogIconBtn")
        save_btn.setFixedSize(26, 26)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setToolTip("Save logs")
        save_btn.hide()
        save_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; font-size: 13px; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        save_btn.clicked.connect(lambda: self._save_log_text(text_edit, default_filename))
        icon_row.addWidget(save_btn)

        copy_btn = QPushButton("📋")
        set_class(copy_btn, "LogIconBtn")
        copy_btn.setFixedSize(26, 26)
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.setToolTip("Copy logs")
        copy_btn.hide()
        copy_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; font-size: 13px; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(text_edit.toPlainText()))
        icon_row.addWidget(copy_btn)

        grid.addWidget(icon_bar, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        return frame, text_edit

    def _save_log_text(self, text_edit: QTextEdit, default_filename: str) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Logs", default_filename, "Text Files (*.txt);;All Files (*)"
        )
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text_edit.toPlainText())

    def _clear_contact_log(self) -> None:
        self._contact_log.clear()
        self._ok = 0
        self._errors = 0

    # ── Module selector ──────────────────────────────────────────────────
    def _build_modules_panel(self) -> QFrame:
        panel = Card("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("SELECT MODULES TO TEST")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        hint = QLabel(
            "START TEST runs one exchange per selected module every second. "
            "It does not affect production."
        )
        set_class(hint, "Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        grid = QGridLayout()
        grid.setSpacing(6)
        self._module_checks: dict[str, QCheckBox] = {}
        for index, (name, _device_class) in enumerate(MODULES):
            check = QCheckBox(name)
            check.setChecked(True)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            grid.addWidget(check, index // 2, index % 2)
            self._module_checks[name] = check
        layout.addLayout(grid)

        device_row = QHBoxLayout()
        device_row.setSpacing(8)
        device_label = QLabel("PLC TEST DEVICE")
        set_class(device_label, "Hint")
        self._plc_device = QLineEdit()
        set_class(self._plc_device, "DeviceInput")
        self._plc_device.setPlaceholderText("PLC device")
        self._plc_device.setToolTip("PLC device read during the PLC test.")
        device_row.addWidget(device_label)
        device_row.addWidget(self._plc_device, stretch=1)
        layout.addLayout(device_row)
        return panel

    # ── Laser print test ────────────────────────────────────────────────
    def _build_laser_panel(self) -> QFrame:
        panel = Card("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("LASER PRINT TEST")
        set_class(title, "PanelTitle")
        layout.addWidget(title)

        hint = QLabel(
            "Send a value straight to the laser to confirm it marks what this "
            "application sends. Manual only."
        )
        set_class(hint, "Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._laser_value = QLineEdit(DEFAULT_LASER_VALUE)
        set_class(self._laser_value, "DeviceInput")
        self._laser_value.setMaxLength(128)
        self._laser_value.returnPressed.connect(self._send_laser)
        self._laser_send = button("SEND TO LASER", "ToolButton")
        self._laser_send.setEnabled(False)
        self._laser_send.clicked.connect(self._send_laser)
        row.addWidget(self._laser_value, stretch=1)
        row.addWidget(self._laser_send)
        layout.addLayout(row)

        self._laser_result = QLabel("Ready.")
        set_class(self._laser_result, "Hint")
        self._laser_result.setWordWrap(True)
        layout.addWidget(self._laser_result)
        layout.addStretch(1)
        return panel

    # ── Quick device actions ────────────────────────────────────────────
    def _build_quick_actions(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        label = QLabel("QUICK TEST")
        set_class(label, "PanelTitle")
        layout.addWidget(label)

        specs = [
            ("NFC SCAN", self._nfc_scan_action),
            ("NFC BEEP", self._nfc_beep_action),
            ("NFC INFO", self._nfc_info_action),
            ("CONTACT READERS", self._contact_list_action),
            ("PLC READ", self._plc_read_action),
        ]
        for text, slot in specs:
            btn = button(text, "ToolButton")
            btn.clicked.connect(slot)
            layout.addWidget(btn)
        layout.addStretch(1)
        return row

    def _run_action(self, fn) -> None:
        """Run one device action off the GUI thread (it emits log rows)."""
        threading.Thread(target=fn, daemon=True).start()

    def _nfc_scan_action(self) -> None:
        self._run_action(self._test_nfc)

    def _nfc_beep_action(self) -> None:
        def task() -> None:
            ok = self._devices["NFC READER"].beep()
            self._row.emit(
                self._now(), "NFC READER", "BEEP",
                "buzzer OK" if ok else "no response",
                "OK" if ok else "ERROR",
            )
        self._run_action(task)

    def _nfc_info_action(self) -> None:
        def task() -> None:
            info = self._devices["NFC READER"].reader_info()
            self._row.emit(
                self._now(), "NFC READER", "READER INFO",
                info or "no response",
                "OK" if info else "ERROR",
            )
        self._run_action(task)

    def _contact_atr_action(self) -> None:
        self._run_action(self._test_contact)

    # ── ATR test with an optional APDU script ───────────────────────────
    def _build_contact_script_row(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        label = QLabel("ATR TEST SCRIPT")
        set_class(label, "PanelTitle")
        layout.addWidget(label)

        self._script_field = QLineEdit()
        set_class(self._script_field, "DeviceInput")
        self._script_field.setReadOnly(True)
        self._script_field.setPlaceholderText("No APDU script — ATR only")
        layout.addWidget(self._script_field, stretch=1)

        load_btn = button("LOAD SCRIPT", "ToolButton")
        load_btn.clicked.connect(self._load_script)
        layout.addWidget(load_btn)

        clear_btn = button("CLEAR", "ToolButton")
        clear_btn.clicked.connect(self._clear_script)
        layout.addWidget(clear_btn)

        atr_btn = button("ATR TEST", "ToolButton")
        atr_btn.clicked.connect(self._atr_test_action)
        layout.addWidget(atr_btn)
        return row

    def _load_script(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select APDU script(s)",
            "",
            "APDU scripts (*.txt *.csv *.in *.apdu);;All files (*)",
        )
        if not paths:
            return
        scripts: list[APDUScript] = []
        for path in paths:
            try:
                scripts.append(APDUScript.load(path))
            except Exception as exc:
                self.log_message.emit("ERROR", f"APDU script could not be loaded ({path}): {exc}")
        if not scripts:
            return
        combined = APDUScript([step for s in scripts for step in s.steps])
        script_names = ", ".join(s.name for s in scripts)
        self._apdu_script = combined
        self._script_field.setText("; ".join(paths))
        self._script_field.setToolTip("\n".join(paths))
        self.log_message.emit(
            "INFO", f"APDU script(s) loaded: {script_names} ({len(combined)} steps)."
        )
        for path, script in zip(paths, scripts):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    content = fh.read().strip()
            except OSError:
                content = ""
            self._prepend_log(
                self._contact_log,
                f"[{self._now()}] APDU SCRIPT LOADED: {script.name} ({len(script)} steps)\n{content}\n",
                "#1d2939",
            )

    def _clear_script(self) -> None:
        self._apdu_script = None
        self._script_field.clear()
        self._script_field.setToolTip("")

    def _atr_test_action(self) -> None:
        """Read the ATR, then run the loaded APDU script (if any) against the card."""
        def task() -> None:
            contact = self._devices["CONTACT READER"]
            if contact.status != STATUS_CONNECTED:
                self._row.emit(self._now(), "CONTACT READER", "GET ATR", "Reader is not connected", "ERROR")
                return
            atr = contact.get_atr()
            if not atr:
                self._row.emit(self._now(), "CONTACT READER", "GET ATR", "no card", "INFO")
                return
            self._row.emit(self._now(), "CONTACT READER", "ATR", atr, "OK")

            script = self._apdu_script
            if script is None:
                return
            connection = contact.connection
            if connection is None:
                self._row.emit(
                    self._now(), "CONTACT READER", "RUN SCRIPT",
                    "no card connection", "ERROR",
                )
                return

            runner = APDUScriptRunner()
            with contact.card_lock:
                for result in runner.iter_steps(connection, script):
                    if result.apdu_hex:
                        command = f"{result.label.split(' ')[0]} {result.apdu_hex}"
                        response = result.response_hex or "(none)"
                        response += f"  SW {result.status_word}"
                        if result.note:
                            response += f"  [{result.note}]"
                    else:
                        command = "VALIDATE"
                        response = result.note
                    self._row.emit(
                        self._now(), "CONTACT READER", command, response,
                        "OK" if result.ok else "ERROR",
                    )
        self._run_action(task)

    def _contact_list_action(self) -> None:
        def task() -> None:
            names = ContactReader.list_readers()
            response = f"{len(names)} reader(s)" if names else "none found"
            if names:
                response += ": " + "; ".join(names)
            self._row.emit(
                self._now(), "CONTACT READER", "LIST READERS", response,
                "OK" if names else "INFO",
            )
        self._run_action(task)

    def _plc_read_action(self) -> None:
        device = self._plc_device.text().strip() or DEFAULT_PLC_DEVICE
        self._run_action(lambda: self._test_plc(device))

    # ── Controls ────────────────────────────────────────────────────────
    def _build_controls(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._start_btn = button("START TEST", "ToolButton")
        self._start_btn.setProperty("tone", "start")
        self._start_btn.clicked.connect(self._on_start)
        layout.addWidget(self._start_btn)

        self._stop_btn = button("STOP TEST", "ToolButton")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop)
        layout.addWidget(self._stop_btn)

        self._reset_btn = button("RESET LOG", "ToolButton")
        self._reset_btn.clicked.connect(self._on_reset)
        layout.addWidget(self._reset_btn)

        layout.addStretch(1)

        self._status = QLabel("⏸ IDLE")
        set_class(self._status, "Status")
        set_status(self._status, "disconnected")
        layout.addWidget(self._status)

        self._counter = QLabel("OK: 0   ERR: 0")
        set_class(self._counter, "CounterLabel")
        layout.addWidget(self._counter)
        return row

    # ── Table ───────────────────────────────────────────────────────────
    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, len(self.COLUMNS))
        set_class(table, "DataTable")
        table.setHorizontalHeaderLabels(self.COLUMNS)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(True)
        table.setMinimumHeight(160)

        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((40, 70, 150, 150, 0, 90)):
            if width:
                table.setColumnWidth(column, width)
        self._table = table
        return table

    # ══════════════════════════════════════════════════════════════════════
    # Test run
    # ══════════════════════════════════════════════════════════════════════
    def _selected_modules(self) -> list[str]:
        return [name for name, check in self._module_checks.items() if check.isChecked()]

    def _on_start(self) -> None:
        if self._running:
            return
        modules = self._selected_modules()
        if not modules:
            self.log_message.emit("ERROR", "Select at least one module to test.")
            return

        missing = [
            name for name in modules
            if self._devices[name].status != STATUS_CONNECTED
        ]
        if missing:
            self.log_message.emit(
                "ERROR",
                "Cannot start testing — not connected: " + ", ".join(missing) + ".",
            )
            return

        self._running = True
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        for check in self._module_checks.values():
            check.setEnabled(False)

        self._status.setText("● TESTING")
        set_status(self._status, "connected")
        self.log_message.emit("INFO", "Testing started.")
        self._timer.start()
        self._tick()

    def _on_stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._timer.stop()
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        for check in self._module_checks.values():
            check.setEnabled(True)

        self._status.setText("⏸ IDLE")
        set_status(self._status, "disconnected")
        self.log_message.emit("INFO", "Testing stopped.")

    def _on_reset(self) -> None:
        self._table.setRowCount(0)
        self._rows = self._ok = self._errors = 0
        self._update_counter()

    def _tick(self) -> None:
        if not self._running or self._busy:
            return
        self._busy = True
        modules = tuple(self._selected_modules())
        plc_device = self._plc_device.text().strip() or DEFAULT_PLC_DEVICE
        threading.Thread(
            target=self._run_cycle, args=(modules, plc_device), daemon=True
        ).start()

    def _run_cycle(self, modules: tuple[str, ...], plc_device: str) -> None:
        """One exchange per selected module (runs on a worker thread)."""
        try:
            if "PLC CONTROLLER" in modules:
                self._test_plc(plc_device)
            if "NFC READER" in modules:
                self._test_nfc()
            if "CONTACT READER" in modules:
                self._test_contact()
        finally:
            self._cycle_done.emit()

    @staticmethod
    def _now() -> str:
        return datetime.datetime.now().strftime("%I:%M:%S %p")

    def _test_plc(self, device: str) -> None:
        try:
            value = self._devices["PLC CONTROLLER"].read_device(device)
            self._row.emit(self._now(), "PLC CONTROLLER", "READ", str(value), "OK")
        except Exception as exc:
            self._row.emit(self._now(), "PLC CONTROLLER", "READ", str(exc), "ERROR")

    def _test_nfc_info(self) -> None:
        nfc = self._devices["NFC READER"]
        info = nfc.reader_info()
        if info:
            self._row.emit(self._now(), "NFC READER", "READER INFO", info, "OK")
        else:
            detail = getattr(nfc, "io_error", "") or "NFC reader is not connected"
            self._row.emit(self._now(), "NFC READER", "READER INFO", detail, "ERROR")

    def _test_nfc_beep(self) -> None:
        nfc = self._devices["NFC READER"]
        ok = nfc.beep()
        if ok:
            self._row.emit(self._now(), "NFC READER", "BUZZER", "Beep OK", "OK")
        else:
            detail = getattr(nfc, "io_error", "") or "NFC reader is not connected"
            self._row.emit(self._now(), "NFC READER", "BUZZER", detail, "ERROR")

    def _test_nfc(self) -> None:
        nfc = self._devices["NFC READER"]
        uid = nfc.inventory()
        if uid:
            self._row.emit(self._now(), "NFC READER", "INVENTORY", f"UID {uid}", "OK")
        elif getattr(nfc, "io_error", "") or nfc.status != STATUS_CONNECTED:
            # A dead/timed-out link is an error, not "no card".
            detail = getattr(nfc, "io_error", "") or "NFC reader is not connected"
            self._row.emit(self._now(), "NFC READER", "INVENTORY", detail, "ERROR")
        else:
            self._row.emit(self._now(), "NFC READER", "INVENTORY", "no card / no response", "INFO")

    def _test_contact_info(self) -> None:
        contact = self._devices["CONTACT READER"]
        if contact.status != STATUS_CONNECTED:
            self._row.emit(self._now(), "CONTACT READER", "READER INFO", "Reader is not connected", "ERROR")
            return
        reader = contact.reader_name or "Unknown reader"
        self._row.emit(self._now(), "CONTACT READER", "READER INFO", reader, "OK")

    def _test_contact(self) -> None:
        contact = self._devices["CONTACT READER"]
        if contact.status != STATUS_CONNECTED:
            self._row.emit(self._now(), "CONTACT READER", "GET ATR", "Reader is not connected", "ERROR")
            return
        atr = contact.get_atr()
        if atr:
            self._row.emit(self._now(), "CONTACT READER", "GET ATR", atr, "OK")
        elif getattr(contact, "io_error", ""):
            self._row.emit(self._now(), "CONTACT READER", "GET ATR", contact.io_error, "ERROR")
        else:
            self._row.emit(self._now(), "CONTACT READER", "GET ATR", "no card", "INFO")

    def _on_cycle_done(self) -> None:
        self._busy = False

    def _send_test_data(self) -> None:
        """SEND TO TEST DATA: open/focus EZCAD, press F1, wait, press F2,
        wait 2 s, then send the test value to the laser.

        Runs on a worker thread (window waits and socket I/O must never
        block the GUI); the buttons stay disabled until it finishes.
        """
        if self._laser_sending:
            return
        value = self._laser_value.text().strip()
        if not value:
            self._set_laser_result("Enter a value to print first.", ok=False)
            return
        ezd_path = self._ezd_field.text().strip()
        self._laser_sending = True
        self._send_data_btn.setEnabled(False)
        self._laser_send.setEnabled(False)
        self._set_laser_result(
            "Opening EZCAD, sending F1 then F2, then the test data...", ok=True
        )

        def ensure_window() -> int | None:
            hwnd = ezcad.find_ezcad_window()
            if hwnd:
                return hwnd
            exe = ezcad.find_ezcad_exe(
                QSettings("Techware", "CardProcessSystem").value("last_ezcad_exe", "")
            )
            if not exe:
                return None
            args = [exe]
            if ezd_path and os.path.isfile(ezd_path):
                args.append(ezd_path)
            try:
                subprocess.Popen(args, cwd=os.path.dirname(exe))
            except OSError:
                return None
            return ezcad.wait_for_ezcad_window()

        def send_data(hwnd: int) -> tuple[bool, str]:
            laser = self._devices["LASER CONTROLLER"]
            if laser.status == STATUS_CONNECTED:
                ok, detail = laser.send(value)
                return ok, detail
            # Laser software connection is not up: type into EZCAD itself.
            if not ezcad.focus_window(hwnd):
                return False, "EZCAD window lost focus before typing."
            if ezcad.type_text(value):
                return True, "Sent to EZCAD window"
            return False, "Could not type the test data into EZCAD."

        def task() -> None:
            try:
                ok, detail = ezcad.perform_test_data_sequence(
                    ensure_window=ensure_window,
                    focus=ezcad.focus_window,
                    press_key=lambda vk: ezcad.press_key(vk),
                    sleep=time.sleep,
                    send_data=send_data,
                )
            except Exception as exc:  # never leave the buttons disabled
                ok, detail = False, f"EZCAD test data failed: {exc}"
            self._laser_result_ready.emit(ok, value, detail)

        threading.Thread(target=task, daemon=True).start()

    # ── Laser print test (manual) ───────────────────────────────────────
    def _send_laser(self) -> None:
        """Send on a worker thread: socket I/O must never block the GUI."""
        if self._laser_sending:
            return
        value = self._laser_value.text().strip()
        if not value:
            self._set_laser_result("Enter a value to print first.", ok=False)
            return
        self._laser_sending = True
        self._laser_send.setEnabled(False)
        self._send_data_btn.setEnabled(False)

        def task() -> None:
            ok, detail = self._devices["LASER CONTROLLER"].send(value)
            self._laser_result_ready.emit(ok, value, detail)

        threading.Thread(target=task, daemon=True).start()

    def _on_laser_result(self, ok: bool, value: str, detail: str) -> None:
        self._laser_sending = False
        enabled = bool(self._ezd_field.text().strip())
        self._laser_send.setEnabled(enabled)
        self._send_data_btn.setEnabled(enabled)
        if ok:
            self._set_laser_result(f"Sent {value!r} — {detail}.", ok=True)
            self._row.emit(self._now(), "LASER CONTROLLER", f"SEND {value!r}", detail, "OK")
            self.log_message.emit("OK", f"Laser print test sent {value!r}.")
        else:
            self._set_laser_result(f"Not sent — {detail}.", ok=False)
            self._row.emit(self._now(), "LASER CONTROLLER", f"SEND {value!r}", detail, "ERROR")
            self.log_message.emit("ERROR", f"Laser print test failed — {detail}.")

    def _set_laser_result(self, message: str, ok: bool) -> None:
        self._laser_result.setText(message)
        color = PALETTE["connected"] if ok else PALETTE["error"]
        self._laser_result.setStyleSheet(f"color: {color}; font-size: 11px;")

    # ══════════════════════════════════════════════════════════════════════
    # Log table (GUI thread only)
    # ══════════════════════════════════════════════════════════════════════
    def append_nfc_log(self, message: str, status: str = "INFO") -> None:
        """Append a status/event line to the NFC EXCHANGE LOG box."""
        if not hasattr(self, "_nfc_auto_timer"):
            self._nfc_auto_15693 = False
            self._nfc_auto_14443 = False
            self._nfc_auto_timer = QTimer(self)
            self._nfc_auto_timer.setInterval(1000)
            self._nfc_auto_timer.timeout.connect(self._test_nfc)
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        color = "#15803d" if status == "OK" else "#b91c1c" if status == "ERROR" else "#1d4ed8"
        self._prepend_log(self._nfc_log, f"[{ts}] {message}", color)
        if "ISO 15693 Auto-Inventory ENABLED" in message:
            self._nfc_auto_15693 = True
        elif "ISO 15693 Auto-Inventory DISABLED" in message:
            self._nfc_auto_15693 = False
        if "ISO 14443A Auto-Inventory ENABLED" in message:
            self._nfc_auto_14443 = True
        elif "ISO 14443A Auto-Inventory DISABLED" in message:
            self._nfc_auto_14443 = False
        if self._nfc_auto_15693 or self._nfc_auto_14443:
            if not self._nfc_auto_timer.isActive():
                self._nfc_auto_timer.start()
        else:
            self._nfc_auto_timer.stop()

    def _prepend_log(self, text_edit: QTextEdit, text: str, color: str) -> None:
        cursor = text_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        text_edit.setTextCursor(cursor)
        text_edit.setTextColor(QColor(color))
        text_edit.insertPlainText(text + "\n")
        text_edit.moveCursor(QTextCursor.MoveOperation.Start)

    @pyqtSlot(str, str, str, str, str)
    def _append_row(self, ts: str, device: str, command: str,
                    response: str, status: str) -> None:
        self._rows += 1
        if status == "OK":
            self._ok += 1
        elif status == "ERROR":
            self._errors += 1
        color = {
            "OK": "#027a48",
            "ERROR": "#d92d20",
        }.get(status, "#475467")
        if "NFC" in device.upper():
            self._prepend_log(self._nfc_log, f"[{ts}] {command} -> {response} ({status})", color)
        elif "CONTACT" in device.upper():
            if status == "ERROR" and "not connected" in response.lower():
                self._prepend_log(self._contact_log, f"[{ts}] Reader is not connected", color)
            else:
                self._prepend_log(
                    self._contact_log,
                    f"[{ts}] {command}\nATR / Data: {response}\nStatus: {status}\n",
                    color,
                )
        self.log_message.emit(status, f"{device}: {command} -> {response}")
        return

        status_color = {
            "OK": PALETTE["connected"],
            "ERROR": PALETTE["error"],
            "INFO": PALETTE["waiting"],
        }.get(status, PALETTE["text_muted"])

        values = [(str(self._rows), PALETTE["text_muted"]),
                  (ts, PALETTE["text_muted"]),
                  (device, PALETTE["text"]),
                  (command, PALETTE["accent"]),
                  (response, PALETTE["text"]),
                  (status, status_color)]
        for column, (value, color) in enumerate(values):
            item = QTableWidgetItem(value)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setForeground(QColor(color))
            self._table.setItem(row, column, item)

        self._table.scrollToItem(
            self._table.item(row, 0),
            QAbstractItemView.ScrollHint.PositionAtBottom,
        )
        self._update_counter()

    def _update_counter(self) -> None:
        self._counter.setText(f"OK: {self._ok}   ERR: {self._errors}")

    # ── Lifecycle ───────────────────────────────────────────────────────
    def stop(self) -> None:
        self._on_stop()
