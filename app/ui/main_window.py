"""Main application window.

Assembles the tab bar, machine toolbar, page stack and errors panel, and
wires the device layer to them.  This is the composition root of the UI:
pages and widgets stay unaware of each other.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QMainWindow,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..devices import (
    ContactReader,
    LaserController,
    NfcReader,
    PlcController,
)
from ..auto_connect import AutoConnector
from ..mode_lamps import ModeLampController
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
from .devices_modes import DevicesModesPage
from .log_panel import LogPanel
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

        self._build()
        self._wire()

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
        for title in TAB_TITLES[5:]:
            self._stack.addWidget(PlaceholderPage(title))
        root.addWidget(self._stack, stretch=1)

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

        for device in self._devices:
            device.logged.connect(self._logs.add)
        self._devices_page.log_message.connect(self._logs.add)
        self._testing_page.log_message.connect(self._logs.add)
        self._plc_io_page.log_message.connect(self._logs.add)
        self._plc_manual_page.log_message.connect(self._logs.add)
        self._plc_control_page.log_message.connect(self._logs.add)

        self._toolbar.apply_state(self._state.machine_state)
        self._logs.add("INFO", f"{APP_NAME} v{APP_VERSION} ready.")
        self._auto_connector.start()

    # ── Toolbar actions ──────────────────────────────────────────────────
    def _on_initialize(self) -> None:
        self._logs.add("INFO", "INITIALIZE requested — connecting devices.")
        self._devices_page.connect_all()
        self._state.set_machine_state(MACHINE_READY)

    def _on_start(self) -> None:
        self._logs.add("INFO", f"START requested. Mode: {self._state.mode}.")
        self._state.set_machine_state(MACHINE_RUNNING)

    def _on_pause(self) -> None:
        self._logs.add("WARN", "PAUSE requested.")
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
        self._testing_page.stop()
        for device in self._devices:
            device.disconnect()
        super().closeEvent(event)
