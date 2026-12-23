"""Placeholder page for tabs that are not implemented yet."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..theme import set_class
from .widgets import Card


class PlaceholderPage(QWidget):
    """Consistent empty page: the tab's title and a short hint."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)

        box = Card("PlaceholderBox")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(24, 24, 24, 24)
        box_layout.setSpacing(8)
        box_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title_label = QLabel(title)
        set_class(title_label, "PlaceholderTitle")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        hint = QLabel("This page will be implemented in the next step.")
        set_class(hint, "PlaceholderHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)

        box_layout.addWidget(title_label)
        box_layout.addWidget(hint)
        layout.addWidget(box)
