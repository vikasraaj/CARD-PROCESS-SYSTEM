"""Shared main debug log panel shown at the bottom of the window.

Records every software state transition, device connection lifecycle event,
PLC handshake change, belt step, production cycle, job configuration change
and error in chronological order with millisecond timestamps and plain-English
category tags so issues can be diagnosed directly from the log.
"""

from __future__ import annotations

from collections.abc import Callable
import datetime
import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..debug_log import CATEGORIES, LEVELS, LogEntry, make_entry, matches_filter
from ..theme import PALETTE, set_class
from .widgets import Card, SectionLabel

# Theme-aligned level colours: blue = active/info/state, green = OK,
# amber = warning, red = error.
_LEVEL_COLORS: dict[str, str] = {
    "STATE": PALETTE["accent"],
    "INFO": "#175cd3",
    "OK": PALETTE["connected"],
    "WARN": "#b54708",
    "ERROR": PALETTE["error"],
}


class LogPanel(QWidget):
    """Timestamped main software debug log, newest at the bottom."""

    MAX_ROWS = 2000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: list[LogEntry] = []
        self._snapshot_provider: Callable[[], str] | None = None
        self._warn_count = 0
        self._error_count = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        hdr.addWidget(SectionLabel("LOGS"))

        self._toggle_btn = QPushButton("▲")
        self._toggle_btn.setFixedSize(20, 20)
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #027a48; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        self._toggle_btn.setToolTip("Collapse / Expand main debug log")
        self._toggle_btn.clicked.connect(self._toggle_collapse)
        hdr.addWidget(self._toggle_btn)

        self._summary_lbl = QLabel("0 entries")
        self._summary_lbl.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; color: #475467;"
        )
        hdr.addWidget(self._summary_lbl)

        self._latest_lbl = QLabel("")
        self._latest_lbl.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; color: #175cd3;"
        )
        hdr.addWidget(self._latest_lbl, 1)

        link_style = (
            "QPushButton { border: none; background: transparent; color: #175cd3; font-size: 11px; padding: 2px 6px; }"
            "QPushButton:hover { background: #eef2f6; border-radius: 4px; }"
        )
        snap_btn = QPushButton("📸 State")
        snap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        snap_btn.setStyleSheet(link_style)
        snap_btn.setToolTip("Record a full snapshot of the current software state")
        snap_btn.clicked.connect(self.log_state_snapshot)
        hdr.addWidget(snap_btn)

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
        self._list.setFixedHeight(76)
        self._list.setFont(QFont("Consolas", 9))
        box_layout.addWidget(self._list)

        self._box.setVisible(False)
        layout.addWidget(self._box)

    # ── Public API ────────────────────────────────────────────────────────
    def set_state_snapshot_provider(self, provider: Callable[[], str]) -> None:
        """Register a callable returning a one-line summary of software state."""
        self._snapshot_provider = provider

    def log_state_snapshot(self, reason: str = "manual") -> None:
        """Write the current software state snapshot into the main log."""
        if self._snapshot_provider is None:
            return
        try:
            summary = self._snapshot_provider()
        except Exception as exc:
            self.add("WARN", f"Could not collect state snapshot: {exc}", "STATE")
            return
        if summary:
            self.add("STATE", f"State snapshot ({reason}): {summary}", "STATE")

    @property
    def entries(self) -> list[LogEntry]:
        """Copy of structured entries currently held in memory."""
        return list(self._entries)

    def add(self, level: str, message: str, category: str | None = None) -> None:
        """Append one timestamped entry (backwards-compatible 2-arg slot)."""
        entry = make_entry(level, message, category)
        self._entries.append(entry)
        if entry.level == "WARN":
            self._warn_count += 1
        elif entry.level == "ERROR":
            self._error_count += 1

        line = entry.format_line()
        color = QColor(_LEVEL_COLORS.get(entry.level, PALETTE["text"]))
        item = QListWidgetItem(line)
        item.setForeground(color)
        if entry.level in ("ERROR", "STATE"):
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self._list.addItem(item)
        try:
            log_dir = os.path.join(os.path.expanduser("~"), "CardProcessSystem_Output")
            os.makedirs(log_dir, exist_ok=True)
            day = datetime.datetime.now().strftime("%Y-%m-%d")
            with open(
                os.path.join(log_dir, f"autosave_{day}.txt"), "a", encoding="utf-8"
            ) as fh:
                fh.write(line + "\n")
        except OSError:
            pass

        while len(self._entries) > self.MAX_ROWS:
            dropped = self._entries.pop(0)
            if dropped.level == "WARN":
                self._warn_count = max(0, self._warn_count - 1)
            elif dropped.level == "ERROR":
                self._error_count = max(0, self._error_count - 1)
            self._list.takeItem(0)

        self._list.scrollToBottom()
        self._refresh_header_summary(entry)

        if getattr(self, "_view_dlg", None) is not None and self._view_dlg.isVisible():
            self._refresh_view_state_banner()
            if self._entry_matches_view(entry):
                self._append_view_entry(entry)
            self._update_view_count()

    def clear(self) -> None:
        self._entries.clear()
        self._warn_count = 0
        self._error_count = 0
        self._list.clear()
        self._summary_lbl.setText("0 entries")
        self._latest_lbl.setText("")
        if getattr(self, "_view_txt", None) is not None:
            self._view_txt.clear()

    # ── Header / Export ───────────────────────────────────────────────────
    def _refresh_header_summary(self, latest: LogEntry) -> None:
        parts = [f"{len(self._entries)} entries"]
        if self._warn_count:
            parts.append(f"{self._warn_count} warn")
        if self._error_count:
            parts.append(f"{self._error_count} err")
        self._summary_lbl.setText(" · ".join(parts))
        summary_color = (
            PALETTE["error"]
            if self._error_count
            else ("#b54708" if self._warn_count else "#475467")
        )
        self._summary_lbl.setStyleSheet(
            f"font-family: Consolas, monospace; font-size: 11px; font-weight: 600; color: {summary_color};"
        )
        preview = latest.format_line()
        if len(preview) > 115:
            preview = preview[:112] + "…"
        latest_color = _LEVEL_COLORS.get(latest.level, PALETTE["text"])
        self._latest_lbl.setStyleSheet(
            f"font-family: Consolas, monospace; font-size: 11px; color: {latest_color};"
        )
        self._latest_lbl.setText(preview)

    def _all_text(self, entries: list[LogEntry] | None = None) -> str:
        source = self._entries if entries is None else entries
        header = []
        if self._snapshot_provider is not None:
            try:
                snap = self._snapshot_provider()
                if snap:
                    header.append(f"# Current Software State: {snap}")
            except Exception:
                pass
        body = [e.format_line() for e in source]
        return "\n".join(header + body)

    def _toggle_collapse(self) -> None:
        visible = not self._box.isVisible()
        self._box.setVisible(visible)
        self._toggle_btn.setText("▼" if visible else "▲")

    def _save_logs(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save System Debug Log", "system_debug_log.txt", "Text Files (*.txt);;All Files (*)"
        )
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self._all_text() + "\n")

    # ── Live View dialog ──────────────────────────────────────────────────
    def _entry_matches_view(self, entry: LogEntry) -> bool:
        lvl = self._view_level_cb.currentText() if getattr(self, "_view_level_cb", None) else "ALL"
        cat = self._view_cat_cb.currentText() if getattr(self, "_view_cat_cb", None) else "ALL"
        needle = self._view_search.text() if getattr(self, "_view_search", None) else ""
        return matches_filter(entry, level_filter=lvl, category_filter=cat, search=needle)

    def _filtered_entries(self) -> list[LogEntry]:
        return [e for e in self._entries if self._entry_matches_view(e)]

    def _append_view_entry(self, entry: LogEntry) -> None:
        txt = getattr(self, "_view_txt", None)
        if txt is None:
            return
        color = QColor(_LEVEL_COLORS.get(entry.level, PALETTE["text"]))
        cursor = txt.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        txt.setTextCursor(cursor)
        txt.setTextColor(color)
        weight = QFont.Weight.Bold if entry.level in ("ERROR", "STATE") else QFont.Weight.Normal
        txt.setFontWeight(weight)
        txt.append(entry.format_line())

    def _rebuild_view_text(self) -> None:
        txt = getattr(self, "_view_txt", None)
        if txt is None:
            return
        txt.clear()
        filtered = self._filtered_entries()
        if not filtered:
            txt.setTextColor(QColor("#475467"))
            txt.setFontWeight(QFont.Weight.Normal)
            txt.setPlainText("No log entries match the current filter.")
        else:
            for entry in filtered:
                self._append_view_entry(entry)
        self._update_view_count()

    def _update_view_count(self) -> None:
        lbl = getattr(self, "_view_count_lbl", None)
        if lbl is None:
            return
        shown = sum(1 for e in self._entries if self._entry_matches_view(e))
        lbl.setText(f"{shown} / {len(self._entries)} shown")

    def _refresh_view_state_banner(self) -> None:
        lbl = getattr(self, "_view_state_lbl", None)
        if lbl is None or self._snapshot_provider is None:
            return
        try:
            snap = self._snapshot_provider()
        except Exception:
            snap = ""
        lbl.setText(snap or "State unavailable")

    def _view_logs(self) -> None:
        if getattr(self, "_view_dlg", None) is not None and self._view_dlg.isVisible():
            self._refresh_view_state_banner()
            self._view_dlg.raise_()
            self._view_dlg.activateWindow()
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("System Debug Log — Live Software State")
        dlg.resize(980, 560)
        v = QVBoxLayout(dlg)
        v.setSpacing(8)

        # Live software-state banner at the top so anyone reading the log
        # sees the exact current state alongside the history.
        self._view_state_lbl = QLabel("")
        self._view_state_lbl.setWordWrap(True)
        self._view_state_lbl.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; font-weight: 600;"
            " color: #1d2939; background: #eff8ff; border: 1px solid #b2ddff;"
            " border-radius: 4px; padding: 6px 8px;"
        )
        v.addWidget(self._view_state_lbl)
        self._refresh_view_state_banner()

        # Filter & clock toolbar.
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        filter_row.addWidget(QLabel("Level:"))
        self._view_level_cb = QComboBox()
        self._view_level_cb.addItems(["ALL", *LEVELS])
        self._view_level_cb.currentTextChanged.connect(lambda _: self._rebuild_view_text())
        filter_row.addWidget(self._view_level_cb)

        filter_row.addWidget(QLabel("Category:"))
        self._view_cat_cb = QComboBox()
        self._view_cat_cb.addItems(["ALL", *CATEGORIES])
        self._view_cat_cb.currentTextChanged.connect(lambda _: self._rebuild_view_text())
        filter_row.addWidget(self._view_cat_cb)

        self._view_search = QLineEdit()
        self._view_search.setPlaceholderText("Filter by card #, device, mode, state, error…")
        self._view_search.setClearButtonEnabled(True)
        self._view_search.textChanged.connect(lambda _: self._rebuild_view_text())
        filter_row.addWidget(self._view_search, 1)

        self._view_count_lbl = QLabel("")
        self._view_count_lbl.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; color: #475467;"
        )
        filter_row.addWidget(self._view_count_lbl)

        clock_lbl = QLabel(datetime.datetime.now().strftime("%H:%M:%S"))
        clock_lbl.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 12px; font-weight: bold; color: #1d2939;"
        )
        filter_row.addWidget(clock_lbl)
        v.addLayout(filter_row)

        clock_timer = QTimer(dlg)
        clock_timer.timeout.connect(
            lambda: (
                clock_lbl.setText(datetime.datetime.now().strftime("%H:%M:%S")),
                self._refresh_view_state_banner(),
            )
        )
        clock_timer.start(1000)
        dlg.finished.connect(lambda _result: clock_timer.stop())

        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 12px; background: #ffffff;"
        )
        self._view_txt = txt
        self._rebuild_view_text()
        v.addWidget(txt, 1)

        btn_row = QHBoxLayout()
        snap_btn = QPushButton("📸 Log State Snapshot")
        snap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        snap_btn.clicked.connect(lambda: self.log_state_snapshot("manual"))
        btn_row.addWidget(snap_btn)

        btn_row.addStretch(1)

        copy_btn = QPushButton("📋 Copy")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(
            lambda: QApplication.clipboard().setText(self._all_text(self._filtered_entries()))
        )
        btn_row.addWidget(copy_btn)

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

    def _confirm_clear_logs(self) -> None:
        reply = QMessageBox.question(
            self,
            "Clear Logs",
            "Are you sure you want to clear all main debug logs?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.clear()
