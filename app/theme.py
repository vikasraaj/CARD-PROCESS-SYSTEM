"""Central palette and stylesheet for the Card Process System UI.

Every colour, border and font size used by the window lives here, so the
look stays consistent: widgets are styled through a ``class`` property
(see :func:`set_class`), never with per-widget ad-hoc stylesheets.

The scheme is blue and grey (matching the Techware logo).  Colour still
carries meaning:
    accent / connected   blue      active, connected
    waiting              grey      listening or connecting
    error                red       failures (always also written to the log)
"""

from __future__ import annotations

from PyQt6.QtWidgets import QWidget

# ── Palette ────────────────────────────────────────────────────────────────────
PALETTE: dict[str, str] = {
    "bg":             "#e9edf3",
    "panel":          "#ffffff",
    "panel_alt":      "#f2f5f9",
    "border":         "#2c3e50",
    "border_soft":    "#b8c4d0",
    "text":           "#1d2b3a",
    "text_muted":     "#5b6b7c",
    "accent":         "#1d5fa8",
    "accent_strong":  "#164a85",
    "accent_soft":    "#e3edf9",
    "connected":      "#157a3c",
    "connected_strong": "#0f5f2d",
    "connected_soft": "#e6f4ea",
    "waiting":        "#5b6b7c",
    "waiting_soft":   "#eef1f5",
    "warning":        "#d99a00",
    "warning_strong": "#b87d00",
    "warning_soft":   "#fff4e0",
    "error":          "#b53a2f",
    "error_strong":   "#8f2a22",
    "error_soft":     "#fbe8e6",
    "button":         "#ffffff",
    "button_hover":   "#eef3f9",
    "button_press":   "#dde6f0",
    "disabled_bg":    "#f2f4f7",
    "disabled_text":  "#a8b3bf",
    "black":          "#000000",
    # Light station colours (black bold numbers stay readable on these):
    # red is reserved for the rejection stations only.
    "station_good":   "#b7e1c1",
    "station_bad":    "#b3d4f5",
    "station_reject": "#f4b8b1",
    # LIVE OUTPUT DATA row colours (black text stays readable on all three):
    # green = data finished, blue = under process, red = rejected.
    "row_finished":   "#b7e1c1",
    "row_processing": "#b3d4f5",
    "row_rejected":   "#f4b8b1",
}

# ── Property helpers ──────────────────────────────────────────────────────────

def set_class(widget: QWidget, name: str) -> None:
    """Set the QSS ``class`` property and repolish the widget."""
    widget.setProperty("class", name)
    _repolish(widget)


def set_status(widget: QWidget, status: str) -> None:
    """Set the QSS ``status`` property (connected/waiting/error/...) and repolish."""
    widget.setProperty("status", status)
    _repolish(widget)


def set_flag(widget: QWidget, name: str, value) -> None:
    """Set a boolean/text QSS property and repolish the widget."""
    widget.setProperty(name, value)
    _repolish(widget)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


# ── Stylesheet ────────────────────────────────────────────────────────────────
# Written as a template with $token placeholders so the palette stays the
# single source of truth. Longest tokens are substituted first.

_QSS_TEMPLATE = """
* {
    font-family: "Segoe UI";
    outline: none;
}

QWidget {
    background: $bg;
    color: $text;
    font-size: 13px;
}

QMainWindow, QWidget#CentralWidget {
    background: $bg;
}

QLabel {
    background: transparent;
    border: none;
}

/* ── Tab bar ─────────────────────────────────────────────────────────────── */

QFrame[class="TabBar"] {
    background: $panel;
    border: 2px solid $border;
}

QPushButton[class="Tab"] {
    background: $panel;
    border: none;
    border-right: 1px solid $border_soft;
    padding: 8px 4px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 1px;
    color: $text_muted;
}

QPushButton[class="Tab"]:hover {
    background: $button_hover;
    color: $text;
}

QPushButton[class="Tab"]:checked {
    background: $accent_soft;
    color: $accent;
    border: 2px solid $accent;
    font-weight: 700;
}

QPushButton[class="Tab"][last="true"] {
    border-right: none;
}

/* ── Toolbar ─────────────────────────────────────────────────────────────── */

QFrame[class="Toolbar"] {
    background: transparent;
    border: none;
    border-bottom: 2px solid $border;
}

QPushButton[class="ToolButton"] {
    background: $button;
    border: 2px solid $border;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    min-height: 22px;
}

QPushButton[class="ToolButton"]:hover {
    background: $button_hover;
}

QPushButton[class="ToolButton"]:pressed {
    background: $button_press;
}

QPushButton[class="ToolButton"]:disabled {
    color: $disabled_text;
    border-color: $border_soft;
    background: $disabled_bg;
}

QPushButton[class="ToolButton"][tone="start"] {
    background: $connected;
    border-color: $connected;
    color: $panel;
}

QPushButton[class="ToolButton"][tone="start"]:hover {
    background: $connected_strong;
    border-color: $connected_strong;
}

QPushButton[class="ToolButton"][tone="start"]:pressed {
    background: $connected_strong;
}

QPushButton[class="ToolButton"][tone="start"]:disabled {
    background: $disabled_bg;
    border-color: $border_soft;
    color: $disabled_text;
}

QPushButton[class="ToolButton"][tone="info"] {
    border-color: $accent;
    color: $accent;
}

QPushButton[class="ToolButton"][tone="info"]:hover {
    background: $accent_soft;
}

QPushButton[class="ToolButton"][tone="danger"] {
    border-color: $error;
    color: $error;
}

QPushButton[class="ToolButton"][tone="danger"]:hover {
    background: $error_soft;
}

QPushButton[class="ToolButton"][tone="warning"] {
    background: $warning;
    border-color: $warning;
    color: $panel;
}

QPushButton[class="ToolButton"][tone="warning"]:hover {
    background: $warning_strong;
    border-color: $warning_strong;
}

QPushButton[class="ToolButton"][tone="warning"]:pressed {
    background: $warning_strong;
}

QPushButton[class="ToolButton"][tone]:disabled {
    color: $disabled_text;
    border-color: $border_soft;
    background: $disabled_bg;
}

QFrame[class="SpeedBox"] {
    background: $panel;
    border: 2px solid $border;
}

QFrame[class="SpeedBox"] QLabel {
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}

QSpinBox[class="SpeedInput"] {
    background: transparent;
    border: none;
    font-size: 13px;
    font-weight: 700;
    font-family: Consolas;
}

/* ── Section labels ─────────────────────────────────────────────────────── */

QLabel[class="SectionLabel"] {
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 2px;
    border-left: 3px solid $accent;
    padding-left: 6px;
}

/* ── Device cards ───────────────────────────────────────────────────────── */

QFrame[class="DeviceCard"] {
    background: $panel;
    border: 2px solid $border;
}

QFrame[class="DeviceCard"][status="waiting"]   { border-color: $waiting;    }
QFrame[class="DeviceCard"][status="connected"] { border-color: $connected;  }
QFrame[class="DeviceCard"][status="error"]     { border-color: $error;      }

QLabel[class="DeviceTitle"] {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
    color: $accent;
}

QLabel[class="FieldLabel"] {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
    color: $text_muted;
}

QLineEdit[class="DeviceInput"],
QComboBox[class="DeviceInput"] {
    background: $panel;
    border: 1px solid $text_muted;
    padding: 3px 6px;
    min-height: 22px;
    font-size: 13px;
    font-family: Consolas;
    selection-background-color: $accent;
    selection-color: $panel;
}

QLineEdit[class="DeviceInput"]:focus,
QComboBox[class="DeviceInput"]:focus {
    border: 2px solid $accent;
    padding: 2px 5px;
}

QLineEdit[class="DeviceInput"][readOnly="true"] {
    background: $panel_alt;
    color: $text_muted;
}

QComboBox[class="DeviceInput"] QAbstractItemView {
    background: $panel;
    border: 1px solid $border;
    selection-background-color: $accent_soft;
    selection-color: $accent;
    font-family: "Segoe UI";
    font-size: 12px;
}

QPushButton[class="RefreshButton"] {
    background: $panel;
    border: 1px solid $text_muted;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
    min-width: 64px;
    min-height: 22px;
}

QPushButton[class="RefreshButton"]:hover {
    background: $button_hover;
    border-color: $accent;
    color: $accent;
}

QLabel[class="Status"] {
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
    color: $text_muted;
}

QLabel[class="Status"][status="connected"] { color: $connected; }
QLabel[class="Status"][status="waiting"]   { color: $waiting;   }
QLabel[class="Status"][status="error"]     { color: $error;     }

QPushButton[class="ConnectButton"] {
    background: $panel;
    border: 2px solid $accent;
    color: $accent;
    padding: 3px 12px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
    min-width: 96px;
    min-height: 20px;
}

QPushButton[class="ConnectButton"]:hover {
    background: $accent_soft;
}

QPushButton[class="ConnectButton"]:checked {
    border-color: $error;
    color: $error;
    background: $error_soft;
}

QPushButton[class="ConnectButton"]:checked:hover {
    background: #f6d9d5;
}

/* ── Mode buttons ───────────────────────────────────────────────────────── */

QFrame[class="ModesBox"] {
    background: $panel;
    border: 2px solid $border;
}

QPushButton[class="ModeButton"] {
    background: #dbeafe;
    border: 2px solid #3b82f6;
    border-radius: 6px;
    padding: 5px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    color: #1e3a8a;
}

QPushButton[class="ModeButton"]:hover {
    background: #bfdbfe;
    border-color: #2563eb;
}

QPushButton[class="ModeButton"]:checked {
    background: #2563eb;
    border-color: #1d4ed8;
    color: #ffffff;
}

/* ── PLC IO page ───────────────────────────────────────────────────────── */

QFrame[class="IoTile"] {
    background: $panel;
    border: 1px solid $border_soft;
}

QFrame[class="IoTile"][active="true"] {
    border: 1px solid $connected;
    background: $connected_soft;
}

QLabel[class="IoLamp"] {
    background: $disabled_bg;
    border: 1px solid $border_soft;
    border-radius: 8px;
}

QLabel[class="IoLamp"][active="true"] {
    background: $connected;
    border: 1px solid $connected;
}

QLabel[class="IoIndex"] {
    font-family: Consolas;
    font-size: 12px;
    font-weight: 700;
}

QLabel[class="IoState"] {
    font-size: 10px;
    color: $text_muted;
    letter-spacing: 1px;
}

QLabel[class="IoName"] {
    font-size: 15px;
    color: $text;
    font-weight: 700;
}

QFrame[class="PositionBox"] {
    background: $panel_alt;
    border: 2px solid $border;
}

QLabel[class="PositionValue"] {
    font-family: Consolas;
    font-size: 44px;
    font-weight: 900;
    color: $accent;
    min-width: 210px;
}

QPushButton[class="IoBankButton"] {
    background: $panel;
    border: 2px solid $border;
    padding: 5px 18px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    min-height: 20px;
}

QPushButton[class="IoBankButton"]:hover {
    background: $button_hover;
}

QPushButton[class="IoBankButton"]:checked {
    background: $accent_soft;
    border-color: $accent;
    color: $accent;
}

QPushButton[class="ManualButton"] {
    background: $panel;
    border: 2px solid $border;
    padding: 6px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    min-height: 24px;
}

QPushButton[class="ManualButton"]:hover {
    background: $button_hover;
}

QPushButton[class="ManualButton"]:checked {
    background: $connected_soft;
    border-color: $connected;
    color: $connected;
}

QPushButton[class="ManualButton"]:disabled {
    color: $disabled_text;
    border-color: $border_soft;
    background: $disabled_bg;
}

/* Larger enable toggles on the PLC CONTROL page (inside a Panel card). */
QFrame[class="Panel"] QPushButton[class="ManualButton"] {
    font-size: 14px;
    font-weight: 800;
    padding: 8px 6px;
    min-height: 32px;
}

/* ── PLC control station strip ────────────────────────────────────────── */

QFrame[class="StationStrip"] {
    background: $panel;
    border: 2px solid $border;
}

QFrame[class="Station"] {
    background: $panel;
    border: none;
    border-right: 2px solid $border;
}

QFrame[class="Station"][last="true"] {
    border-right: none;
}

QFrame[class="Station"][station_state="good"] {
    background: $station_good;
}

QFrame[class="Station"][station_state="bad"] {
    background: $station_bad;
}

/* Red means rejection only: solid at the before-last station, and at the
   last station it flashes between light red and white. No other station
   ever turns red. */
QFrame[class="Station"][station_state="bad"][station_alert="reject"] {
    background: $station_reject;
}

QFrame[class="Station"][station_state="bad"][station_alert="reject_flash"] {
    background: $station_reject;
}

QFrame[class="Station"][station_state="bad"][station_alert="reject_flash"][flash_on="false"] {
    background: $panel;
}

QLabel[class="StationIndex"] {
    font-family: Consolas;
    font-size: 13px;
    font-weight: 900;
    color: $black;
}

QLabel[class="StationCard"] {
    font-family: Consolas;
    font-size: 12px;
    font-weight: 800;
    color: $black;
}

QFrame[class="StationSwatch"] {
    background: $panel;
    border: 2px solid $border_soft;
}

QFrame[class="StationSwatch"][station_state="good"] {
    background: $station_good;
    border-color: $station_good;
}

QFrame[class="StationSwatch"][station_state="bad"] {
    background: $station_bad;
    border-color: $station_bad;
}

QFrame[class="StationSwatch"][station_state="bad"][station_alert="reject"],
QFrame[class="StationSwatch"][station_state="bad"][station_alert="reject_flash"] {
    background: $station_reject;
    border-color: $station_reject;
}

/* ── Errors / log panel ────────────────────────────────────────────────── */

QFrame[class="Panel"],
QFrame[class="TransportPanel"] {
    background: $panel;
    border: 2px solid $border;
}

/* Large, bold transport controls for manual operation. */
QFrame[class="TransportPanel"] QLabel[class="PanelTitle"] {
    font-size: 18px;
    font-weight: 900;
    letter-spacing: 2px;
}

QFrame[class="TransportPanel"] QFrame[class="PositionBox"] {
    min-height: 52px;
    max-height: 52px;
}

QFrame[class="TransportPanel"] QLabel[class="FieldLabel"] {
    font-size: 14px;
    font-weight: 800;
    letter-spacing: 1px;
    color: $text;
}

QFrame[class="TransportPanel"] QLineEdit[class="DeviceInput"] {
    border: 2px solid $border_soft;
    padding: 6px 10px;
    min-height: 40px;
    max-height: 40px;
    font-size: 22px;
    font-weight: 800;
}

QFrame[class="TransportPanel"] QLineEdit[class="DeviceInput"]:focus {
    border: 2px solid $accent;
    padding: 6px 10px;
}

QFrame[class="TransportPanel"] QPushButton[class="ToolButton"] {
    padding: 8px 16px;
    font-size: 18px;
    font-weight: 900;
    letter-spacing: 1px;
    min-height: 36px;
    max-height: 36px;
}

QFrame[class="TransportPanel"] QPushButton[class="ManualButton"] {
    padding: 8px 6px;
    font-size: 18px;
    font-weight: 900;
    letter-spacing: 1px;
    min-height: 36px;
}

QLabel[class="PanelTitle"] {
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 2px;
    color: $accent;
}

QLabel[class="Hint"] {
    font-size: 11px;
    color: $text_muted;
}

QCheckBox {
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 1px;
    spacing: 8px;
    background: transparent;
}

QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 2px solid $border;
    background: $panel;
}

QCheckBox::indicator:hover {
    border-color: $accent;
}

QCheckBox::indicator:checked {
    background: $accent;
    border-color: $accent;
}

QCheckBox:disabled {
    color: $disabled_text;
}

QTableWidget[class="DataTable"] {
    background: $panel;
    border: none;
    font-family: Consolas;
    font-size: 11px;
    gridline-color: $border_soft;
    alternate-background-color: $panel_alt;
}

QTableWidget[class="DataTable"]::item {
    padding: 2px 4px;
}

QTableWidget[class="DataTable"]::item:selected {
    background: $accent_soft;
    color: $accent;
}

QHeaderView::section {
    background: $panel_alt;
    border: none;
    border-bottom: 2px solid $border;
    border-right: 1px solid $border_soft;
    padding: 4px 6px;
    font-family: "Segoe UI";
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel[class="CounterLabel"] {
    font-size: 12px;
    font-family: Consolas;
    color: $text_muted;
}

QFrame[class="LogPanel"] {
    background: $panel;
    border: 2px solid $border;
}

QListWidget[class="LogList"] {
    background: $panel;
    border: none;
    font-family: Consolas;
    font-size: 11px;
}

QTextEdit[class="LogBox"] {
    background: $panel;
    border: 1px solid $border_soft;
    font-family: Consolas;
    font-size: 11px;
    color: $text;
}

QFrame[class="LogHeader"] {
    background: $panel_alt;
    border: none;
}

QListWidget[class="LogList"]::item {
    padding: 1px 4px;
    border: none;
}

QListWidget[class="LogList"]::item:selected {
    background: $accent_soft;
    color: $accent;
}

/* ── Placeholder pages ─────────────────────────────────────────────────── */

QFrame[class="PlaceholderBox"] {
    background: $panel;
    border: 2px dashed $border_soft;
}

QLabel[class="PlaceholderTitle"] {
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 2px;
    color: $text_muted;
}

QLabel[class="PlaceholderHint"] {
    font-size: 12px;
    color: $text_muted;
}

/* ── Splash ─────────────────────────────────────────────────────────────── */

QWidget[class="Splash"] {
    background: $panel;
    border: 2px solid $border;
}

QLabel[class="SplashTitle"] {
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 3px;
    color: $accent;
}

QLabel[class="SplashVersion"] {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 2px;
    color: $accent;
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 10px;
    padding: 3px 14px;
}

QLabel[class="SplashStatus"] {
    font-size: 12px;
    color: $text_muted;
    letter-spacing: 1px;
}

QProgressBar[class="SplashBar"] {
    border: 1px solid $border_soft;
    background: $panel_alt;
    min-height: 10px;
    max-height: 10px;
}

QProgressBar[class="SplashBar"]::chunk {
    background: $accent;
}

/* ── Scroll areas & scrollbars ─────────────────────────────────────────── */

QScrollArea {
    background: transparent;
    border: none;
}

QScrollArea > QWidget > QWidget {
    background: transparent;
}

QScrollBar:vertical {
    background: $panel_alt;
    width: 10px;
    margin: 0;
    border-left: 1px solid $border_soft;
}

QScrollBar::handle:vertical {
    background: $border_soft;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: $accent;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: $panel_alt;
    height: 10px;
    margin: 0;
    border-top: 1px solid $border_soft;
}

QScrollBar::handle:horizontal {
    background: $border_soft;
    min-width: 24px;
}

QScrollBar::handle:horizontal:hover {
    background: $accent;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
"""


def _substitute(template: str, palette: dict[str, str]) -> str:
    for key in sorted(palette, key=len, reverse=True):
        template = template.replace(f"${key}", palette[key])
    return template


STYLESHEET = _substitute(_QSS_TEMPLATE, PALETTE)
