"""Main application window.

Assembles the tab bar, machine toolbar, page stack and errors panel, and
wires the device layer to them.  This is the composition root of the UI:
pages and widgets stay unaware of each other.
"""

from __future__ import annotations

import os
from datetime import datetime

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..devices import (
    STATUS_CONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    ContactReader,
    LaserController,
    NfcReader,
    PlcController,
)
from ..auto_connect import AutoConnector
from ..debug_log import format_production_line, format_state_snapshot
from ..initialize import PlcInitializeController
from ..live_output import (
    ROW_FINISHED,
    ROW_PROCESSING,
    ROW_REJECTED,
    output_row_state,
)
from ..mode_lamps import ModeLampController
from ..plc_errors import PlcErrorPoller
from ..plc_trace import CardTraceability, STATION_STEP_MM
from ..plc_transport import EMPTY_MACHINE_DEVICE, active_device_names
from ..production import ProductionEngine
from ..rejection import build_rejection_lines, compute_rejected_cards
from ..run_control import PlcRunController
from ..speed_measure import PlcSpeedMeasure
from ..state import (
    APP_NAME,
    APP_VERSION,
    MACHINE_FINISHED,
    MACHINE_IDLE,
    MACHINE_PAUSED,
    MACHINE_READY,
    MACHINE_RUNNING,
    AppState,
)
from .controls import ControlsPage
from .devices_modes import DeviceErrorDialog, DevicesModesPage
from .log_panel import LogPanel
from .logs_page import LogsPage
from .placeholder import PlaceholderPage
from .plc_control import PlcControlPage
from .plc_io import PlcIoPage
from .plc_manual import PlcManualPage
from .tab_bar import TabBar
from .testing import TestingPage
from .toolbar import Toolbar

TAB_TITLES = [
    "DEVICES & MODES",
    "DEVICES TESTING",
    "PLC INPUT & OUTPUT",
    "PLC MANUAL CONTROL",
    "PLC CONTROL",
    "CONTROLS",
    "PRODUCTION LOGS",
]


def _scrollable(page: QWidget) -> QScrollArea:
    """Wrap a page so it scrolls instead of being squeezed.

    On a smaller screen (or a scaled display, where the logical area is
    smaller than the physical one) a page whose minimum size exceeds the
    viewport would otherwise be shrunk below its fonts/controls and the
    widgets overlap or clip. Inside a scroll area the page keeps its
    minimum size and scrolls in both directions.
    """
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(page)
    return scroll


class _TitleBar(QWidget):
    """Custom frameless title bar with +5px height and larger title font."""

    def __init__(self, window: QMainWindow, title: str) -> None:
        super().__init__(window)
        self._window = window
        self._drag_pos = None
        self.setFixedHeight(37)
        self.setObjectName("TitleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("#TitleBar { background: #ffffff; border-bottom: 1px solid #d0d5dd; }")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 4, 0)
        row.setSpacing(6)

        icon = QApplication.windowIcon()
        if not icon.isNull():
            icon_lbl = QLabel()
            icon_lbl.setPixmap(icon.pixmap(20, 20))
            icon_lbl.setFixedSize(20, 20)
            row.addWidget(icon_lbl)

        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 13px; font-weight: bold; color: #1d2939; border: none;")
        row.addWidget(lbl)
        row.addStretch(1)

        btn_style = (
            "QPushButton { border: none; background: transparent; color: #1d2939; font-size: 13px; }"
            "QPushButton:hover { background: #eef2f6; }"
        )
        for text, slot in (
            ("—", window.showMinimized),
            ("□", self._toggle_max),
            ("✕", window.close),
        ):
            btn = QPushButton(text)
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                btn_style
                if text != "✕"
                else "QPushButton { border: none; background: transparent; color: #1d2939; font-size: 13px; }"
                "QPushButton:hover { background: #d92d20; color: #ffffff; }"
            )
            btn.clicked.connect(slot)
            row.addWidget(btn)

    def _toggle_max(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_max()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._window.isMaximized():
            self._drag_pos = event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._window.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None


class _ErrorArrowButton(QPushButton):
    """Draggable red arrow tab that can be moved up/down along the edge."""

    moved = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("▸", parent)
        self.setFixedSize(28, 64)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drag_start_y: int | None = None
        self._btn_start_y: int = 0
        self._dragged = False

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_y = int(event.globalPosition().y())
            self._btn_start_y = self.y()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start_y is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            dy = int(event.globalPosition().y()) - self._drag_start_y
            if abs(dy) > 4:
                self._dragged = True
            if self._dragged and self.parentWidget() is not None:
                min_y = getattr(self, "_min_y", 0)
                max_y = getattr(self, "_max_y", max(0, self.parentWidget().height() - self.height()))
                new_y = max(min_y, min(max_y, self._btn_start_y + dy))
                self.move(self.x(), new_y)
                self.moved.emit()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_dragged = self._dragged
        self._drag_start_y = None
        self._dragged = False
        if was_dragged:
            self.setDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    _auto_log = pyqtSignal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowTitle(f"{APP_NAME}  ·  v{APP_VERSION}")

        self._state = AppState(self)
        from PyQt6.QtCore import QSettings

        settings = QSettings("Techware", "CardProcessSystem")
        self._admin_password = "Admin@12345"
        self._maintenance_password = str(
            settings.value("auth/maintenance_password", "maintenance@9876") or "maintenance@9876"
        )
        self._admin_logged_in = False
        self._dev_logged_in = False
        self._maintenance_logged_in = False
        self._output_cards_seen: set[int] = set()
        # Rejection tracking (see app/rejection.py): cards a device reported
        # BAD for, and every card that entered production.
        self._bad_card_reasons: dict[int, str] = {}
        self._attempted_cards: set[int] = set()
        # LIVE OUTPUT row lifecycle (see app/live_output.py): captured mode
        # and per-device results for each card number.
        self._row_modes: dict[int, str] = {}
        self._card_results: dict[int, dict[str, bool]] = {}
        # State-sync caches for verbose main-log transitions.
        self._last_machine_state: str | None = None
        self._last_mode: str = self._state.mode
        self._device_status_cache: dict[str, str] = {}
        self._last_measured_speed: int = 0
        self._last_tab_index: int = 0
        self._plc = PlcController(self)
        self._laser = LaserController(self)
        self._nfc = NfcReader(self)
        self._contact = ContactReader(self)
        self._devices = [self._plc, self._laser, self._nfc, self._contact]
        self._mode_lamps = ModeLampController(self._plc, self._state, self)
        self._error_poller = PlcErrorPoller(self._plc, self)
        self._initialize = PlcInitializeController(self._plc, self)
        self._run_control = PlcRunController(self._plc, self._initialize, self)
        self._speed_measure = PlcSpeedMeasure(self._plc, self._run_control, self._state, self)
        self._traceability = CardTraceability(self._plc, self._state, self)
        self._build()
        self._production = ProductionEngine(
            self._plc, self._contact, self._nfc, self._laser, self._state,
            self._traceability, self._controls_page, self
        )
        self._wire()
        self._logs.add("INFO", "Application started.")

        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        min_w, min_h = 1100, 700
        start_w, start_h = 1366, 860
        if available is not None:
            min_w = min(min_w, max(1, available.width() - 16))
            min_h = min(min_h, max(1, available.height() - 16))
            start_w = min(start_w, available.width())
            start_h = min(start_h, available.height())
        self.setMinimumSize(min_w, min_h)
        self.resize(start_w, start_h)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        central = QWidget()
        central.setObjectName("CentralWidget")
        central.setStyleSheet("#CentralWidget { background-color: #eef6ff; border: 2px solid #155eef; }")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(8, 2, 8, 8)
        root.setSpacing(8)

        self._title_bar = _TitleBar(self, f"{APP_NAME}  ·  v{APP_VERSION}")
        root.addWidget(self._title_bar)

        self._tab_bar = TabBar(TAB_TITLES)
        root.addWidget(self._tab_bar)

        self._toolbar = Toolbar()
        root.addWidget(self._toolbar)

        self._stack = QStackedWidget()
        self._devices_page = DevicesModesPage(
            self._state, self._plc, self._laser, self._nfc, self._contact
        )
        self._stack.addWidget(self._devices_page)
        self._testing_page = TestingPage(
            self._plc, self._laser, self._nfc, self._contact
        )
        self._stack.addWidget(self._testing_page)
        self._plc_io_page = PlcIoPage(self._plc)
        self._stack.addWidget(_scrollable(self._plc_io_page))
        self._plc_manual_page = PlcManualPage(self._plc)
        self._stack.addWidget(_scrollable(self._plc_manual_page))
        self._plc_control_page = PlcControlPage(
            self._plc, traceability=self._traceability
        )
        self._stack.addWidget(_scrollable(self._plc_control_page))
        self._controls_page = ControlsPage()
        self._stack.addWidget(_scrollable(self._controls_page))
        self._logs_page = LogsPage()
        self._stack.addWidget(_scrollable(self._logs_page))

        # PLC errors only: name -> ("active"|"resolved", "HH:MM:SS").
        # Populated solely by the PLC error poller (R2000-R2015, R2100-R2115).
        self._plc_errors: dict[str, tuple[str, str]] = {}
        self._contact_errors: list[str] = []
        self._nfc_errors: list[str] = []
        for dev in self._devices:
            dev.status_changed.connect(self._on_device_status)
            dev.logged.connect(self._on_device_logged)

        self._arrow_on_right = False
        self._stack_host = QWidget()
        stack_layout = QVBoxLayout(self._stack_host)
        stack_layout.setContentsMargins(0, 0, 0, 0)
        stack_layout.addWidget(self._stack)
        root.addWidget(self._stack_host, stretch=1)

        self._err_btn = _ErrorArrowButton(central)
        self._err_btn.move(0, 110)
        self._err_btn.setToolTip("View PLC errors (drag up/down to move)")
        self._err_btn.clicked.connect(self._show_errors)
        self._err_btn.moved.connect(self._sync_error_dialog_pos)
        self._error_dlg: DeviceErrorDialog | None = None
        self._apply_arrow_style()
        self._err_btn.raise_()

        self._auto_connector = AutoConnector(
            self._plc, self._laser, self._nfc, self._contact,
            contact_picker=self._devices_page.selected_contact_reader,
            parent=self,
        )

        self._logs = LogPanel()
        root.addWidget(self._logs)

    # ── Wiring ────────────────────────────────────────────────────────────
    def _wire(self) -> None:
        self._tab_bar.tab_changed.connect(self._stack.setCurrentIndex)
        self._tab_bar.tab_changed.connect(lambda _: self._err_btn.raise_())
        self._tab_bar.tab_changed.connect(self._on_tab_changed)

        self._toolbar.initialize_requested.connect(self._on_initialize)
        self._toolbar.start_requested.connect(self._on_start)
        self._toolbar.pause_requested.connect(self._on_pause)
        self._toolbar.final_requested.connect(self._on_final)
        self._toolbar.reset_requested.connect(self._on_reset)
        self._toolbar.speed_changed.connect(self._state.set_speed)
        self._toolbar.admin_login_requested.connect(self._on_admin_login)
        self._contact.status_changed.connect(self._on_contact_auto_fetch)
        self._nfc.status_changed.connect(self._on_nfc_auto_fetch)
        self._auto_log.connect(self._logs.add)

        self._state.machine_state_changed.connect(self._on_machine_state)
        self._state.mode_changed.connect(self._on_mode_changed)
        self._state.speed_changed.connect(self._on_speed_target_changed)
        self._mode_lamps.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._mode_lamps.mode_synced.connect(self._on_mode_synced)
        self._error_poller.error_raised.connect(self._on_plc_error_raised)
        self._error_poller.error_cleared.connect(self._on_plc_error_cleared)
        self._error_poller.read_failed.connect(
            lambda text: self._logs.add("ERROR", f"PLC error read failed: {text}")
        )
        self._initialize.state_changed.connect(self._toolbar.set_initialized)
        self._initialize.state_changed.connect(self._on_initialized_changed)
        self._initialize.state_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "INITIALIZED", "ON" if on else "OFF"
            )
        )
        self._initialize.initializing_changed.connect(self._toolbar.set_initializing)
        self._initialize.initializing_changed.connect(self._on_initializing_changed)
        self._initialize.initializing_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "INITIALIZING", "ON" if on else "OFF"
            )
        )
        self._initialize.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._run_control.running_changed.connect(self._toolbar.set_running)
        self._run_control.pause_flag_changed.connect(self._toolbar.set_pause_flag)
        self._run_control.running_changed.connect(self._on_running_changed)
        self._run_control.running_changed.connect(self._on_plc_running_changed)
        self._run_control.running_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "RUNNING", "ON" if on else "OFF"
            )
        )
        self._run_control.pause_flag_changed.connect(self._on_pause_flag_changed)
        self._run_control.pause_flag_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "PAUSED", "ON" if on else "OFF"
            )
        )
        self._run_control.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._speed_measure.speed_changed.connect(self._toolbar.set_speed_value)
        self._speed_measure.speed_changed.connect(self._on_measured_speed_changed)
        self._speed_measure.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._production.card_traced.connect(self._on_production_card_traced)
        self._production.debug_event.connect(self._on_production_debug)
        self._production.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )

        for device in self._devices:
            device.logged.connect(self._logs.add)
        self._logs_page.set_output_folder_getter(
            lambda: self._controls_page.output_dir
        )
        self._logs_page.log_message.connect(self._logs.add)
        self._devices_page.log_message.connect(self._logs.add)
        self._devices_page.nfc_auto_inventory_changed.connect(
            self._testing_page.append_nfc_log
        )
        # Device-testing actions belong in the main debug log only; they must
        # never pollute the production-only LOGS page.
        self._testing_page.log_message.connect(
            lambda level, message: self._logs.add(level, message, "TEST")
        )
        self._plc_io_page.log_message.connect(self._logs.add)
        self._plc_manual_page.log_message.connect(self._logs.add)
        self._plc_control_page.log_message.connect(self._logs.add)
        self._controls_page.log_message.connect(self._logs.add)
        self._controls_page.data_file_changed.connect(self._logs_page.set_job_name)
        self._logs_page.set_main_logs_getter(self._logs._all_text)
        if getattr(self._controls_page, "_data_path", ""):
            self._logs_page.set_job_name(self._controls_page._data_path)
        self._controls_page.data_file_changed.connect(self._on_data_file_tracking_reset)
        self._controls_page.last_card_set_manually.connect(
            self._on_manual_last_card_set
        )
        self._controls_page.data_file_changed.connect(
            lambda: self._controls_page.set_last_completed(0)
        )
        self._controls_page.data_file_changed.connect(self._on_data_file_loaded)
        if self._controls_page.data_file:
            self._on_data_file_loaded()
        self._controls_page.manual_selection_changed.connect(
            self._on_manual_selection_changed
        )
        self._controls_page.card_total_changed.connect(self._on_card_total_changed)
        self._traceability.card_completed.connect(
            lambda card_number, _good: self._controls_page.set_last_completed(card_number)
        )
        self._traceability.card_entered.connect(self._on_card_entered)
        self._traceability.belt_stepped.connect(self._on_belt_stepped)
        self._traceability.card_completed.connect(self._on_card_exited)
        self._traceability.card_completed.connect(self._on_card_completed_rejection)
        self._traceability.failed.connect(
            lambda message: self._logs.add("WARN", message, "BELT")
        )
        self._logs_page.set_rejection_lines_getter(self._rejection_lines)
        self._traceability.last_card_at_feeder.connect(self._on_last_card_at_feeder)
        self._toolbar.empty_requested.connect(self._empty_machine)

        self._logs.set_state_snapshot_provider(self._state_snapshot_text)
        self._toolbar.apply_state(self._state.machine_state)
        self._last_machine_state = self._state.machine_state
        self._logs.add("OK", f"{APP_NAME} v{APP_VERSION} ready.", "SYSTEM")
        self._logs.log_state_snapshot("startup")
        self._auto_connector.start()

    def _on_plc_error_raised(self, name: str, device: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._plc_errors[name] = ("active", ts)
        self._logs.add("ERROR", f"PLC alarm ACTIVE: {name}.", "PLC")
        self._logs_page.add_plc_exchange(name, "ERROR")
        if hasattr(self, "_err_hide_timer") and self._err_hide_timer.isActive():
            self._err_hide_timer.stop()
        self._update_arrow_color()
        self._update_error_dialog()
        # Auto-pop the error window when a new error becomes active.
        self._show_errors()

    def _on_plc_error_cleared(self, name: str, device: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._plc_errors[name] = ("resolved", ts)
        self._logs.add("OK", f"PLC alarm CLEARED: {name}.", "PLC")
        self._logs_page.add_plc_exchange(name, "OK")
        self._update_arrow_color()
        self._update_error_dialog()
        has_active = any(s == "active" for s, _ in self._plc_errors.values())
        if not has_active:
            if not hasattr(self, "_err_hide_timer"):
                self._err_hide_timer = QTimer(self)
                self._err_hide_timer.setSingleShot(True)
                self._err_hide_timer.timeout.connect(self._hide_error_dialog)
            self._err_hide_timer.start(10_000)

    # ── Verbose main-log state sync handlers ─────────────────────────────
    def _on_tab_changed(self, index: int) -> None:
        if index == self._last_tab_index:
            return
        self._last_tab_index = index
        title = TAB_TITLES[index] if 0 <= index < len(TAB_TITLES) else f"tab {index}"
        self._logs.add("INFO", f"Switched tab -> {title}.", "UI")

    def _on_mode_changed(self, mode: str) -> None:
        previous = self._last_mode
        self._last_mode = mode
        active = " + ".join(active_device_names(mode)) or "none (transport only)"
        self._logs.add(
            "STATE",
            f"Working mode: {previous} -> {mode} · active devices: {active}.",
            "MODE",
        )

    def _on_mode_synced(self, mode: str) -> None:
        self._logs.add("STATE", f"Working mode updated from PLC: {mode}.", "MODE")

    def _on_speed_target_changed(self, speed: int) -> None:
        self._logs.add("INFO", f"Operator speed target set to {int(speed)} cards/hour.", "PLC")

    def _on_measured_speed_changed(self, speed: int) -> None:
        previous = self._last_measured_speed
        self._last_measured_speed = int(speed)
        # Only log meaningful transitions (start moving / stop) so 20 ms pulse
        # updates do not flood the log.
        if (previous == 0) != (speed == 0):
            label = "started" if speed else "stopped"
            self._logs.add("STATE", f"Measured machine speed {label}: {int(speed)} cards/hour.", "PLC")

    def _on_initialized_changed(self, on: bool) -> None:
        self._logs.add(
            "STATE",
            f"PLC initialized state: {'INITIALIZED (YES)' if on else 'NOT INITIALIZED (NO)'}.",
            "PLC",
        )

    def _on_initializing_changed(self, on: bool) -> None:
        self._logs.add(
            "STATE",
            f"PLC initialization handshake: {'IN PROGRESS' if on else 'IDLE'}.",
            "PLC",
        )

    def _on_plc_running_changed(self, on: bool) -> None:
        self._logs.add("STATE", f"PLC running state: {'RUNNING (ON)' if on else 'STOPPED (OFF)'}.", "PLC")

    def _on_pause_flag_changed(self, on: bool) -> None:
        self._logs.add("STATE", f"PLC pause flag: {'PAUSED (ON)' if on else 'CLEAR (OFF)'}.", "PLC")

    def _on_production_debug(self, level: str, message: str) -> None:
        self._logs.add(level, message, "PROD")

    def _on_manual_selection_changed(self, serial_numbers: list[int]) -> None:
        """Manual selection changes LIVE OUTPUT's # column to selected rows."""
        self._logs_page.set_manual_row_numbers([int(n) for n in serial_numbers])

    def _on_card_total_changed(self, total: int) -> None:
        """Keep feeder auto-empty/progress in sync with the active pattern."""
        count = max(0, int(total))
        self._traceability.set_total_cards(count)
        self._logs_page.set_cards_total(count)

    def _on_card_entered(self, card_number: int) -> None:
        number = int(card_number)
        self._attempted_cards.add(number)
        self._row_modes[number] = self._state.mode
        self._card_results[number] = {}
        self._start_output_row(number)
        total = self._controls_page.total_cards or self._logs_page._cards_total
        progress = f" · job progress {number}/{total}" if total else ""
        serial = self._controls_page.serial_for(number)
        row_map = ""
        if serial is not None and (
            self._controls_page.manual_active or serial != number
        ):
            row_map = f" · data row serial {serial}"
        self._logs.add(
            "STATE",
            f"Card #{number} injected at station 02 (DOUBLE CARD){progress}{row_map}.",
            "BELT",
        )

    def _on_belt_stepped(self, steps: int, snapshot: str) -> None:
        direction = f"{int(steps):+d}"
        distance = abs(int(steps)) * int(STATION_STEP_MM)
        self._logs.add(
            "STATE",
            f"Belt stepped {direction} ({distance} mm) · stations: {snapshot}.",
            "BELT",
        )

    def _on_card_exited(self, card_number: int, good: bool) -> None:
        number = int(card_number)
        outcome = "GOOD" if good else "BAD"
        self._logs.add(
            "OK" if good else "WARN",
            f"Card #{number} exited station 10 (OUTFEEDER) -> {outcome} · last completed=#{number}.",
            "BELT",
        )

    def _on_last_card_at_feeder(self, card_number: int) -> None:
        number = int(card_number)
        self._logs.add(
            "STATE",
            f"Final job card #{number} injected at feeder — automatic machine empty requested.",
            "PROD",
        )
        self._write_empty_machine(f"auto: last card #{number} injected")

    def _on_data_file_tracking_reset(self, *_args) -> None:
        self._traceability.set_card_sequence(
            getattr(self._controls_page, "_row_serials", None)
        )
        self._traceability.reset_tracking(1)
        self._logs.add(
            "STATE",
            "Card traceability reset for new data file — next card number is #1.",
            "BELT",
        )

    def _state_snapshot_text(self) -> str:
        """One-line summary of the live software state for the log viewer banner."""
        try:
            data_file = self._controls_page.data_file
            job_name = os.path.basename(data_file) if data_file else ""
            total = self._controls_page.total_cards or self._logs_page._cards_total
            speed = getattr(self._state, "speed", 0)
            last_completed = self._controls_page.last_completed
            belt = self._traceability.station_snapshot()
            alarms = sum(
                1 for status, _ in self._plc_errors.values() if status == "active"
            )
            rejected = len(self._rejected_cards())
            return format_state_snapshot(
                machine_state=self._state.machine_state,
                mode=self._state.mode,
                active_devices=active_device_names(self._state.mode),
                initialized=bool(self._initialize.initialized),
                initializing=bool(self._initialize.initializing),
                plc_running=bool(self._run_control.running),
                paused=bool(self._run_control.pause_flag),
                speed_cph=int(speed),
                device_statuses={
                    device.NAME: device.status for device in self._devices
                },
                job_name=job_name,
                job_total=int(total),
                output_done=self._logs_page._data_table.rowCount(),
                rejected_count=rejected,
                last_completed=int(last_completed),
                belt_stations=belt,
                active_alarms=alarms,
            )
        except Exception as exc:
            return f"State snapshot unavailable: {exc}"

    def _hide_error_dialog(self) -> None:
        dlg = getattr(self, "_error_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.close()

    def _update_arrow_color(self) -> None:
        """Turn the sliding arrow green when no active errors, red otherwise."""
        active_count = sum(
            1 for status, _ in self._plc_errors.values() if status == "active"
        )
        self._apply_arrow_style(active_count)

    def _update_error_dialog(self) -> None:
        """Push live PLC error changes to the open error dialog, if any."""
        dlg = getattr(self, "_error_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.update_errors(self._plc_errors)

    def _on_production_card_traced(
        self, device: str, card_number: int, good: bool, chip_no: str
    ) -> None:
        status = "GOOD" if good else "BAD"
        number = int(card_number)
        self._attempted_cards.add(number)
        self._card_results.setdefault(number, {})[device] = bool(good)
        if not good:
            self._bad_card_reasons.setdefault(number, f"{device.upper()} BAD")
        detail = f" · {chip_no}" if chip_no else ""
        self._logs.add(
            "OK" if good else "WARN",
            f"Production result: {device.upper()} card #{number} -> {status}{detail}.",
            "PROD",
        )
        mode = self._row_modes.get(number, self._state.mode)
        if device == "atr":
            self._logs_page.add_contact_log(
                format_production_line("atr", number, good, chip_no)
            )
            if mode in ("CONTACT MODE ONLY", "CONTACT + LASER MODE"):
                self._record_output_row(number, chip_no)
        elif device == "nfc":
            self._logs_page.add_nfc_log(
                format_production_line("nfc", number, good, chip_no)
            )
            if mode in ("NFC MODE ONLY", "NFC + LASER MODE"):
                self._record_output_row(number, chip_no)
        elif device == "laser":
            pnumber = self._controls_page.pnumber_for(number)
            self._logs_page.add_laser_transaction(
                "OUT", format_production_line("laser", number, good, pnumber)
            )
            if mode == "LASER MODE ONLY":
                self._record_laser_output_row(number)
        self._refresh_output_row(number)

    def _on_card_completed_rejection(self, card_number: int, good: bool) -> None:
        """Track outfeeder completion for the rejection file and row colour."""
        number = int(card_number)
        self._attempted_cards.add(number)
        if not good:
            self._bad_card_reasons.setdefault(number, "BAD AT OUTFEEDER")
        # TRANSPORT ONLY MODE has no device result to wait for; reaching the
        # outfeeder completes the card's output data row.
        if self._row_modes.get(number, self._state.mode) == "TRANSPORT ONLY MODE":
            self._output_cards_seen.add(number)
        self._refresh_output_row(number, exited=True)

    def _rejected_cards(self) -> dict[int, str]:
        """{card_number: reason} for the rejection file at save time.

        BAD cards (any device), plus cards that entered production but
        produced no live output row (NOT PROCESSED).  See app/rejection.py.
        """
        return compute_rejected_cards(
            self._bad_card_reasons, self._attempted_cards, self._output_cards_seen
        )

    def _rejection_lines(self) -> list[str]:
        """Runnable rejection-file lines with original ``SERIAL_NO`` markers.

        Each rejected card's original data row is written in serial-number
        order, prefixed with its original data-row serial so production can
        tell exactly which row was rejected.  The job header follows when
        the source data/format file has one.
        """
        rejected = self._rejected_cards()
        if not rejected:
            return []
        rows: dict[int, str] = {}
        for number in sorted(rejected):
            line = self._controls_page.data_row_line(number)
            serial = self._controls_page.serial_for(number)
            if line is not None and serial is not None:
                rows[int(serial)] = line
        return build_rejection_lines(rows, self._controls_page.data_header_line())

    def _start_output_row(self, card_number: int) -> None:
        """Create the LIVE OUTPUT row (blue/under process) when a card enters."""
        if self._logs_page.has_output_row(card_number):
            self._logs_page.set_output_row_status(card_number, ROW_PROCESSING)
            return
        mode = self._row_modes.get(card_number, self._state.mode)
        card_no = self._controls_page.card_no_for(card_number)
        card_sino = card_no
        chip_no = ""
        if mode == "LASER MODE ONLY":
            card_sino = self._controls_page.pnumber_for(card_number)
            chip_no = card_no
        row_no = self._logs_page.add_output_row(
            card_number, card_sino, chip_no, status=ROW_PROCESSING
        )
        self._logs.add(
            "INFO",
            f"Live output row #{row_no} started (under process): "
            f"SINo={card_number}, CardSINo={card_sino or '-'}, "
            f"ChipNo={chip_no or '-'}.",
            "PROD",
        )

    def _refresh_output_row(
        self, card_number: int, *, exited: bool = False
    ) -> None:
        """Recompute one LIVE OUTPUT row colour from mode/results/rejection."""
        number = int(card_number)
        mode = self._row_modes.get(number, self._state.mode)
        results = self._card_results.get(number, {})
        rejected_reasons = self._rejected_cards()
        status = output_row_state(
            mode,
            results,
            rejected=number in rejected_reasons,
            exited=exited,
        )
        previous = self._logs_page.output_row_status(number)
        self._logs_page.set_output_row_status(number, status)
        if status in (ROW_FINISHED, ROW_REJECTED) and status != previous:
            level = "OK" if status == ROW_FINISHED else "WARN"
            label = "finished (green)" if status == ROW_FINISHED else "rejected (red)"
            reason = rejected_reasons.get(number)
            suffix = f" - {reason}" if reason else ""
            self._logs.add(
                level,
                f"Live output row for card #{number} {label}{suffix}.",
                "PROD",
            )

    def _record_output_row(self, card_number: int, chip_no: str) -> None:
        """Fill the card's LIVE OUTPUT row with its processed output data.

        The belt sequence number (card_number) selects the corresponding
        job data-file row; its CARDNO column is written as CardSINo and the
        chip number read from the card (ATR script query or NFC UID) as
        ChipNo.  The row itself was created when the card entered; a card
        number's output data is recorded only once.
        """
        if card_number in self._output_cards_seen:
            self._logs.add(
                "WARN",
                f"Live output row for card #{card_number} skipped — already recorded.",
                "PROD",
            )
            return
        card_sino = self._controls_page.card_no_for(card_number)
        if not self._logs_page.has_output_row(card_number):
            self._row_modes.setdefault(card_number, self._state.mode)
            self._logs_page.add_output_row(
                card_number, card_sino, chip_no or "", status=ROW_PROCESSING
            )
        else:
            self._logs_page.update_output_row(
                card_number, card_sino=card_sino, chip_no=chip_no or ""
            )
        row_no = self._logs_page.output_row_sno(card_number) or str(card_number)
        self._output_cards_seen.add(card_number)
        self._logs.add(
            "OK",
            f"Live output row #{row_no} recorded: SINo={card_number}, "
            f"CardSINo={card_sino or '-'}, ChipNo={chip_no or '-'}.",
            "PROD",
        )

    def _record_laser_output_row(self, card_number: int) -> None:
        """Fill the laser card's LIVE OUTPUT row (LASER MODE ONLY).

        Both values come from the loaded data file row for this card: the
        PNUMBER (the data sent to the laser) is written as CardSINo and the
        file's CARDNO as ChipNo.  A card number's output data is recorded
        only once.
        """
        if card_number in self._output_cards_seen:
            self._logs.add(
                "WARN",
                f"Live output row for card #{card_number} skipped — already recorded.",
                "PROD",
            )
            return
        pnumber = self._controls_page.pnumber_for(card_number)
        card_no = self._controls_page.card_no_for(card_number)
        if not self._logs_page.has_output_row(card_number):
            self._row_modes.setdefault(card_number, self._state.mode)
            self._logs_page.add_output_row(
                card_number, pnumber, card_no, status=ROW_PROCESSING
            )
        else:
            self._logs_page.update_output_row(
                card_number, card_sino=pnumber, chip_no=card_no
            )
        row_no = self._logs_page.output_row_sno(card_number) or str(card_number)
        self._output_cards_seen.add(card_number)
        self._logs.add(
            "OK",
            f"Live output row #{row_no} recorded: SINo={card_number}, "
            f"CardSINo={pnumber or '-'}, ChipNo={card_no or '-'} (laser mode).",
            "PROD",
        )

    def _on_manual_last_card_set(self, last_completed: int) -> None:
        """Manual LAST CARD COMPLETED #N: feeder numbering starts at #(N+1)."""
        next_card = max(1, int(last_completed) + 1)
        self._logs_page.drop_output_rows_after(int(last_completed))
        self._output_cards_seen = {
            card for card in self._output_cards_seen if card <= int(last_completed)
        }
        self._attempted_cards = {
            card for card in self._attempted_cards if card <= int(last_completed)
        }
        self._bad_card_reasons = {
            card: reason
            for card, reason in self._bad_card_reasons.items()
            if card <= int(last_completed)
        }
        self._row_modes = {
            card: mode
            for card, mode in self._row_modes.items()
            if card <= int(last_completed)
        }
        self._card_results = {
            card: results
            for card, results in self._card_results.items()
            if card <= int(last_completed)
        }
        self._traceability.reset_tracking(next_card)
        self._logs.add(
            "STATE",
            f"Manual LAST CARD COMPLETED set to #{int(last_completed)} — "
            f"feeder numbering reset to card #{next_card}.",
            "BELT",
        )

    def _on_data_file_loaded(self) -> None:
        """Set the total card count and reset live output for the new job."""
        path = self._controls_page.data_file
        if not path:
            return
        count = self._controls_page.active_card_count()
        self._traceability.set_total_cards(count)
        self._logs_page.set_cards_total(count)
        self._logs_page.clear_output()
        self._output_cards_seen.clear()
        self._attempted_cards.clear()
        self._bad_card_reasons.clear()
        self._row_modes.clear()
        self._card_results.clear()
        self._logs.add(
            "STATE",
            f"New data file loaded: {os.path.basename(path)} — {count} card(s) total, "
            "live output and rejection tracking cleared.",
            "JOB",
        )

    def _empty_machine(self) -> None:
        """Operator pressed EMPTY button — turn on EMPTY MACHINE to eject cards."""
        self._logs.add("INFO", "EMPTY button pressed — turning on EMPTY MACHINE.", "PLC")
        self._write_empty_machine("operator EMPTY button")

    def _write_empty_machine(self, reason: str = "") -> None:
        """Turn on the PLC EMPTY MACHINE bit to eject all remaining cards."""
        suffix = f" ({reason})" if reason else ""
        try:
            self._plc.write_device(EMPTY_MACHINE_DEVICE, True)
            self._logs.add("OK", f"EMPTY MACHINE turned ON{suffix}.", "PLC")
            self._logs_page.add_plc_exchange("EMPTY MACHINE", "ON")
        except Exception as exc:
            self._logs.add(
                "ERROR", f"Failed to turn on EMPTY MACHINE{suffix}: {exc}", "PLC"
            )

    def _on_admin_login(self) -> None:
        if self._admin_logged_in:
            dlg = QDialog(self)
            role_title = (
                "Developer"
                if self._dev_logged_in
                else ("Maintenance" if self._maintenance_logged_in else "Admin")
            )
            dlg.setWindowTitle(role_title)
            dlg.setFixedSize(280, 110)
            layout = QVBoxLayout(dlg)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(10)
            btn_row = QHBoxLayout()
            if self._dev_logged_in:
                dlg.setFixedSize(420, 120)
                reset_admin_btn = QPushButton("Reset Admin Password")
                reset_admin_btn.clicked.connect(
                    lambda: (dlg.accept(), self._on_reset_password("admin"))
                )
                btn_row.addWidget(reset_admin_btn)
                reset_maint_btn = QPushButton("Reset Maintenance Password")
                reset_maint_btn.clicked.connect(
                    lambda: (dlg.accept(), self._on_reset_password("maintenance"))
                )
                btn_row.addWidget(reset_maint_btn)
            else:
                reset_btn = QPushButton("Reset Password")
                reset_btn.clicked.connect(lambda: (dlg.accept(), self._on_reset_password()))
                btn_row.addWidget(reset_btn)
            logout_btn = QPushButton("Logout")
            def _logout() -> None:
                role = (
                    "Developer"
                    if self._dev_logged_in
                    else ("Maintenance" if self._maintenance_logged_in else "Admin")
                )
                self._admin_logged_in = False
                self._dev_logged_in = False
                self._maintenance_logged_in = False
                self._toolbar.set_login_label("LOGIN")
                self._logs.add("STATE", f"Admin session ended ({role} logged out).", "AUTH")
                dlg.accept()
            logout_btn.clicked.connect(_logout)
            btn_row.addWidget(logout_btn)
            layout.addLayout(btn_row)
            dlg.exec()
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Login")
        dlg.setFixedSize(320, 130)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        pass_edit = QLineEdit()
        pass_edit.setPlaceholderText("Password")
        pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(pass_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(dlg.reject)
        btn_row.addWidget(cancel_btn)

        login_btn = QPushButton("Login")
        login_btn.setDefault(True)

        def _try_login() -> None:
            entered = pass_edit.text()
            if entered == "Super@8040":
                self._admin_logged_in = True
                self._dev_logged_in = True
                self._maintenance_logged_in = False
                self._toolbar.set_login_label("DEVELOPER LOGIN")
                self._logs.add("STATE", "Admin login succeeded: Developer mode unlocked.", "AUTH")
                QMessageBox.information(dlg, "Login", "Logged in as Developer.")
                dlg.accept()
            elif entered == self._admin_password:
                self._admin_logged_in = True
                self._dev_logged_in = False
                self._maintenance_logged_in = False
                self._toolbar.set_login_label("ADMIN LOGIN")
                self._logs.add("STATE", "Admin login succeeded: Admin mode unlocked.", "AUTH")
                QMessageBox.information(dlg, "Login", "Logged in as Admin.")
                dlg.accept()
            elif entered == self._maintenance_password:
                self._admin_logged_in = True
                self._dev_logged_in = False
                self._maintenance_logged_in = True
                self._toolbar.set_login_label("MAINTENANCE LOGIN")
                self._logs.add("STATE", "Admin login succeeded: Maintenance mode unlocked.", "AUTH")
                QMessageBox.information(dlg, "Login", "Logged in as Maintenance.")
                dlg.accept()
            else:
                self._logs.add("WARN", "Admin login failed: invalid password.", "AUTH")
                QMessageBox.warning(dlg, "Admin Login", "Invalid password.")

        login_btn.clicked.connect(_try_login)
        btn_row.addWidget(login_btn)
        layout.addLayout(btn_row)
        dlg.exec()

    def _on_reset_password(self, target: str | None = None) -> None:
        if target is None:
            target = "maintenance" if self._maintenance_logged_in else "admin"
        dlg = QDialog(self)
        dlg.setWindowTitle(
            "Reset Maintenance Password"
            if target == "maintenance"
            else "Reset Admin Password"
        )
        dlg.setFixedSize(320, 170)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        new_pass = QLineEdit()
        new_pass.setPlaceholderText("Password")
        new_pass.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(new_pass)

        confirm_pass = QLineEdit()
        confirm_pass.setPlaceholderText("Confirm Password")
        confirm_pass.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(confirm_pass)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(dlg.reject)
        btn_row.addWidget(cancel_btn)

        update_btn = QPushButton("Update")
        update_btn.setDefault(True)

        def _try_update() -> None:
            p1, p2 = new_pass.text(), confirm_pass.text()
            if not p1:
                self._logs.add("WARN", "Password reset rejected: password cannot be empty.", "AUTH")
                QMessageBox.warning(dlg, "Reset Password", "Password cannot be empty.")
                return
            if p1 != p2:
                self._logs.add("WARN", "Password reset rejected: passwords do not match.", "AUTH")
                QMessageBox.warning(dlg, "Reset Password", "Passwords do not match.")
                return
            if target == "maintenance":
                from PyQt6.QtCore import QSettings

                self._maintenance_password = p1
                settings = QSettings("Techware", "CardProcessSystem")
                settings.setValue("auth/maintenance_password", p1)
                settings.sync()
            else:
                self._admin_password = p1
            self._logs.add("OK", "Admin password updated.", "AUTH")
            QMessageBox.information(dlg, "Reset Password", "Password updated.")
            dlg.accept()

        update_btn.clicked.connect(_try_update)
        btn_row.addWidget(update_btn)
        layout.addLayout(btn_row)
        dlg.exec()

    def _on_contact_auto_fetch(self, _name: str, status: str, _detail: str) -> None:
        if status != "connected":
            return
        import threading

        def _worker() -> None:
            atr = self._contact.get_atr()
            if atr:
                self._auto_log.emit("OK", f"CONTACT READER: Card ATR {atr}")
            else:
                self._auto_log.emit("INFO", "CONTACT READER: Connected (no card present).")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_nfc_auto_fetch(self, _name: str, status: str, _detail: str) -> None:
        if status != "connected":
            return
        import threading

        def _worker() -> None:
            uid = self._nfc.inventory()
            if uid:
                self._auto_log.emit("OK", f"NFC READER: Card UID {uid}")
            else:
                self._auto_log.emit("INFO", "NFC READER: Connected (no card present).")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_device_status(self, name: str, status: str, detail: str) -> None:
        previous = self._device_status_cache.get(name)
        if previous != status:
            self._device_status_cache[name] = status
            if status == STATUS_ERROR:
                level = "ERROR"
            elif status == STATUS_CONNECTED:
                level = "OK"
            elif status == STATUS_WAITING:
                level = "INFO"
            else:
                level = "WARN" if previous == STATUS_CONNECTED else "INFO"
            suffix = f" — {detail}" if detail else ""
            self._logs.add(
                level,
                f"Device state: {name} {previous or 'unknown'} -> {status}{suffix}.",
                "DEVICE",
            )
        if status == STATUS_ERROR and detail:
            self._record_error(f"{name}: {detail}")

    def _on_device_logged(self, level: str, message: str) -> None:
        # Device logs go to the general LOGS page only; they are not PLC
        # errors and must not appear in the PLC ERROR window.
        pass

    def _record_error(self, message: str) -> None:
        """Record a device-level (contact/NFC) error — never a PLC error bit."""
        stamp = datetime.now().strftime("%H:%M:%S")
        entry = f"[{stamp}] {message}"
        upper = message.upper()
        if "CONTACT" in upper:
            if not self._contact_errors or not self._contact_errors[-1].endswith(message):
                self._contact_errors.append(entry)
        elif "NFC" in upper:
            if not self._nfc_errors or not self._nfc_errors[-1].endswith(message):
                self._nfc_errors.append(entry)
        total = len(self._plc_errors) + len(self._contact_errors) + len(self._nfc_errors)
        self._err_btn.setToolTip(f"View PLC errors ({len(self._plc_errors)})")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_arrow()

    def _position_arrow(self) -> None:
        if not hasattr(self, "_err_btn"):
            return
        host = self._err_btn.parentWidget()
        if host is None:
            return
        min_y = self._toolbar.geometry().bottom() + 4 if hasattr(self, "_toolbar") else 0
        max_y = (self._logs.y() - self._err_btn.height() - 4) if hasattr(self, "_logs") else (host.height() - self._err_btn.height())
        if max_y < min_y:
            max_y = min_y
        self._err_btn._min_y = min_y
        self._err_btn._max_y = max_y
        y = max(min_y, min(max_y, self._err_btn.y()))
        x = max(0, host.width() - self._err_btn.width()) if self._arrow_on_right else 0
        self._err_btn.move(x, y)
        self._err_btn.raise_()

    def _apply_arrow_style(self, active_errors: int = 0) -> None:
        if self._arrow_on_right:
            self._err_btn.setText("◂")
            radius = "border-top-left-radius: 4px; border-bottom-left-radius: 4px;"
        else:
            self._err_btn.setText("▸")
            radius = "border-top-right-radius: 4px; border-bottom-right-radius: 4px;"
        # GREEN when no active errors, RED when any error is active.
        bg = "#157a3c" if active_errors == 0 else "#b53a2f"
        hover_bg = "#0f5f2d" if active_errors == 0 else "#8f2a22"
        self._err_btn.setStyleSheet(
            f"QPushButton {{ border: none; background: {bg}; color: #ffffff; "
            f"font-size: 13px; font-weight: bold; {radius} }}"
            f"QPushButton:hover {{ background: {hover_bg}; }}"
        )

    def _clamp_dialog_y(self, y: int, dlg_height: int) -> int:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return y
        avail = screen.availableGeometry()
        return max(avail.top() + 8, min(y, avail.bottom() - dlg_height - 44))

    def _flip_arrow_and_dialog(self, dlg_width: int, dlg_height: int = 260) -> tuple[int, int]:
        self._arrow_on_right = not self._arrow_on_right
        self._update_arrow_color()
        self._position_arrow()
        dlg = getattr(self, "_error_dlg", None)
        w = dlg.width() if dlg is not None else dlg_width
        h = dlg.height() if dlg is not None else dlg_height
        if self._arrow_on_right:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topLeft())
            return (pos.x() - w - 4, self._clamp_dialog_y(pos.y(), h))
        pos = self._err_btn.mapToGlobal(self._err_btn.rect().topRight())
        return (pos.x() + 4, self._clamp_dialog_y(pos.y(), h))

    def _sync_error_dialog_pos(self) -> None:
        dlg = getattr(self, "_error_dlg", None)
        if dlg is None or not dlg.isVisible():
            return
        if self._arrow_on_right:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topLeft())
            dlg.move(pos.x() - dlg.width() - 4, self._clamp_dialog_y(pos.y(), dlg.height()))
        else:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topRight())
            dlg.move(pos.x() + 4, self._clamp_dialog_y(pos.y(), dlg.height()))

    def _show_errors(self) -> None:
        if self._error_dlg is not None and self._error_dlg.isVisible():
            self._error_dlg.raise_()
            self._error_dlg.activateWindow()
            return
        dlg = DeviceErrorDialog(
            self._plc_errors,
            self,
            flip_cb=lambda: self._flip_arrow_and_dialog(360, 260),
        )
        self._error_dlg = dlg
        dlg.show()
        self._sync_error_dialog_pos()

    # ── Toolbar actions ──────────────────────────────────────────────────
    def _on_initialize(self) -> None:
        self._logs.add("INFO", "INITIALIZE requested - connecting devices.")
        self._devices_page.connect_all()
        self._state.set_machine_state(MACHINE_READY)
        if self._initialize.initialized:
            # R300 is ON: the machine is already initialized, send nothing.
            self._logs.add("INFO", "Already initialized - start bit not sent.")
        elif self._initialize.request_initialize():
            self._logs.add("INFO", "INITIALIZE start signal sent to PLC.")
        else:
            self._logs.add(
                "WARN",
                "INITIALIZE start signal not sent (PLC not connected "
                "or a previous request is still in progress).",
            )

    def _on_start(self) -> None:
        if not self._initialize.initialized:
            self._logs.add("WARN", "START ignored - machine is not initialized.")
            return
        if self._run_control.request_start():
            self._devices_page.set_modes_enabled(False)
            self._logs.add(
                "INFO", f"START signal sent to PLC. Mode: {self._state.mode}."
            )
        else:
            self._logs.add(
                "WARN",
                "START signal not sent (already running, PLC not "
                "connected, or a previous request is still in progress).",
            )

    def _on_pause(self) -> None:
        if not self._run_control.running:
            self._logs.add("WARN", "PAUSE ignored - machine is not running.")
            return
        if self._run_control.request_pause():
            self._logs.add("INFO", "PAUSE signal sent to PLC.")
        else:
            self._logs.add(
                "WARN",
                "PAUSE signal not sent (PLC not connected or a previous "
                "request is still in progress).",
            )

    def _on_running_changed(self, running: bool) -> None:
        """Sync the machine state with the PLC running bit R400."""
        self._devices_page.set_modes_enabled(not running)
        if running:
            self._state.set_machine_state(MACHINE_RUNNING)
        elif self._state.machine_state == MACHINE_RUNNING:
            self._state.set_machine_state(MACHINE_PAUSED)

    def _on_final(self) -> None:
        self._logs.add("INFO", "FINAL requested.")
        self._state.set_machine_state(MACHINE_FINISHED)

    def _on_reset(self) -> None:
        if not self._logs_page.logs_saved:
            reply = QMessageBox.question(
                self,
                "Reset Production",
                "Save Logs, Output, and Reject files before resetting?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Cancel:
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._logs_page._save_all()
        self._logs_page.clear_all()
        self._output_cards_seen.clear()
        self._attempted_cards.clear()
        self._bad_card_reasons.clear()
        self._row_modes.clear()
        self._card_results.clear()
        self._logs.add("INFO", "RESET requested.")
        self._state.set_machine_state(MACHINE_IDLE)

    def _on_machine_state(self, machine_state: str) -> None:
        previous = self._last_machine_state
        self._last_machine_state = machine_state
        self._toolbar.apply_state(machine_state)
        active = "+".join(active_device_names(self._state.mode)) or "NONE"
        self._logs.add(
            "STATE",
            f"Machine state: {previous or 'UNKNOWN'} -> {machine_state} "
            f"(mode={self._state.mode} [{active}], "
            f"init={'YES' if self._initialize.initialized else 'NO'}, "
            f"run={'ON' if self._run_control.running else 'OFF'}, "
            f"pause={'ON' if self._run_control.pause_flag else 'OFF'}).",
            "STATE",
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        import os

        folder = getattr(self._controls_page, "_output_folder", "") or os.path.expanduser("~")
        base_name = getattr(self._controls_page, "_data_path", "") or "production"
        self._logs_page.auto_save_all(folder, base_name)
        self._auto_connector.stop()
        self._error_poller.stop()
        self._initialize.stop()
        self._run_control.stop()
        self._speed_measure.stop()
        self._production.stop()
        self._traceability.stop()
        self._testing_page.stop()
        for device in self._devices:
            device.disconnect()
        super().closeEvent(event)
