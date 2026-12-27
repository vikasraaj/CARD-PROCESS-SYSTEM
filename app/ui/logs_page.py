"""LOGS page: PLC/laser exchange logs + live output data (from Card Perso).

Layout copies the Card Perso System LOGS window's red-box panel:
left column (1/3) holds the PLC EXCHANGE LOG (TIME / INPUT -> RESULT,
with a Clear button) above the LASER EXCHANGE LOG; the right column
(2/3) holds LIVE OUTPUT DATA (# / SINo / CardSINo / ChipNo) with a
"Cards: done / total" counter.

Rows are fed through the public ``add_*`` methods.  The main window
wires the events this app already has (PLC error edges, initialize/run
handshakes, device-testing exchanges) into them; the future production
engine will feed card results via ``add_output_row``.
"""

from __future__ import annotations

import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..theme import PALETTE, set_class
from .widgets import SectionLabel, button

#: Live output table column headers (after the leading "#" column).
OUT_COLUMNS = ("SINo", "CardSINo", "ChipNo")
_MAX_PLC_LINES = 2000


def _now() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


class LogsPage(QWidget):
    """PLC exchange log, laser exchange log and live output data."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards_total = 0
        self._build()

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)
        root.addWidget(SectionLabel("LOGS"))

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(6)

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
        self._plc_clear_btn = button("✕ Clear", "ToolButton")
        self._plc_clear_btn.setFixedHeight(22)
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

        laser_title = QLabel("LASER EXCHANGE LOG")
        set_class(laser_title, "PanelTitle")
        left_layout.addWidget(laser_title)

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

    # ── Laser exchange log ────────────────────────────────────────────────
    def add_laser_transaction(
        self, direction: str, data: str, timestamp: str | None = None
    ) -> None:
        """Append one laser transaction (IN = laser asked, OUT = we sent)."""
        ts = timestamp or _now()
        if direction.upper() == "IN":
            prefix, color = "ASK", PALETTE["accent"]
        else:
            prefix, color = "OUT", PALETTE["connected"]
        self._laser_log.append(
            f'<span style="color:{PALETTE["text_muted"]};">[{ts}]</span>  '
            f'<span style="color:{color};"><b>{prefix}</b>  {data}</span>'
        )

    # ── Live output data ──────────────────────────────────────────────────
    def set_cards_total(self, total: int) -> None:
        self._cards_total = max(0, int(total))
        self._update_counter()

    def add_output_row(self, sino, card_sino, chip_no) -> int:
        """Append one produced card row; returns its 1-based row number."""
        row = self._data_table.rowCount()
        self._data_table.insertRow(row)
        values = (row + 1, sino, card_sino, chip_no)
        for column, value in enumerate(values):
            text = "-" if value is None or str(value) == "" else str(value)
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._data_table.setItem(row, column, item)
        self._data_table.scrollToBottom()
        self._update_counter()
        return row + 1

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
    def clear_all(self) -> None:
        """Clear both exchange logs and the output table (counter total kept)."""
        self._plc_log.clear()
        self._laser_log.clear()
        self._data_table.setRowCount(0)
        self._update_counter()
