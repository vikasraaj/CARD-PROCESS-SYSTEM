"""PRODUCTION LOGS page: production-only PLC/device log + live output data.

The production log keeps only what operators and auditors need:
- PLC EXCHANGE LOG: machine handshake transitions (INITIALIZING, INITIALIZED,
  RUNNING, PAUSED, EMPTY MACHINE) and PLC alarm raised/cleared edges.
- CONTACT / NFC / LASER production logs: one concise line per produced card
  (card number, chip/UID/PNUMBER, GOOD/BAD).  Device Testing exchanges and
  manual test actions belong in the main debug log only and never appear here.
- LIVE OUTPUT DATA (# / SINo / CardSINo / ChipNo) with the cards counter;
  rows are colour-coded in every mode: blue while under process, green
  when finished, red when rejected (see app/live_output.py).

Diagnostic detail lives in the Main Log (``LogPanel``) at the bottom of the
window; keep the two separated so production records stay clean and reliable.
"""

from __future__ import annotations

import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..live_output import (
    ROW_FINISHED,
    ROW_PROCESSING,
    ROW_REJECTED,
)
from ..theme import PALETTE, set_class
from .widgets import SectionLabel, button

#: Live output table column headers (after the leading "#" column).
OUT_COLUMNS = ("SINo", "CardSINo", "ChipNo")
_MAX_PLC_LINES = 2000
_MAX_DEVICE_LINES = 2000


def _now() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


class LogsPage(QWidget):
    """Production PLC/device logs and live output data."""

    #: (level, message) mirror for the main debug log (save/clear/auto-save).
    log_message = pyqtSignal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards_total = 0
        self._rejection_lines_getter = None
        self._row_by_card: dict[object, int] = {}
        self._build()

    def _emit_log(self, level: str, message: str) -> None:
        self.log_message.emit(level, message)

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        self.setStyleSheet(
            "QWidget { background: #eef6ff; }"
            "QFrame[class=\"Card\"] { background: #e0f2fe; border: 2px solid #38bdf8; border-radius: 10px; }"
            "QLabel { color: #000000; font-weight: bold; background: transparent; }"
            "QLabel[class=\"SectionLabel\"], QLabel[class=\"PanelTitle\"] { color: #1e3a8a; font-weight: 800; background: transparent; }"
            "QTextEdit { background: #fefce8; color: #000000; border: 2px solid #fde047; border-radius: 8px; padding: 6px; font-family: Consolas, monospace; font-size: 13px; font-weight: 600; }"
            "QTableWidget { background: #ffffff; color: #000000; border: 2px solid #38bdf8; border-radius: 8px; gridline-color: #cbd5e1; }"
            "QPushButton { background: #bae6fd; color: #0c4a6e; border: 1.5px solid #0284c7; border-radius: 6px; font-weight: bold; padding: 3px 10px; }"
            "QPushButton:hover { background: #7dd3fc; }"
            "QPushButton:checked { background: #2563eb; color: #ffffff; border-color: #1d4ed8; }"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)
        hdr_row = QHBoxLayout()
        hdr_row.addWidget(SectionLabel("PRODUCTION LOGS"))
        hdr_row.addStretch(1)
        for label, slot in (
            ("💾 Save Logs", self._save_logs),
            ("💾 Save Output", self._save_output),
            ("💾 Save Reject", self._save_reject),
            ("💾 Save All", self._save_all),
        ):
            b = button(label, "ToolButton")
            b.setStyleSheet("padding: 4px 10px; color: #000000; border: 1px solid #1d2939;")
            b.clicked.connect(slot)
            hdr_row.addWidget(b)
        root.addLayout(hdr_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(8)
        splitter.setChildrenCollapsible(False)
        splitter.setStyleSheet(
            "QSplitter::handle { background: #cbd5e1; border-radius: 2px; }"
            "QSplitter::handle:hover { background: #64748b; }"
        )

        # Left (1/3): PLC exchange log over laser exchange log.
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(6)

        plc_hdr = QHBoxLayout()
        plc_title = QLabel("PLC EXCHANGE LOG")
        set_class(plc_title, "PanelTitle")
        plc_hdr.addWidget(plc_title)
        plc_hdr.addStretch(1)
        plc_copy_btn = button("📋", "ToolButton")
        plc_copy_btn.setFixedSize(44, 28)
        plc_copy_btn.setStyleSheet("padding: 0px; font-size: 13px;")
        plc_copy_btn.setToolTip("Copy PLC Exchange Log")
        plc_copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._plc_log.toPlainText()))
        plc_hdr.addWidget(plc_copy_btn)

        self._plc_clear_btn = button("✕ Clear", "ToolButton")
        self._plc_clear_btn.setFixedHeight(28)
        self._plc_clear_btn.clicked.connect(self._on_plc_clear)
        plc_hdr.addWidget(self._plc_clear_btn)
        left_layout.addLayout(plc_hdr)

        header_frame = QFrame()
        set_class(header_frame, "LogHeader")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(8, 4, 8, 4)
        for text, stretch in (("TIME", 1), ("INPUT", 2), ("→", 0), ("RESULT", 2)):
            label = QLabel(text)
            set_class(label, "Hint")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            header_layout.addWidget(label, stretch=stretch)
        left_layout.addWidget(header_frame)

        self._plc_log = QTextEdit()
        self._plc_log.setReadOnly(True)
        set_class(self._plc_log, "LogBox")
        left_layout.addWidget(self._plc_log, stretch=1)

        dev_btn_row = QHBoxLayout()
        dev_btn_row.setSpacing(6)
        self._contact_btn = button("Contact Reader", "ToolButton")
        self._nfc_btn = button("NFC Reader", "ToolButton")
        self._laser_dev_btn = button("Laser", "ToolButton")
        for b in (self._contact_btn, self._nfc_btn, self._laser_dev_btn):
            b.setStyleSheet("padding: 4px 10px; color: #000000; border: 1px solid #1d2939;")
            dev_btn_row.addWidget(b)
        dev_btn_row.addStretch(1)
        dev_copy_btn = button("📋", "ToolButton")
        dev_copy_btn.setFixedSize(44, 28)
        dev_copy_btn.setStyleSheet("padding: 0px; font-size: 13px;")
        dev_copy_btn.setToolTip("Copy Device Exchange Log")
        dev_copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._laser_log.toPlainText()))
        dev_btn_row.addWidget(dev_copy_btn)

        self._laser_clear_btn = button("✕ Clear", "ToolButton")
        self._laser_clear_btn.setFixedHeight(28)
        self._laser_clear_btn.clicked.connect(self._on_laser_clear)
        dev_btn_row.addWidget(self._laser_clear_btn)
        left_layout.addLayout(dev_btn_row)

        self._logs_saved = True
        self._job_base = "production"
        self._manual_row_numbers: list[int] = []
        self._active_log_view = "CONTACT"
        self._contact_logs: list[str] = []
        self._nfc_logs: list[str] = []
        self._laser_logs: list[str] = []

        self._contact_btn.clicked.connect(lambda: self._switch_log_view("CONTACT"))
        self._nfc_btn.clicked.connect(lambda: self._switch_log_view("NFC"))
        self._laser_dev_btn.clicked.connect(lambda: self._switch_log_view("LASER"))
        self._contact_btn.setStyleSheet(
            "padding: 4px 10px; background-color: #1d4ed8; color: #ffffff;"
            " border: 1px solid #1d4ed8; font-weight: bold;"
        )

        self._laser_title = QLabel("CONTACT READER EXCHANGE LOG")
        set_class(self._laser_title, "PanelTitle")
        left_layout.addWidget(self._laser_title)

        self._laser_log = QTextEdit()
        self._laser_log.setReadOnly(True)
        set_class(self._laser_log, "LogBox")
        left_layout.addWidget(self._laser_log, stretch=1)

        splitter.addWidget(left)

        # Right (2/3): live output data table.
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(6)

        data_hdr = QHBoxLayout()
        data_title = QLabel(
            "LIVE OUTPUT DATA  ( # · " + " · ".join(OUT_COLUMNS) + " )"
        )
        set_class(data_title, "PanelTitle")
        data_hdr.addWidget(data_title)
        data_hdr.addStretch(1)
        self._cards_counter_lbl = QLabel("Cards: 0 / 0")
        set_class(self._cards_counter_lbl, "PanelTitle")
        self._cards_counter_lbl.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        data_hdr.addWidget(self._cards_counter_lbl)
        right_layout.addLayout(data_hdr)

        self._data_table = QTableWidget(0, 1 + len(OUT_COLUMNS))
        set_class(self._data_table, "DataTable")
        self._data_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._data_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._data_table.verticalHeader().setVisible(False)
        self._data_table.setHorizontalHeaderLabels(["#"] + list(OUT_COLUMNS))
        self._data_table.horizontalHeader().setStretchLastSection(True)
        self._data_table.setAlternatingRowColors(True)
        self._data_table.setColumnWidth(0, 40)    # #
        self._data_table.setColumnWidth(1, 60)    # SINo
        self._data_table.setColumnWidth(2, 120)   # CardSINo
        right_layout.addWidget(self._data_table, stretch=1)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([1, 2])
        root.addWidget(splitter, stretch=1)

    # ── PLC exchange log ──────────────────────────────────────────────────
    def add_plc_input(self, plc_input: str, timestamp: str | None = None) -> None:
        """Show a PLC command the instant it arrives (before its result)."""
        ts = timestamp or _now()
        self._plc_log.append(
            f'<span style="color:{PALETTE["text_muted"]};">[{ts}]</span>  '
            f'<span style="color:{PALETTE["accent"]};">▶ IN </span>'
            f'<span style="color:{PALETTE["text"]};"><b>{plc_input}</b></span>'
            f'<span style="color:{PALETTE["text_muted"]};">  → processing…</span>'
        )

    def add_plc_exchange(
        self, plc_input: str, plc_result: str, timestamp: str | None = None
    ) -> None:
        """Append one PLC exchange row: [TIME] INPUT → RESULT (green/red)."""
        ts = timestamp or _now()
        color = PALETTE["error"] if "KO" in plc_result or "ERROR" in plc_result else PALETTE["connected"]
        self._plc_log.append(
            f'<span style="color:{PALETTE["text_muted"]};">[{ts}]</span>  '
            f'<span style="color:{PALETTE["text"]};"><b>{plc_input}</b></span>'
            f'<span style="color:{PALETTE["text_muted"]};">  →  </span>'
            f'<span style="color:{color};"><b>{plc_result}</b></span>'
        )
        # Keep the log bounded on long runs.
        document = self._plc_log.document()
        while document.blockCount() > _MAX_PLC_LINES:
            cursor = self._plc_log.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            cursor.select(cursor.SelectionType.BlockUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()

    def _wrap_with_copy(self, text_edit: QTextEdit, tooltip: str) -> QWidget:
        """Overlay a small copy icon button in the top-right corner of a log box."""
        container = QWidget()
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(text_edit, 0, 0)

        copy_btn = QPushButton("📋", container)
        copy_btn.setToolTip(tooltip)
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.setFixedSize(34, 34)
        copy_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,210); border: 1px solid #cbd5e1;"
            " border-radius: 4px; font-size: 18px; padding: 0; margin-right: 18px; margin-top: 2px; }"
            "QPushButton:hover { background: #e2e8f0; border-color: #94a3b8; }"
        )
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(text_edit.toPlainText()))
        grid.addWidget(copy_btn, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        return container

    def _on_plc_clear(self) -> None:
        if not self._plc_log.toPlainText().strip():
            return
        reply = QMessageBox.question(
            self,
            "Clear PLC Exchange Log",
            "Clear the PLC exchange log?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._plc_log.clear()
            self._emit_log("INFO", "Cleared production PLC exchange log.")

    # ── Laser exchange log ────────────────────────────────────────────────
    def _on_laser_clear(self) -> None:
        if self._active_log_view == "CONTACT":
            self._contact_logs.clear()
        elif self._active_log_view == "NFC":
            self._nfc_logs.clear()
        else:
            self._laser_logs.clear()
        self._laser_log.clear()
        self._emit_log("INFO", f"Cleared production {self._active_log_view} device log.")

    def _switch_log_view(self, view: str) -> None:
        self._active_log_view = view
        btn_map = {
            "CONTACT": self._contact_btn,
            "NFC": self._nfc_btn,
            "LASER": self._laser_dev_btn,
        }
        active_style = (
            "padding: 4px 10px; background-color: #1d4ed8; color: #ffffff;"
            " border: 1px solid #1d4ed8; font-weight: bold;"
        )
        inactive_style = "padding: 4px 10px; color: #000000; border: 1px solid #1d2939;"
        for key, btn in btn_map.items():
            btn.setStyleSheet(active_style if key == view else inactive_style)

        titles = {
            "CONTACT": "CONTACT READER EXCHANGE LOG",
            "NFC": "NFC READER EXCHANGE LOG",
            "LASER": "LASER EXCHANGE LOG",
        }
        self._laser_title.setText(titles.get(view, "LASER EXCHANGE LOG"))
        logs = {
            "CONTACT": self._contact_logs,
            "NFC": self._nfc_logs,
            "LASER": self._laser_logs,
        }.get(view, self._laser_logs)
        self._laser_log.setHtml("<br>".join(self._format_log_html(e) for e in logs))

    def _format_log_html(self, entry: str) -> str:
        upper = entry.upper()
        if "GOOD" in upper or "(OK)" in upper:
            color = "#15803d"
        elif "BAD" in upper or "ERROR" in upper or "FAIL" in upper:
            color = "#dc2626"
        else:
            color = "#000000"
        safe = entry.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return (
            f'<span style="color:{color}; font-family: Consolas, monospace; '
            f'font-size: 12px; font-weight: 600;">{safe}</span>'
        )

    def _prepend_device_log(self, logs: list[str], view_key: str, entry: str) -> None:
        logs.insert(0, entry)
        if len(logs) > _MAX_DEVICE_LINES:
            del logs[_MAX_DEVICE_LINES:]
        if self._active_log_view == view_key:
            cursor = self._laser_log.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            cursor.insertHtml(self._format_log_html(entry) + "<br>")
            document = self._laser_log.document()
            while document.blockCount() > _MAX_DEVICE_LINES:
                trim = self._laser_log.textCursor()
                trim.movePosition(QTextCursor.MoveOperation.End)
                trim.select(QTextCursor.SelectionType.LineUnderCursor)
                trim.removeSelectedText()
                trim.deletePreviousChar()

    def add_contact_log(self, text: str, timestamp: str | None = None) -> None:
        stamp = timestamp or _now()
        entry = f"[{stamp}] {text}"
        self._prepend_device_log(self._contact_logs, "CONTACT", entry)

    def add_nfc_log(self, text: str, timestamp: str | None = None) -> None:
        stamp = timestamp or _now()
        entry = f"[{stamp}] {text}"
        self._prepend_device_log(self._nfc_logs, "NFC", entry)

    def add_laser_transaction(
        self, direction: str, data: str, timestamp: str | None = None
    ) -> None:
        """Prepend one laser transaction (IN = laser asked, OUT = we sent)."""
        ts = timestamp or _now()
        prefix = "ASK" if direction.upper() == "IN" else "OUT"
        entry = f"[{ts}] {prefix}  {data}"
        self._prepend_device_log(self._laser_logs, "LASER", entry)

    # ── Live output data ──────────────────────────────────────────────────
    def set_cards_total(self, total: int) -> None:
        self._cards_total = max(0, int(total))
        self._update_counter()

    def set_manual_row_numbers(self, numbers: list[int]) -> None:
        """Set 1-based row numbers from manual card selection for S.No (#) column."""
        self._manual_row_numbers = [int(n) for n in numbers]

    _ROW_STATUS_ROLE = int(Qt.ItemDataRole.UserRole) + 1

    @staticmethod
    def _row_key(sino) -> object:
        try:
            return int(str(sino).strip())
        except (TypeError, ValueError):
            return str(sino)

    @staticmethod
    def _cell_text(value) -> str:
        return "-" if value is None or str(value) == "" else str(value)

    def _row_color(self, status: str) -> str | None:
        return {
            ROW_FINISHED: PALETTE["row_finished"],
            ROW_PROCESSING: PALETTE["row_processing"],
            ROW_REJECTED: PALETTE["row_rejected"],
        }.get(status)

    def _apply_row_status(self, row: int, status: str) -> None:
        if not 0 <= row < self._data_table.rowCount():
            return
        color = self._row_color(status)
        for column in range(self._data_table.columnCount()):
            item = self._data_table.item(row, column)
            if item is None:
                continue
            item.setData(self._ROW_STATUS_ROLE, status)
            if color:
                item.setBackground(QBrush(QColor(color)))
                item.setForeground(QBrush(QColor(PALETTE["black"])))

    def _row_for(self, card_number) -> int | None:
        key = self._row_key(card_number)
        row = self._row_by_card.get(key)
        if row is not None and 0 <= row < self._data_table.rowCount():
            item = self._data_table.item(row, 1)
            if item is not None and self._row_key(item.text()) == key:
                return row
        self._rebuild_row_map()
        return self._row_by_card.get(key)

    def _rebuild_row_map(self) -> None:
        self._row_by_card.clear()
        for row in range(self._data_table.rowCount()):
            item = self._data_table.item(row, 1)
            if item is not None:
                self._row_by_card[self._row_key(item.text())] = row

    def add_output_row(
        self, sino, card_sino, chip_no, status: str = ROW_FINISHED
    ) -> int:
        """Append one card row; returns its 1-based LIVE OUTPUT row number.

        *status* selects the row colour: processing (blue), finished (green)
        or rejected (red).
        """
        row = self._data_table.rowCount()
        self._data_table.insertRow(row)
        # With a manual card selection, card #N shows the N-th selected data
        # row (not the table position, which skips cards that were not output).
        try:
            card_index = int(sino) - 1
        except (TypeError, ValueError):
            card_index = -1
        if 0 <= card_index < len(self._manual_row_numbers):
            sno = self._manual_row_numbers[card_index]
        else:
            sno = row + 1
        values = (sno, sino, card_sino, chip_no)
        for column, value in enumerate(values):
            item = QTableWidgetItem(self._cell_text(value))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._data_table.setItem(row, column, item)
        self._row_by_card[self._row_key(sino)] = row
        self._apply_row_status(row, status)
        self._data_table.scrollToBottom()
        self._update_counter()
        return sno

    def has_output_row(self, card_number) -> bool:
        return self._row_for(card_number) is not None

    def output_row_status(self, card_number) -> str | None:
        row = self._row_for(card_number)
        if row is None:
            return None
        item = self._data_table.item(row, 0)
        if item is None:
            return None
        return item.data(self._ROW_STATUS_ROLE)

    def output_row_sno(self, card_number) -> str | None:
        row = self._row_for(card_number)
        if row is None:
            return None
        item = self._data_table.item(row, 0)
        return item.text() if item is not None else None

    def update_output_row(
        self,
        card_number,
        *,
        card_sino=None,
        chip_no=None,
        status: str | None = None,
    ) -> bool:
        """Update a live output row's data cells and/or colour *status*."""
        row = self._row_for(card_number)
        if row is None:
            return False
        for column, value in ((2, card_sino), (3, chip_no)):
            if value is None:
                continue
            item = self._data_table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._data_table.setItem(row, column, item)
            item.setText(self._cell_text(value))
        if status is not None:
            self._apply_row_status(row, status)
        return True

    def set_output_row_status(self, card_number, status: str) -> bool:
        row = self._row_for(card_number)
        if row is None:
            return False
        self._apply_row_status(row, status)
        return True

    def drop_output_rows_after(self, card_number: int) -> None:
        """Remove live output rows whose SINo is above *card_number*.

        A manual LAST CARD COMPLETED of N restarts numbering at N+1, so rows
        for the older cards above N would be stale.
        """
        for row in reversed(range(self._data_table.rowCount())):
            item = self._data_table.item(row, 1)
            try:
                sino = int(item.text()) if item is not None else 0
            except ValueError:
                continue
            if sino > card_number:
                self._data_table.removeRow(row)
        self._rebuild_row_map()
        self._update_counter()

    def _update_counter(self) -> None:
        self._cards_counter_lbl.setText(
            f"Cards: {self._data_table.rowCount()} / {self._cards_total}"
        )

    @property
    def output_rows(self) -> list[tuple[str, ...]]:
        """All live output rows as (#, SINo, CardSINo, ChipNo) tuples."""
        rows = []
        for r in range(self._data_table.rowCount()):
            rows.append(
                tuple(
                    self._data_table.item(r, c).text()
                    if self._data_table.item(r, c)
                    else ""
                    for c in range(self._data_table.columnCount())
                )
            )
        return rows

    # ── Reset ─────────────────────────────────────────────────────────────
    def set_job_name(self, data_path: str) -> None:
        import os

        self._job_base = (
            os.path.splitext(os.path.basename(data_path))[0] if data_path else "production"
        )

    @property
    def logs_saved(self) -> bool:
        return self._logs_saved

    def _get_output_dir(self) -> str:
        import os
        base_dir = ""
        if getattr(self, "_output_folder_getter", None) is not None:
            base_dir = (self._output_folder_getter() or "").strip()
        if not base_dir:
            base_dir = os.path.join(os.path.expanduser("~"), "CardProcessSystem_Output")
        os.makedirs(base_dir, exist_ok=True)
        return base_dir

    def set_main_logs_getter(self, getter) -> None:
        self._main_logs_getter = getter

    def _save_logs(self) -> None:
        import os
        default_path = os.path.join(self._get_output_dir(), f"{self._job_base}_logs.txt")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Logs", default_path, "Text Files (*.txt);;All Files (*)"
        )
        if not path:
            return
        getter = getattr(self, "_main_logs_getter", None)
        content = (getter() if getter is not None else "") or ""
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content + ("\n" if content and not content.endswith("\n") else ""))
        self._logs_saved = True
        self._emit_log("OK", f"Saved main logs -> {path}")

    def _save_output(self) -> None:
        import os
        default_path = os.path.join(self._get_output_dir(), f"{self._job_base}_output.csv")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Output", default_path, "CSV Files (*.csv);;All Files (*)"
        )
        if not path:
            return
        lines = ["SINo,CardSINo,ChipNo"]
        for row in self.output_rows:
            lines.append(",".join(row[1:]))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        self._logs_saved = True
        self._emit_log(
            "OK", f"Saved live output ({len(self.output_rows)} row(s)) -> {path}"
        )

    def set_rejection_lines_getter(self, getter) -> None:
        """Set the callable returning runnable rejection-file lines.

        The main window supplies the original data rows of BAD and
        unprocessed cards (see app/rejection.py).
        """
        self._rejection_lines_getter = getter

    def _rejection_lines(self) -> list[str]:
        if self._rejection_lines_getter is None:
            return []
        try:
            return list(self._rejection_lines_getter() or [])
        except Exception:
            return []

    @staticmethod
    def _write_lines(path: str, lines: list[str]) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            if lines:
                fh.write("\n".join(lines) + "\n")

    def _save_reject(self) -> None:
        import os
        reject_lines = self._rejection_lines()
        if not reject_lines:
            QMessageBox.information(
                self,
                "Save Reject File",
                "No rejected or unprocessed cards to save.\n\n"
                "A card goes into the rejection file when a device reports "
                "BAD for it, or when it entered production but produced no "
                "live output row.",
            )
            return
        default_path = os.path.join(self._get_output_dir(), f"{self._job_base}_reject.in")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Reject File", default_path, "IN Files (*.in);;All Files (*)"
        )
        if not path:
            return
        self._write_lines(path, reject_lines)
        self._logs_saved = True
        self._emit_log(
            "OK",
            f"Saved rejection file ({len(reject_lines)} line(s)) -> {path}",
        )

    def set_output_folder_getter(self, getter) -> None:
        self._output_folder_getter = getter

    def _save_all(self) -> None:
        import os

        base_dir = ""
        if getattr(self, "_output_folder_getter", None) is not None:
            base_dir = (self._output_folder_getter() or "").strip()
        if not base_dir:
            base_dir = os.path.join(os.path.expanduser("~"), "CardProcessSystem_Output")
        target_dir = os.path.join(base_dir, self._job_base)
        os.makedirs(target_dir, exist_ok=True)
        log_path = os.path.join(target_dir, f"{self._job_base}_logs.txt")
        csv_path = os.path.join(target_dir, f"{self._job_base}_output.csv")
        rej_path = os.path.join(target_dir, f"{self._job_base}_reject.in")

        getter = getattr(self, "_main_logs_getter", None)
        log_content = (getter() if getter is not None else "") or ""
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(log_content + ("\n" if log_content and not log_content.endswith("\n") else ""))
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("SINo,CardSINo,ChipNo\n" + "\n".join(",".join(r[1:]) for r in self.output_rows) + "\n")
        self._write_lines(rej_path, self._rejection_lines())
        self._logs_saved = True
        self._emit_log(
            "OK", f"Saved all production files ({len(self.output_rows)} output row(s)) -> {target_dir}"
        )
        QMessageBox.information(self, "Save All", f"All files saved to:\n{target_dir}")

    def auto_save_all(self, folder: str, base_name: str) -> None:
        """Auto-save live output, logs and the rejection file on close/crash."""
        reject_lines = self._rejection_lines()
        if not (
            self._plc_log.toPlainText().strip()
            or self._laser_log.toPlainText().strip()
            or self.output_rows
            or reject_lines
        ):
            return
        import os

        safe_base = os.path.splitext(os.path.basename(base_name))[0] if base_name else "production"
        target_dir = os.path.join(folder, safe_base)
        os.makedirs(target_dir, exist_ok=True)
        log_path = os.path.join(target_dir, f"{safe_base}_logs.txt")
        csv_path = os.path.join(target_dir, f"{safe_base}_output.csv")
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(
                "=== PLC EXCHANGE LOG ===\n"
                + self._plc_log.toPlainText()
                + "\n\n=== LASER EXCHANGE LOG ===\n"
                + self._laser_log.toPlainText()
                + "\n"
            )
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("SINo,CardSINo,ChipNo\n" + "\n".join(",".join(r[1:]) for r in self.output_rows) + "\n")
        if reject_lines:
            self._write_lines(
                os.path.join(target_dir, f"{safe_base}_reject.in"), reject_lines
            )
        self._logs_saved = True
        self._emit_log(
            "OK",
            f"Auto-saved production files ({len(self.output_rows)} output row(s)) -> {target_dir}",
        )

    def clear_output(self) -> None:
        """Clear only the live output table (counter total kept)."""
        self._data_table.setRowCount(0)
        self._row_by_card.clear()
        self._update_counter()

    def clear_all(self) -> None:
        """Clear exchange logs, device logs and the output table (total kept)."""
        self._plc_log.clear()
        self._contact_logs.clear()
        self._nfc_logs.clear()
        self._laser_logs.clear()
        self._laser_log.clear()
        self.clear_output()
        self._emit_log("INFO", "Cleared production logs and live output.")
