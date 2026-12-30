"""Shared log panel shown at the bottom of the window."""

from __future__ import annotations

import datetime

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..theme import PALETTE, set_class
from .widgets import Card, SectionLabel

_LEVEL_COLORS = {
    "INFO": PALETTE["text_muted"],
    "OK": PALETTE["connected"],
    "WARN": PALETTE["error"],
    "ERROR": PALETTE["error"],
}


class LogPanel(QWidget):
    """Timestamped log of device and machine events, newest at the bottom."""

    MAX_ROWS = 500

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(6)
        hdr.addWidget(SectionLabel("LOGS"))

        self._toggle_btn = QPushButton("▲")
        self._toggle_btn.setFixedSize(20, 20)
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #027a48; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        self._toggle_btn.setToolTip("Collapse / Expand logs")
        self._toggle_btn.clicked.connect(self._toggle_collapse)
        hdr.addWidget(self._toggle_btn)

        hdr.addStretch(1)

        link_style = (
            "QPushButton { border: none; background: transparent; color: #175cd3; font-size: 11px; padding: 2px 6px; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        save_btn = QPushButton("💾 Save")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(link_style)
        save_btn.clicked.connect(self._save_logs)
        hdr.addWidget(save_btn)

        view_btn = QPushButton("⤢ View")
        view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        view_btn.setStyleSheet(link_style)
        view_btn.clicked.connect(self._view_logs)
        hdr.addWidget(view_btn)

        layout.addLayout(hdr)

        self._box = Card("LogPanel")
        box_layout = QVBoxLayout(self._box)
        box_layout.setContentsMargins(4, 4, 4, 4)

        self._list = QListWidget()
        set_class(self._list, "LogList")
        self._list.setFixedHeight(56)
        self._list.setFocusPolicy(self._list.focusPolicy())
        box_layout.addWidget(self._list)

        self._box.setVisible(False)
        layout.addWidget(self._box)

    def _all_text(self) -> str:
        return "\n".join(self._list.item(i).text() for i in range(self._list.count()))

    def _toggle_collapse(self) -> None:
        visible = not self._box.isVisible()
        self._box.setVisible(visible)
        self._toggle_btn.setText("▼" if visible else "▲")

    def _save_logs(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Logs", "logs.txt", "Text Files (*.txt);;All Files (*)"
        )
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self._all_text() + "\n")

    def _append_view_line(self, line: str) -> None:
        is_err = " ERROR " in line or " WARN " in line
        self._view_txt.setTextColor(QColor("#d92d20" if is_err else "#027a48"))
        self._view_txt.append(line)

    def _view_logs(self) -> None:
        if getattr(self, "_view_dlg", None) is not None and self._view_dlg.isVisible():
            self._view_dlg.raise_()
            self._view_dlg.activateWindow()
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Logs")
        dlg.resize(760, 460)
        v = QVBoxLayout(dlg)

        top_row = QHBoxLayout()
        top_row.addStretch(1)
        clock_lbl = QLabel(datetime.datetime.now().strftime("%H:%M:%S"))
        clock_lbl.setStyleSheet("font-family: Consolas; font-size: 12px; font-weight: bold; color: #1d2939;")
        top_row.addWidget(clock_lbl)
        v.addLayout(top_row)

        clock_timer = QTimer(dlg)
        clock_timer.timeout.connect(
            lambda: clock_lbl.setText(datetime.datetime.now().strftime("%H:%M:%S"))
        )
        clock_timer.start(1000)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setStyleSheet("font-family: Consolas; font-size: 12px; background: #ffffff;")
        self._view_txt = txt
        if self._list.count() == 0:
            txt.setTextColor(QColor("#027a48"))
            txt.setPlainText("No logs recorded.")
        else:
            for i in range(self._list.count()):
                self._append_view_line(self._list.item(i).text())
        v.addWidget(txt, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        save_btn = QPushButton("💾 Save")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_logs)
        btn_row.addWidget(save_btn)

        clear_btn = QPushButton("🗑 Clear")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._confirm_clear_logs)
        btn_row.addWidget(clear_btn)

        close_btn = QPushButton("Close")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(close_btn)
        v.addLayout(btn_row)
        self._view_dlg = dlg
        dlg.show()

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
        try:
            import os
            log_dir = os.path.join(os.path.expanduser("~"), "CardProcessSystem_Output")
            os.makedirs(log_dir, exist_ok=True)
            day = datetime.datetime.now().strftime("%Y-%m-%d")
            with open(os.path.join(log_dir, f"autosave_{day}.txt"), "a", encoding="utf-8") as fh:
                fh.write(item.text() + "\n")
        except OSError:
            pass

        while self._list.count() > self.MAX_ROWS:
            self._list.takeItem(0)

        self._list.scrollToBottom()
        if getattr(self, "_view_dlg", None) is not None and self._view_dlg.isVisible():
            self._append_view_line(item.text())

    def _confirm_clear_logs(self) -> None:
        reply = QMessageBox.question(
            self,
            "Clear Logs",
            "Are you sure you want to clear all logs?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.clear()

    def clear(self) -> None:
        self._list.clear()
        if getattr(self, "_view_txt", None) is not None:
            self._view_txt.clear()
