"""PLC Control page: the card transport station strip.

The machine is drawn as a row of stations from INFEED to REJECTION,
matching the operator's sketch.  Each station box carries the station name
as a tooltip and lights itself from its live PLC bits:

    idle    neutral white   neither bit ON
    good    light green     good bit ON (and bad bit OFF)
    bad     light blue      bad bit ON (stations 01-10)
    bad     light red       bad bit ON (station 11, rejection, before last)
    bad     flashing light red / white
                            bad bit ON (station 12, rejection, last)

Red is reserved for the two rejection stations only; no other station
ever turns red. The station number inside every box is black and bold.

Station n good bit is R1000 + (n - 1), bad bit is R1100 + (n - 1), so the
two contiguous banks are R1000-R1011 and R1100-R1111.  The page polls both
banks every 400 ms while visible and the PLC is connected.  States can
also be set through ``set_station_state`` / ``reset_stations``.

Below the strip are two enable toggles, polled with the strip and written
on a worker thread: COLOR SENSE (LR100) and FLIPPER (LR101).  Each button
shows the real PLC bit (ON/OFF) and toggles it on click; the buttons are
usable only while the PLC is connected and enable bits are known.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..devices import STATUS_CONNECTED, PlcController
from ..plc_trace import CardTraceability, STATION_POSITION_COUNT
from ..plc_transport import (
    WAIT_DEVICE,
    WAIT_DEFAULT_MS,
    WAIT_MAX_MS,
    WAIT_MIN_MS,
    active_devices,
)
from ..theme import set_class, set_flag
from .widgets import Card, SectionLabel, button

#: Transport stations in machine flow order: infeed first, rejection last.
#: The machine physically runs RIGHT to LEFT, so the strip is drawn in
#: reverse: INFEEDER (station 01) on the right, REJECTION BUFFER on the left.
STATIONS: tuple[str, ...] = (
    "INFEEDER",
    "DOUBLE CARD",
    "COLOR SENSE",
    "ATR",
    "FLIPPER",
    "BUFFER",
    "NFC",
    "LASER",
    "BUFFER",
    "OUTFEEDER",
    "REJECTION BUFFER",
    "REJECTION BUFFER",
)

#: Station state values.
STATION_IDLE = "idle"
STATION_GOOD = "good"
STATION_BAD = "bad"
STATION_STATES = (STATION_IDLE, STATION_GOOD, STATION_BAD)

#: Station PLC bit banks: good = R1000+n, bad = R1100+n (n = 0..11).
STATION_COUNT = len(STATIONS)
GOOD_BASE_DEVICE = "R1000"
BAD_BASE_DEVICE = "R1100"

#: Enable toggle bits: COLOR SENSE = LR100, FLIPPER = LR101 (consecutive).
COLOR_SENSE_DEVICE = "LR100"
FLIPPER_DEVICE = "LR101"
ENABLE_BASE_DEVICE = COLOR_SENSE_DEVICE
ENABLES: tuple[tuple[str, str], ...] = (
    ("COLOR SENSE", COLOR_SENSE_DEVICE),
    ("FLIPPER", FLIPPER_DEVICE),
)
POLL_INTERVAL_MS = 400
FLASH_INTERVAL_MS = 450

#: Special red styling for the two rejection-buffer stations (10 and 11).
STATION_ALERT_REJECT = "reject"
STATION_ALERT_REJECT_FLASH = "reject_flash"

#: Legend entries: state, caption, optional alert style.
LEGEND = (
    (STATION_IDLE, "IDLE", ""),
    (STATION_GOOD, "GOOD CARD", ""),
    (STATION_BAD, "BAD CARD", ""),
    (STATION_BAD, "REJECTION", STATION_ALERT_REJECT),
    (STATION_BAD, "FINAL REJECT", STATION_ALERT_REJECT_FLASH),
)


class Station(QFrame):
    """One box of the transport strip; the box itself is the lamp."""

    def __init__(
        self,
        index: int,
        name: str,
        alert: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._index = index
        self._name = name
        self._alert = alert
        self._flash_on = True
        set_class(self, "Station")
        if alert:
            set_flag(self, "station_alert", alert)
        set_flag(self, "flash_on", True)
        self.setMinimumHeight(56)

        tooltip = f"STATION {index + 1:02d} · {name}"
        self.setToolTip(tooltip)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        number = QLabel(f"{index + 1:02d}")
        set_class(number, "StationIndex")
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        number.setToolTip(tooltip)
        layout.addWidget(number)

        # Current card number at this station (PLC-managed rejection
        # stations 11-12 are not numbered by the CPS).
        self._card_label = QLabel("—")
        set_class(self._card_label, "StationCard")
        self._card_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._card_label.setToolTip("Current card number at this station")
        layout.addWidget(self._card_label)

        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(FLASH_INTERVAL_MS)
        self._flash_timer.timeout.connect(self._toggle_flash)

        self.set_state(STATION_IDLE)

    @property
    def name(self) -> str:
        return self._name

    def set_card_number(self, number: int | None) -> None:
        """Show the current card number at this station (``—`` if none)."""
        self._card_label.setText(f"#{number}" if number is not None else "—")

    def set_state(self, state: str) -> None:
        flashing = (
            self._alert == STATION_ALERT_REJECT_FLASH
            and state == STATION_BAD
        )
        if flashing:
            self._flash_on = True
            set_flag(self, "flash_on", True)
            if not self._flash_timer.isActive():
                self._flash_timer.start()
        else:
            self._flash_timer.stop()
            if not self._flash_on:
                self._flash_on = True
                set_flag(self, "flash_on", True)
        set_flag(self, "station_state", state)

    def _toggle_flash(self) -> None:
        self._flash_on = not self._flash_on
        set_flag(self, "flash_on", self._flash_on)


class PlcControlPage(QWidget):
    """Compact station-strip view of the machine transport."""

    log_message = pyqtSignal(str, str)
    _bits_ready = pyqtSignal(object)  # dict with good/bad/enables/waits | error text
    _write_done = pyqtSignal(str, bool, bool, str)  # device, value, ok, error

    def __init__(
        self,
        plc: PlcController,
        parent: QWidget | None = None,
        traceability: CardTraceability | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._traceability = traceability
        self._stations: list[Station] = []
        self._busy = False
        self._last_error = ""
        self._enable_buttons: dict[str, QPushButton] = {}
        self._enable_state: dict[str, bool] = {}
        self._enables_known = False
        self._enable_dirty: set[str] = set()
        self._enable_pending: list[tuple[str, bool]] = []
        self._enable_writer_lock = threading.Lock()
        self._enable_writer_alive = False
        # Wait times (ms) for ATR, NFC, Laser — read from/written to
        # DM50.D / DM52.D / DM54.D.  Values must stay above the NFC
        # bad-result blocking window; unsafe readings are raised to the
        # minimum and written back once.
        self._wait_fields: dict[str, QSpinBox] = {}
        self._wait_values: dict[str, int] = {}
        self._waits_known = False
        self._wait_dirty: set[str] = set()
        self._wait_pending: list[tuple[str, int]] = []
        self._wait_writer_lock = threading.Lock()
        self._wait_writer_alive = False
        self._wait_low_corrected: set[str] = set()

        self._bits_ready.connect(self._on_bits)
        self._write_done.connect(self._on_write_done)
        plc.status_changed.connect(self._on_plc_status)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

        self._build()
        if self._traceability is not None:
            self._traceability.positions_changed.connect(
                self._refresh_card_numbers
            )
        self._refresh_card_numbers()
        self._on_plc_status(plc.NAME, plc.status, plc.detail)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        root.addWidget(SectionLabel("PLC CONTROL"))

        hint = QLabel(
            "INFEED (right) → REJECTION (left) · station number above, "
            "current card number below · light green = good · "
            "light blue = bad · light red = rejection (last station flashes)"
        )
        set_class(hint, "Hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        panel = Card("Panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 10, 12, 10)
        panel_layout.setSpacing(8)

        strip = QFrame()
        set_class(strip, "StationStrip")
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(0)
        # Physical layout: the card starts at the right (infeed) and moves
        # left, so station 01 is drawn rightmost.
        by_flow_index: dict[int, Station] = {}
        for position, flow_index in enumerate(reversed(range(len(STATIONS)))):
            alert = ""
            if flow_index == STATION_COUNT - 2:
                alert = STATION_ALERT_REJECT
            elif flow_index == STATION_COUNT - 1:
                alert = STATION_ALERT_REJECT_FLASH
            station = Station(flow_index, STATIONS[flow_index], alert)
            if position == len(STATIONS) - 1:
                set_flag(station, "last", True)
            strip_layout.addWidget(station, stretch=1)
            by_flow_index[flow_index] = station
        self._stations = [by_flow_index[i] for i in range(len(STATIONS))]
        panel_layout.addWidget(strip)

        # Legend
        legend_row = QHBoxLayout()
        legend_row.setSpacing(10)
        legend_row.addStretch(1)
        for state, caption, alert in LEGEND:
            swatch = QFrame()
            set_class(swatch, "StationSwatch")
            set_flag(swatch, "station_state", state)
            if alert:
                set_flag(swatch, "station_alert", alert)
            swatch.setFixedSize(18, 12)
            text = QLabel(caption)
            set_class(text, "Hint")
            legend_row.addWidget(swatch)
            legend_row.addWidget(text)
            legend_row.addSpacing(14)
        legend_row.addStretch(1)
        panel_layout.addLayout(legend_row)

        root.addWidget(panel)

        # Enable toggles: COLOR SENSE (LR100) and FLIPPER (LR101).
        enable_panel = Card("Panel")
        enable_panel.setStyleSheet(
            "Card { border-radius: 14px; } Card QPushButton { border-radius: 10px; }"
        )
        enable_layout = QVBoxLayout(enable_panel)
        enable_layout.setContentsMargins(12, 10, 12, 10)
        enable_layout.setSpacing(8)

        enable_title = QLabel("ENABLES")
        set_class(enable_title, "PanelTitle")
        enable_layout.addWidget(enable_title)

        enable_row = QHBoxLayout()
        enable_row.setSpacing(12)
        for label, device in ENABLES:
            btn = button(f"{label} · OFF", "ManualButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, d=device: self._on_enable_clicked(d)
            )
            self._enable_buttons[device] = btn
            self._enable_state[device] = False
            enable_row.addWidget(btn, stretch=1)
        enable_layout.addLayout(enable_row)
        root.addWidget(enable_panel)

        # Wait times: ATR, NFC, Laser (1 ms unit, strictly above the 3 s
        # NFC bad-result blocking window, max 10 s = 10000).
        wait_panel = Card("Panel")
        wait_panel.setStyleSheet(
            "Card { border-radius: 14px; } Card QSpinBox { border-radius: 10px; }"
        )
        wait_layout = QVBoxLayout(wait_panel)
        wait_layout.setContentsMargins(12, 10, 12, 10)
        wait_layout.setSpacing(8)

        wait_title = QLabel("DEVICE WAIT TIMES")
        set_class(wait_title, "PanelTitle")
        wait_layout.addWidget(wait_title)

        wait_row = QHBoxLayout()
        wait_row.setSpacing(16)
        for name in ("atr", "nfc", "laser"):
            label = name.upper()
            spin = QSpinBox()
            set_class(spin, "DeviceInput")
            spin.setRange(WAIT_MIN_MS, WAIT_MAX_MS)
            spin.setValue(WAIT_DEFAULT_MS)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setSuffix(" ms")
            spin.valueChanged.connect(
                lambda _v, d=name: self._on_wait_changed(d, _v)
            )
            self._wait_fields[name] = spin
            self._wait_values[name] = WAIT_DEFAULT_MS
            wait_row.addWidget(QLabel(f"{label} wait"))
            wait_row.addWidget(spin, stretch=1)
        wait_layout.addLayout(wait_row)
        root.addWidget(wait_panel)

        root.addStretch(1)

    def _refresh_card_numbers(self) -> None:
        """Show the traceability card number in each station box."""
        trace = self._traceability
        for index, station in enumerate(self._stations):
            number: int | None = None
            if trace is not None and index < STATION_POSITION_COUNT:
                number = trace.card_number_at(index + 1)
            station.set_card_number(number)

    # ── Polling (live station good/bad bits from the PLC) ───────────────
    def _poll(self) -> None:
        if self._busy or self._plc.status != STATUS_CONNECTED:
            return
        if not self.isVisible() or self.window().isMinimized():
            return
        self._busy = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            good = self._plc.read_bits(GOOD_BASE_DEVICE, STATION_COUNT)
            bad = self._plc.read_bits(BAD_BASE_DEVICE, STATION_COUNT)
            enables = self._plc.read_bits(ENABLE_BASE_DEVICE, len(ENABLES))
            waits = {
                name: self._plc.read_device(WAIT_DEVICE[name])
                for name in ("atr", "nfc", "laser")
            }
        except Exception as exc:
            self._bits_ready.emit(str(exc))
            return
        self._bits_ready.emit(
            {"good": good, "bad": bad, "enables": enables, "waits": waits}
        )

    def _on_bits(self, payload: object) -> None:
        self._busy = False
        if isinstance(payload, str):
            if payload != self._last_error:
                self._last_error = payload
                self.log_message.emit(
                    "ERROR", f"PLC control read failed: {payload}"
                )
            self.reset_stations()
            self._enables_known = False
            self._waits_known = False
            self._update_enable_enabled()
            self._update_wait_enabled()
            return
        self._last_error = ""
        if self._plc.status != STATUS_CONNECTED:
            self.reset_stations()
            self._enables_known = False
            self._waits_known = False
            self._update_enable_enabled()
            self._update_wait_enabled()
            return
        data = payload  # type: ignore[attr-defined]
        good, bad = data["good"], data["bad"]
        for index in range(STATION_COUNT):
            if bad[index]:
                state = STATION_BAD
            elif good[index]:
                state = STATION_GOOD
            else:
                state = STATION_IDLE
            self._stations[index].set_state(state)
        if "enables" in data:
            self._enables_known = True
            for (label, device), on in zip(ENABLES, data["enables"]):
                self._enable_state[device] = bool(on)
                if device not in self._enable_dirty:
                    self._apply_enable_state(device, bool(on))
            self._update_enable_enabled()
        if "waits" in data:
            self._waits_known = True
            for name, value in data["waits"].items():
                raw_ms = int(value)
                ms = max(WAIT_MIN_MS, min(WAIT_MAX_MS, raw_ms))
                self._wait_values[name] = ms
                if raw_ms >= WAIT_MIN_MS:
                    self._wait_low_corrected.discard(name)
                if name not in self._wait_dirty:
                    self._apply_wait_state(name, ms)
                    if (
                        raw_ms < WAIT_MIN_MS
                        and name not in self._wait_low_corrected
                    ):
                        # Never leave a wait time below the NFC BAD-result
                        # blocking window: raise it to the safe minimum and
                        # write that minimum back to the PLC once.
                        self._wait_low_corrected.add(name)
                        self.log_message.emit(
                            "WARN",
                            f"{self._wait_label(name)} wait time was below "
                            f"the safe minimum ({WAIT_MIN_MS} ms); set to "
                            f"{WAIT_MIN_MS} ms.",
                        )
                        self._queue_wait(name, WAIT_MIN_MS)
            self._update_wait_enabled()

    # ── Enable toggles (COLOR SENSE / FLIPPER) ───────────────────────────
    def _enable_label(self, device: str) -> str:
        return next(label for label, d in ENABLES if d == device)

    def _apply_enable_state(self, device: str, on: bool) -> None:
        btn = self._enable_buttons[device]
        btn.blockSignals(True)
        btn.setChecked(on)
        btn.blockSignals(False)
        btn.setText(f"{self._enable_label(device)} · {'ON' if on else 'OFF'}")

    def _update_enable_enabled(self) -> None:
        enabled = self._plc.status == STATUS_CONNECTED and self._enables_known
        for btn in self._enable_buttons.values():
            btn.setEnabled(enabled)

    def _on_enable_clicked(self, device: str) -> None:
        btn = self._enable_buttons[device]
        on = btn.isChecked()
        if self._plc.status != STATUS_CONNECTED or not self._enables_known:
            self._apply_enable_state(device, self._enable_state.get(device, False))
            return
        # Optimistic text; the poll (or a failed-write revert) corrects it.
        btn.setText(f"{self._enable_label(device)} · {'ON' if on else 'OFF'}")
        self._queue_enable(device, on)

    def _queue_enable(self, device: str, on: bool) -> None:
        self._enable_dirty.add(device)
        with self._enable_writer_lock:
            self._enable_pending.append((device, on))
            if not self._enable_writer_alive:
                self._enable_writer_alive = True
                threading.Thread(target=self._enable_write_loop, daemon=True).start()

    def _enable_write_loop(self) -> None:
        """Apply queued enable writes in order, one at a time (worker)."""
        while True:
            with self._enable_writer_lock:
                if not self._enable_pending:
                    self._enable_writer_alive = False
                    return
                device, on = self._enable_pending.pop(0)
            try:
                self._plc.write_device(device, on)
            except Exception as exc:
                self._write_done.emit(device, on, False, str(exc))
            else:
                self._write_done.emit(device, on, True, "")

    def _on_write_done(self, device: str, value: object, ok: bool, error: str) -> None:
        # Wait-time writes: device is a name like "atr", value is ms (int).
        if device in self._wait_fields:
            self._on_wait_done(device, int(value), ok, error)
            return
        # Enable writes: device is like "LR100", value is bool.
        with self._enable_writer_lock:
            still_pending = any(d == device for d, _ in self._enable_pending)
        if not still_pending:
            self._enable_dirty.discard(device)
        if ok:
            self._enable_state[device] = bool(value)
            return
        self.log_message.emit(
            "ERROR",
            f"PLC write failed ({self._enable_label(device)}): {error}",
        )
        # Revert to the last state the PLC actually reported.
        self._apply_enable_state(device, self._enable_state.get(device, False))

    # ── Wait times (ATR / NFC / Laser at DM50.D / DM52.D / DM54.D) ─────────
    def _wait_label(self, name: str) -> str:
        return name.upper()

    def _apply_wait_state(self, name: str, ms: int) -> None:
        field = self._wait_fields[name]
        field.blockSignals(True)
        field.setValue(ms)
        field.blockSignals(False)

    def _update_wait_enabled(self) -> None:
        enabled = self._plc.status == STATUS_CONNECTED and self._waits_known
        for field in self._wait_fields.values():
            field.setEnabled(enabled)

    def _on_wait_changed(self, name: str, ms: int) -> None:
        if ms < WAIT_MIN_MS:
            ms = WAIT_MIN_MS
            self._apply_wait_state(name, ms)
        if self._plc.status != STATUS_CONNECTED or not self._waits_known:
            self._apply_wait_state(name, self._wait_values.get(name, ms))
            return
        self._wait_values[name] = ms
        self._queue_wait(name, ms)

    def _queue_wait(self, name: str, ms: int) -> None:
        self._wait_dirty.add(name)
        with self._wait_writer_lock:
            self._wait_pending.append((name, ms))
            if not self._wait_writer_alive:
                self._wait_writer_alive = True
                threading.Thread(
                    target=self._wait_write_loop, daemon=True
                ).start()

    def _wait_write_loop(self) -> None:
        """Apply queued wait-time writes in order, one at a time (worker)."""
        while True:
            with self._wait_writer_lock:
                if not self._wait_pending:
                    self._wait_writer_alive = False
                    return
                name, ms = self._wait_pending.pop(0)
            try:
                self._plc.write_device(WAIT_DEVICE[name], ms)
            except Exception as exc:
                self._write_done.emit(name, ms, False, str(exc))
            else:
                self._write_done.emit(name, ms, True, "")

    def _on_wait_done(self, name: str, ms: int, ok: bool, error: str) -> None:
        with self._wait_writer_lock:
            still_pending = any(d == name for d, _ in self._wait_pending)
        if not still_pending:
            self._wait_dirty.discard(name)
        if ok:
            self._wait_values[name] = ms
            return
        self.log_message.emit(
            "ERROR",
            f"PLC write failed ({self._wait_label(name)} wait): {error}",
        )
        # Revert to the last value the PLC actually reported.
        self._apply_wait_state(name, self._wait_values.get(name, ms))

    def _on_plc_status(self, name: str, status: str, detail: str) -> None:
        if status != STATUS_CONNECTED:
            self.reset_stations()
            self._enables_known = False
            self._waits_known = False
            self._wait_low_corrected.clear()
            for device in self._enable_buttons:
                self._apply_enable_state(device, False)
            for name in self._wait_fields:
                self._apply_wait_state(name, WAIT_DEFAULT_MS)
        self._update_enable_enabled()
        self._update_wait_enabled()

    # ── Public API (manual/override state setting) ────────────────────────
    def set_station_state(self, index: int, state: str) -> None:
        """Set one station's state (idle / good / bad)."""
        if not 0 <= index < len(self._stations):
            raise IndexError(f"station index out of range: {index}")
        if state not in STATION_STATES:
            raise ValueError(f"unknown station state: {state!r}")
        self._stations[index].set_state(state)

    def reset_stations(self) -> None:
        """Return every station to idle."""
        for station in self._stations:
            station.set_state(STATION_IDLE)
