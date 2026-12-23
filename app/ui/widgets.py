"""Small reusable widgets shared by the pages."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..theme import set_class, set_status as apply_status


class SectionLabel(QLabel):
    """Uppercase section heading ("DEVICES", "MODES", "ERRORS")."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        set_class(self, "SectionLabel")


class FieldColumn(QWidget):
    """Caption above an input control, centred."""

    def __init__(self, caption: str, field: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        label = QLabel(caption)
        set_class(label, "FieldLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        layout.addWidget(label)
        layout.addWidget(field)


class StatusLabel(QLabel):
    """Connection status line; colour follows the ``status`` QSS property."""

    TEXT = {
        "disconnected": "○ DISCONNECTED",
        "waiting": "◌ WAITING TO CONNECT",
        "connected": "● CONNECTED",
        "error": "× CONNECTION ERROR",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_class(self, "Status")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status("disconnected", "")

    def set_status(self, status: str, detail: str = "") -> None:
        self.setText(self.TEXT.get(status, status.upper()))
        apply_status(self, status)
        self.setToolTip(detail)


class DetailLabel(QLabel):
    """Small muted line under a status (IP, model, error text)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setText("")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("color: #66707a; font-size: 11px; font-family: Consolas;")
        self.setWordWrap(False)

    def show_detail(self, text: str) -> None:
        metrics = self.fontMetrics()
        self.setText(metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, 320))
        self.setToolTip(text)


class Card(QFrame):
    """Bordered white panel used for device cards, modes and errors."""

    def __init__(self, card_class: str = "DeviceCard", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_class(self, card_class)


def button(text: str, button_class: str) -> QPushButton:
    btn = QPushButton(text)
    set_class(btn, button_class)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def row(*widgets: QWidget, spacing: int = 8, stretch_last: bool = False) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    if stretch_last:
        layout.addStretch(1)
    return layout
