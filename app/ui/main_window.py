"""Main application window.

Assembles the tab bar, machine toolbar, page stack and errors panel, and
wires the device layer to them.  This is the composition root of the UI:
pages and widgets stay unaware of each other.
"""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import Qt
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
    STATUS_ERROR,
    ContactReader,
    LaserController,
    NfcReader,
    PlcController,
)
from ..auto_connect import AutoConnector
from ..initialize import PlcInitializeController
from ..mode_lamps import ModeLampController
from ..plc_errors import PlcErrorPoller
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
    "LOGS",
    "PRODUCTION",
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


class _ErrorArrowButton(QPushButton):
    """Draggable red arrow tab that can be moved up/down along the edge."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("▸", parent)
        self.setFixedSize(20, 48)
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
                max_y = max(0, self.parentWidget().height() - self.height())
                new_y = max(0, min(max_y, self._btn_start_y + dy))
                self.move(self.x(), new_y)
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
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}  ·  v{APP_VERSION}")

        self._state = AppState(self)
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

        self._build()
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
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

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
        self._plc_control_page = PlcControlPage(self._plc)
        self._stack.addWidget(_scrollable(self._plc_control_page))
        self._controls_page = ControlsPage()
        self._stack.addWidget(_scrollable(self._controls_page))
        self._logs_page = LogsPage()
        self._stack.addWidget(_scrollable(self._logs_page))
        for title in TAB_TITLES[7:]:
            self._stack.addWidget(PlaceholderPage(title))

        self._errors: list[str] = []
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

        self._err_btn = _ErrorArrowButton(self._stack_host)
        self._err_btn.move(0, 36)
        self._err_btn.setToolTip("View PLC errors (drag up/down to move)")
        self._err_btn.clicked.connect(self._show_errors)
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

        self._toolbar.initialize_requested.connect(self._on_initialize)
        self._toolbar.start_requested.connect(self._on_start)
        self._toolbar.pause_requested.connect(self._on_pause)
        self._toolbar.final_requested.connect(self._on_final)
        self._toolbar.reset_requested.connect(self._on_reset)
        self._toolbar.speed_changed.connect(self._state.set_speed)
        self._toolbar.admin_login_requested.connect(self._on_admin_login)
        self._testing_page.log_message.connect(self._on_device_logged)

        self._state.machine_state_changed.connect(self._on_machine_state)
        self._state.mode_changed.connect(
            lambda mode: self._logs.add("INFO", f"Working mode: {mode}")
        )
        self._mode_lamps.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._mode_lamps.mode_synced.connect(
            lambda mode: self._logs.add(
                "INFO", f"Working mode read from PLC: {mode}"
            )
        )
        self._error_poller.error_raised.connect(self._on_plc_error_raised)
        self._error_poller.error_cleared.connect(self._on_plc_error_cleared)
        self._error_poller.read_failed.connect(
            lambda text: self._logs.add("ERROR", f"PLC error read failed: {text}")
        )
        self._initialize.state_changed.connect(self._toolbar.set_initialized)
        self._initialize.state_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "INITIALIZED", "ON" if on else "OFF"
            )
        )
        self._initialize.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._run_control.running_changed.connect(self._toolbar.set_running)
        self._run_control.running_changed.connect(self._on_running_changed)
        self._run_control.running_changed.connect(
            lambda on: self._logs_page.add_plc_exchange(
                "RUNNING", "ON" if on else "OFF"
            )
        )
        self._run_control.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )
        self._speed_measure.speed_changed.connect(self._toolbar.set_speed_value)
        self._speed_measure.failed.connect(
            lambda message: self._logs.add("ERROR", message)
        )

        for device in self._devices:
            device.logged.connect(self._logs.add)
        self._devices_page.log_message.connect(self._logs.add)
        self._testing_page.log_message.connect(self._logs.add)
        self._plc_io_page.log_message.connect(self._logs.add)
        self._plc_manual_page.log_message.connect(self._logs.add)
        self._plc_control_page.log_message.connect(self._logs.add)
        self._controls_page.log_message.connect(self._logs.add)
        self._testing_page._row.connect(self._on_exchange_row)

        self._toolbar.apply_state(self._state.machine_state)
        self._logs.add("INFO", f"{APP_NAME} v{APP_VERSION} ready.")
        self._auto_connector.start()

    def _on_plc_error_raised(self, name: str, device: str) -> None:
        self._logs.add("ERROR", name)
        self._record_error(name)
        self._logs_page.add_plc_exchange(name, "ERROR")

    def _on_plc_error_cleared(self, name: str, device: str) -> None:
        self._logs.add("OK", f"{name} cleared")
        self._logs_page.add_plc_exchange(name, "OK")

    def _on_exchange_row(self, ts, device, command, response, status) -> None:
        """Mirror device-testing exchanges into the LOGS page panels."""
        if device == "PLC CONTROLLER":
            self._logs_page.add_plc_exchange(command, response, ts)
        elif device == "LASER CONTROLLER":
            self._logs_page.add_laser_transaction(
                "OUT", f"{command} {response}".strip(), ts
            )

    def _on_admin_login(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Admin Login")
        dlg.setFixedSize(320, 170)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        user_edit = QLineEdit()
        user_edit.setPlaceholderText("Username")
        layout.addWidget(user_edit)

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
            if user_edit.text().strip() == "admin" and pass_edit.text() in ("admin", "1234"):
                QMessageBox.information(dlg, "Admin Login", "Logged in as Admin.")
                dlg.accept()
            else:
                QMessageBox.warning(dlg, "Admin Login", "Invalid username or password.")

        login_btn.clicked.connect(_try_login)
        btn_row.addWidget(login_btn)
        layout.addLayout(btn_row)
        dlg.exec()

    def _on_device_status(self, name: str, status: str, detail: str) -> None:
        if status == STATUS_ERROR and detail:
            self._record_error(f"{name}: {detail}")

    def _on_device_logged(self, level: str, message: str) -> None:
        if level.upper() == "ERROR":
            self._record_error(message)

    def _record_error(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        entry = f"[{stamp}] {message}"
        upper = message.upper()
        if "CONTACT" in upper:
            if not self._contact_errors or not self._contact_errors[-1].endswith(message):
                self._contact_errors.append(entry)
        elif "NFC" in upper:
            if not self._nfc_errors or not self._nfc_errors[-1].endswith(message):
                self._nfc_errors.append(entry)
        else:
            if not self._errors or not self._errors[-1].endswith(message):
                self._errors.append(entry)
        total = len(self._errors) + len(self._contact_errors) + len(self._nfc_errors)
        self._err_btn.setToolTip(f"View PLC errors ({total})")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_arrow()

    def _position_arrow(self) -> None:
        if not hasattr(self, "_err_btn"):
            return
        max_y = max(0, self._stack_host.height() - self._err_btn.height())
        y = max(0, min(max_y, self._err_btn.y()))
        x = max(0, self._stack_host.width() - self._err_btn.width()) if self._arrow_on_right else 0
        self._err_btn.move(x, y)

    def _apply_arrow_style(self) -> None:
        if self._arrow_on_right:
            self._err_btn.setText("◂")
            radius = "border-top-left-radius: 4px; border-bottom-left-radius: 4px;"
        else:
            self._err_btn.setText("▸")
            radius = "border-top-right-radius: 4px; border-bottom-right-radius: 4px;"
        self._err_btn.setStyleSheet(
            "QPushButton { border: none; background: #d92d20; color: #ffffff; "
            f"font-size: 13px; font-weight: bold; {radius} }}"
            "QPushButton:hover { background: #b42318; }"
        )

    def _clamp_dialog_y(self, y: int, dlg_height: int) -> int:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return y
        avail = screen.availableGeometry()
        return max(avail.top() + 8, min(y, avail.bottom() - dlg_height - 44))

    def _flip_arrow_and_dialog(self, dlg_width: int, dlg_height: int = 260) -> tuple[int, int]:
        self._arrow_on_right = not self._arrow_on_right
        self._apply_arrow_style()
        self._position_arrow()
        if self._arrow_on_right:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topLeft())
            return (pos.x() - dlg_width - 4, self._clamp_dialog_y(pos.y(), dlg_height))
        pos = self._err_btn.mapToGlobal(self._err_btn.rect().topRight())
        return (pos.x() + 4, self._clamp_dialog_y(pos.y(), dlg_height))

    def _show_errors(self) -> None:
        dlg = DeviceErrorDialog(
            self._errors,
            self._contact_errors,
            self._nfc_errors,
            self,
            flip_cb=lambda: self._flip_arrow_and_dialog(360, 260),
        )
        if self._arrow_on_right:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topLeft())
            dlg.move(pos.x() - dlg.width() - 4, self._clamp_dialog_y(pos.y(), dlg.height()))
        else:
            pos = self._err_btn.mapToGlobal(self._err_btn.rect().topRight())
            dlg.move(pos.x() + 4, self._clamp_dialog_y(pos.y(), dlg.height()))
        dlg.exec()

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
        if running:
            self._state.set_machine_state(MACHINE_RUNNING)
        elif self._state.machine_state == MACHINE_RUNNING:
            self._state.set_machine_state(MACHINE_PAUSED)

    def _on_final(self) -> None:
        self._logs.add("INFO", "FINAL requested.")
        self._state.set_machine_state(MACHINE_FINISHED)

    def _on_reset(self) -> None:
        self._logs.add("INFO", "RESET requested.")
        self._state.set_machine_state(MACHINE_IDLE)

    def _on_machine_state(self, machine_state: str) -> None:
        self._toolbar.apply_state(machine_state)
        self._logs.add("INFO", f"Machine state: {machine_state}")

    # ── Lifecycle ─────────────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._auto_connector.stop()
        self._error_poller.stop()
        self._initialize.stop()
        self._run_control.stop()
        self._speed_measure.stop()
        self._testing_page.stop()
        for device in self._devices:
            device.disconnect()
        super().closeEvent(event)
