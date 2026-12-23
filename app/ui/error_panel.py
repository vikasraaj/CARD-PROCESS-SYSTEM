"""Shared errors/log panel shown at the bottom of the window."""

from __future__ import annotations

import datetime

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ..theme import PALETTE, set_class
from .widgets import Card, SectionLabel

_LEVEL_COLORS = {
    "INFO": PALETTE["text_muted"],
    "OK": PALETTE["connected"],
    "WARN": PALETTE["error"],
    "ERROR": PALETTE["error"],
}


class ErrorPanel(QWidget):
    """Timestamped log of device and machine events, newest at the bottom."""

    MAX_ROWS = 500

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        layout.addWidget(SectionLabel("ERRORS"))

        box = Card("ErrorPanel")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(4, 4, 4, 4)

        self._list = QListWidget()
        set_class(self._list, "ErrorList")
        self._list.setFixedHeight(56)
        self._list.setFocusPolicy(self._list.focusPolicy())
        box_layout.addWidget(self._list)

        layout.addWidget(box)

    def add(self, level: str, message: str) -> None:
        level = level.upper()
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        item = QListWidgetItem(f"[{stamp}] {level:<5} {message}")
        item.setForeground(QColor(_LEVEL_COLORS.get(level, PALETTE["text"])))
        if level == "ERROR":
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self._list.addItem(item)

        while self._list.count() > self.MAX_ROWS:
            self._list.takeItem(0)

        self._list.scrollToBottom()

    def clear(self) -> None:
        self._list.clear()
