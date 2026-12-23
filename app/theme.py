"""Central palette and stylesheet for the Card Process System UI.

Every colour, border and font size used by the window lives here, so the
look stays consistent: widgets are styled through a ``class`` property
(see :func:`set_class`), never with per-widget ad-hoc stylesheets.
"""

from __future__ import annotations

from PyQt6.QtWidgets import QWidget

# ── Palette ────────────────────────────────────────────────────────────────────
PALETTE: dict[str, str] = {
    "bg":            "#eef0f2",
    "panel":         "#ffffff",
    "panel_alt":     "#f7f8f9",
    "border":        "#23272b",
    "border_soft":   "#b9bfc6",
    "text":          "#1b1f23",
    "text_muted":    "#66707a",
    "accent":        "#1f6feb",
    "accent_soft":   "#e8f0fe",
    "green":         "#1a7f37",
    "green_soft":    "#e6f4ea",
    "amber":         "#9a6700",
    "amber_soft":    "#fff4d6",
    "red":           "#c62828",
    "red_soft":      "#fdecea",
    "button":        "#ffffff",
    "button_hover":  "#f0f3f6",
    "button_press":  "#e2e7ec",
    "disabled_bg":   "#f1f2f4",
    "disabled_text": "#a6adb5",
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


def set_flag(widget: QWidget, name: str, value: bool) -> None:
    """Set a boolean QSS property and repolish the widget."""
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
    font-size: 14px;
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
    border-right: 1px solid $border;
    padding: 12px 6px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 1px;
    color: $text;
}

QPushButton[class="Tab"]:hover {
    background: $button_hover;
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
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
    min-height: 26px;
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

QPushButton[class="ToolButton"][accent="true"] {
    border-color: $accent;
    color: $accent;
}

QPushButton[class="ToolButton"][accent="true"]:hover {
    background: $accent_soft;
}

QPushButton[class="ToolButton"][accent="true"]:disabled {
    border-color: $border_soft;
    color: $disabled_text;
    background: $disabled_bg;
}

QFrame[class="SpeedBox"] {
    background: $panel;
    border: 2px solid $border;
}

QFrame[class="SpeedBox"] QLabel {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
}

QSpinBox[class="SpeedInput"] {
    background: transparent;
    border: none;
    font-size: 14px;
    font-weight: 700;
    font-family: Consolas;
}

QSpinBox[class="SpeedInput"]::up-button,
QSpinBox[class="SpeedInput"]::down-button {
    width: 16px;
    border-left: 1px solid $border_soft;
    background: transparent;
}

QSpinBox[class="SpeedInput"]::up-button:hover,
QSpinBox[class="SpeedInput"]::down-button:hover {
    background: $button_hover;
}

/* ── Section labels ─────────────────────────────────────────────────────── */

QLabel[class="SectionLabel"] {
    font-size: 13px;
    font-weight: 800;
    letter-spacing: 2px;
}

/* ── Device cards ───────────────────────────────────────────────────────── */

QFrame[class="DeviceCard"] {
    background: $panel;
    border: 2px solid $border;
}

QLabel[class="DeviceTitle"] {
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel[class="FieldLabel"] {
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 1px;
    color: $text_muted;
}

QLineEdit[class="DeviceInput"],
QComboBox[class="DeviceInput"] {
    background: $panel;
    border: 1px solid $text_muted;
    padding: 4px 8px;
    min-height: 26px;
    font-size: 14px;
    font-family: Consolas;
    selection-background-color: $accent;
    selection-color: $panel;
}

QLineEdit[class="DeviceInput"]:focus,
QComboBox[class="DeviceInput"]:focus {
    border: 2px solid $accent;
    padding: 3px 7px;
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
    font-size: 13px;
}

QPushButton[class="RefreshButton"] {
    background: $panel;
    border: 1px solid $text_muted;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    min-width: 68px;
    min-height: 26px;
}

QPushButton[class="RefreshButton"]:hover {
    background: $button_hover;
    border-color: $accent;
    color: $accent;
}

QLabel[class="Status"] {
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
    color: $text_muted;
}

QLabel[class="Status"][status="connected"] { color: $green; }
QLabel[class="Status"][status="waiting"]   { color: $amber; }
QLabel[class="Status"][status="error"]     { color: $red;   }

QPushButton[class="ConnectButton"] {
    background: $panel;
    border: 2px solid $border;
    padding: 4px 16px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
    min-width: 110px;
    min-height: 24px;
}

QPushButton[class="ConnectButton"]:hover {
    background: $button_hover;
}

QPushButton[class="ConnectButton"]:checked {
    border-color: $red;
    color: $red;
    background: $red_soft;
}

QPushButton[class="ConnectButton"]:checked:hover {
    background: #fbdcd8;
}

/* ── Mode buttons ───────────────────────────────────────────────────────── */

QFrame[class="ModesBox"] {
    background: $panel;
    border: 2px solid $border;
}

QPushButton[class="ModeButton"] {
    background: $panel;
    border: 2px solid $border;
    padding: 8px;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 1px;
}

QPushButton[class="ModeButton"]:hover {
    background: $button_hover;
}

QPushButton[class="ModeButton"]:checked {
    background: $accent_soft;
    border-color: $accent;
    color: $accent;
}

/* ── Errors panel ───────────────────────────────────────────────────────── */

QFrame[class="ErrorPanel"] {
    background: $panel;
    border: 2px solid $border;
}

QListWidget[class="ErrorList"] {
    background: $panel;
    border: none;
    font-family: Consolas;
    font-size: 12px;
}

QListWidget[class="ErrorList"]::item {
    padding: 2px 4px;
    border: none;
}

QListWidget[class="ErrorList"]::item:selected {
    background: $accent_soft;
    color: $accent;
}

/* ── Placeholder pages ─────────────────────────────────────────────────── */

QFrame[class="PlaceholderBox"] {
    background: $panel;
    border: 2px dashed $border_soft;
}

QLabel[class="PlaceholderTitle"] {
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 2px;
    color: $text_muted;
}

QLabel[class="PlaceholderHint"] {
    font-size: 13px;
    color: $text_muted;
}

/* ── Scrollbars ────────────────────────────────────────────────────────── */

QScrollBar:vertical {
    background: $panel_alt;
    width: 12px;
    margin: 0;
    border-left: 1px solid $border_soft;
}

QScrollBar::handle:vertical {
    background: $border_soft;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: $text_muted;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: $panel_alt;
    height: 12px;
    margin: 0;
    border-top: 1px solid $border_soft;
}

QScrollBar::handle:horizontal {
    background: $border_soft;
    min-width: 24px;
}

QScrollBar::handle:horizontal:hover {
    background: $text_muted;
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
