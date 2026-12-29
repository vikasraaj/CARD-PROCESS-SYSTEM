"""Segmented tab bar: one checkable button per page, exclusive selection."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton

from ..theme import set_class, set_flag


class TabBar(QFrame):
    """Draws the top navigation row and reports the selected index."""

    tab_changed = pyqtSignal(int)

    def __init__(self, titles: list[str], parent=None) -> None:
        super().__init__(parent)
        set_class(self, "TabBar")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        tab_colors = [
            ("#dbeafe", "#2563eb"),
            ("#e0e7ff", "#4f46e5"),
            ("#cffafe", "#0891b2"),
            ("#fef3c7", "#d97706"),
            ("#dcfce7", "#16a34a"),
            ("#f3e8ff", "#7c3aed"),
            ("#ffe4e6", "#e11d48"),
        ]
        for index, title in enumerate(titles):
            # "&&": QPushButton treats a single "&" as a mnemonic marker.
            btn = QPushButton(title.replace("&", "&&"))
            set_class(btn, "Tab")
            btn.setCheckable(True)
            if index == len(titles) - 1:
                set_flag(btn, "last", True)
            soft, solid = tab_colors[index % len(tab_colors)]
            btn.setStyleSheet(
                f"QPushButton {{ background: {soft}; color: #000000; font-weight: bold; border: 1.5px solid {solid}; border-radius: 6px; padding: 8px 4px; }}"
                f"QPushButton:checked {{ background: {solid}; color: #ffffff; }}"
            )
            self._group.addButton(btn, index)
            layout.addWidget(btn, stretch=1)

        self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self.tab_changed)

    def set_current(self, index: int) -> None:
        button = self._group.button(index)
        if button is not None and not button.isChecked():
            button.setChecked(True)
