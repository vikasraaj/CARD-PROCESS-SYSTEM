"""Machine toolbar: INITIALIZE / START / PAUSE / FINAL / RESET + speed.

The toolbar is self-contained: it owns the button enable matrix for the
current machine state and emits intent signals.  It never calls the window
or the devices directly (dependency inversion).
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
)

from ..state import (
    MACHINE_FINISHED,
    MACHINE_IDLE,
    MACHINE_PAUSED,
    MACHINE_READY,
    MACHINE_RUNNING,
)
from ..theme import set_class, set_flag
from .widgets import button

#: Which toolbar buttons are enabled in each machine state.
_ENABLED = {
    MACHINE_IDLE:     {"initialize", "reset"},
    MACHINE_READY:    {"initialize", "start", "empty", "final", "reset"},
    MACHINE_RUNNING:  {"pause", "empty", "final"},
    MACHINE_PAUSED:   {"start", "empty", "final", "reset"},
    MACHINE_FINISHED: {"initialize", "empty", "reset"},
}


class Toolbar(QFrame):
    initialize_requested = pyqtSignal()
    start_requested = pyqtSignal()
    pause_requested = pyqtSignal()
    final_requested = pyqtSignal()
    reset_requested = pyqtSignal()
    speed_changed = pyqtSignal(int)
    admin_login_requested = pyqtSignal()
    empty_requested = pyqtSignal()  # EMPTY MACHINE (R415) — eject all cards from belt

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._machine_state = MACHINE_IDLE
        self._initialized = False
        self._initializing = False
        self._running = False
        self._pause_flag = False
        set_class(self, "Toolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setSpacing(8)

        self._buttons: dict[str, QPushButton] = {}
        specs = [
            ("initialize", "INITIALIZE", self.initialize_requested, "danger"),
            ("empty", "EMPTY", self.empty_requested, "danger"),
            ("start", "START", self.start_requested, "start"),
            ("pause", "PAUSE", self.pause_requested, None),
            ("final", "FINAL", self.final_requested, None),
            ("reset", "RESET", self.reset_requested, "danger"),
        ]
        for key, text, signal, tone in specs:
            btn = button(text, "ToolButton")
            if tone is not None:
                btn.setProperty("tone", tone)
            btn.clicked.connect(signal)
            layout.addWidget(btn, stretch=1)
            self._buttons[key] = btn

        # ── SPEED box ───────────────────────────────────────────────────
        speed_box = QFrame()
        set_class(speed_box, "SpeedBox")
        speed_layout = QHBoxLayout(speed_box)
        speed_layout.setContentsMargins(12, 4, 8, 4)
        speed_layout.setSpacing(8)

        speed_label = QLabel("SPEED :")
        self._speed_input = QSpinBox()
        set_class(self._speed_input, "SpeedInput")
        self._speed_input.setRange(0, 9999)
        self._speed_input.setValue(0)
        self._speed_input.setButtonSymbols(
            QAbstractSpinBox.ButtonSymbols.NoButtons
        )
        self._speed_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._speed_input.valueChanged.connect(self.speed_changed)

        speed_layout.addWidget(speed_label)
        speed_layout.addWidget(self._speed_input, stretch=1)
        layout.addWidget(speed_box, stretch=1)

        self._admin_btn = button("LOGIN", "ToolButton")
        self._admin_btn.setStyleSheet("color: #000000;")
        self._admin_btn.clicked.connect(self.admin_login_requested)
        layout.addWidget(self._admin_btn, stretch=1)

    def speed(self) -> int:
        return self._speed_input.value()

    def set_speed_value(self, value: int) -> None:
        """Show the measured machine speed (also updates application state)."""
        self._speed_input.setValue(max(0, min(9999, int(value))))

    def apply_state(self, machine_state: str) -> None:
        self._machine_state = machine_state
        if machine_state != "RUNNING":
            self._speed_input.setValue(0)
        enabled = _ENABLED.get(machine_state, set())
        for key, btn in self._buttons.items():
            btn.setEnabled(key in enabled)
        self._refresh_initialize_button()
        self._refresh_run_buttons()

    def set_initialized(self, initialized: bool) -> None:
        """Reflect the PLC initialized bit R300 on the INITIALIZE button.

        INITIALIZED + green while R300 is ON.
        """
        self._initialized = initialized
        self._refresh_initialize_button()
        self._refresh_run_buttons()

    def set_initializing(self, initializing: bool) -> None:
        """Reflect the PLC initializing bit R301 on the INITIALIZE button.

        INITIALIZING… + amber while R301 is ON (R300 still OFF); never
        clickable until R300 comes ON (green) or R301 drops (red).
        """
        self._initializing = initializing
        self._refresh_initialize_button()

    def set_running(self, running: bool) -> None:
        """Reflect the PLC running bit R400 on START/PAUSE clickability."""
        self._running = running
        self._refresh_run_buttons()
        self._refresh_initialize_button()

    def set_pause_flag(self, pause_flag: bool) -> None:
        """Reflect the PLC pause-flag bit B01 on the PAUSE button color.

        PAUSE is yellow when B01 is ON (paused), light blue when B01 is OFF.
        """
        self._pause_flag = pause_flag
        self._refresh_run_buttons()

    def _refresh_run_buttons(self) -> None:
        # START: enabled when initialized and not running normally
        # (R400 ON with B01 OFF).  When paused (R400 ON with B01 ON),
        # START resumes the machine — allowed even though machine_state
        # is MACHINE_RUNNING while R400 is still ON.
        start_enabled = (
            self._initialized
            and (not self._running or self._pause_flag)
            and (self._machine_state in (MACHINE_READY, MACHINE_PAUSED) or self._pause_flag)
        )
        self._buttons["start"].setEnabled(start_enabled)

        # PAUSE: enabled when running (R400 ON).
        # Color: yellow (warning) when B01 ON, light blue (info) when OFF.
        self._buttons["pause"].setEnabled(self._running)
        if self._running:
            set_flag(
                self._buttons["pause"],
                "tone",
                "warning" if self._pause_flag else "info",
            )
        else:
            set_flag(self._buttons["pause"], "tone", "info")

    def _refresh_initialize_button(self) -> None:
        btn = self._buttons["initialize"]
        state_allows = "initialize" in _ENABLED.get(self._machine_state, set())
        if self._initialized:
            # R300 ON -> purple when RUNNING, blue when INITIALIZED (not running).
            btn.setText("INITIALIZED")
            set_flag(btn, "tone", "start")
            if self._running:
                btn.setStyleSheet(
                    "background-color: #7c3aed; color: #ffffff; border: 1px solid #7c3aed; font-weight: bold;"
                )
            else:
                btn.setStyleSheet(
                    "background-color: #1d4ed8; color: #ffffff; border: 1px solid #1d4ed8; font-weight: bold;"
                )
            btn.setEnabled(False)
        elif self._initializing:
            # R301 ON (R300 OFF) -> amber INITIALIZING…, never clickable
            # until R300 comes ON or R301 drops.
            btn.setText("INITIALIZING…")
            btn.setStyleSheet("")
            set_flag(btn, "tone", "warning")
            btn.setEnabled(False)
        else:
            btn.setStyleSheet("")
            # Neither -> red INITIALIZE, clickable when the machine state
            # allows it (IDLE / READY / FINISHED per the enable matrix).
            btn.setText("INITIALIZE")
            set_flag(btn, "tone", "danger")
            btn.setEnabled(state_allows)
