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
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        for index, title in enumerate(titles):
            # "&&": QPushButton treats a single "&" as a mnemonic marker.
            btn = QPushButton(title.replace("&", "&&"))
            set_class(btn, "Tab")
            btn.setCheckable(True)
            if index == len(titles) - 1:
                set_flag(btn, "last", True)
            self._group.addButton(btn, index)
            layout.addWidget(btn, stretch=1)

        self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self.tab_changed)

    def set_current(self, index: int) -> None:
        button = self._group.button(index)
        if button is not None and not button.isChecked():
            button.setChecked(True)
