"""CONTROLS page: job/file settings panel (copied from Card Perso System).

The rows and controls mirror the Card Perso CONTROL window's settings
box: format/data file loading with previews, re-run rejected cards,
APDU script loading, output folder, laser columns, chip-number window,
EZD/test-data selection, manual card selection, and last-card-completed.

This app has no production job engine yet, so the settings are held by
this page (exposed as properties for the future engine) and every
action is local file/dialog work on the GUI thread — no hardware I/O.
"""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QSettings, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..apdu import APDUScript
from ..rejection import split_row as _split_row, strip_serial_column
from ..theme import set_class
from .widgets import Card, SectionLabel, button


def _read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        return [line.rstrip("\r\n") for line in handle]


class ControlsPage(QWidget):
    """File/job settings copied from the Card Perso CONTROL window."""

    log_message = pyqtSignal(str, str)
    data_file_changed = pyqtSignal(str)  # level, message
    manual_selection_changed = pyqtSignal(list)
    #: Emitted when the effective feeder card total changes (data file load
    #: or manual card selection pattern).
    card_total_changed = pyqtSignal(int)
    #: Emitted when the operator manually sets LAST CARD COMPLETED (#N).
    last_card_set_manually = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._format_path = ""
        self._data_path = ""
        self._data_lines: list[str] = []
        self._header_rows = 0
        #: Original serial number for each data row (parallel to data rows,
        #: excluding the optional header).  Kept when a rejection file with
        #: SERIAL_NO metadata is loaded.
        self._row_serials: list[int] | None = None
        self._cardno_col = 1
        self._pnumber_col = 0
        self._apdu_script: APDUScript | None = None
        self._apdu_path = ""
        self._output_dir = str(Path.home())
        self._laser_columns = 3
        self._chipno_start = 1
        self._chipno_length = 0
        self._ezd_file = ""
        self._test_data = ""
        self._rerun_path = ""
        self._pre_rerun_snapshot: tuple[str, list[str], list[int] | None] | None = None
        self._manual_active = False
        self._manual_selection: list[int] = []
        self._last_completed = 0
        self._total_cards = 0
        self._build()
        self._restore_persisted_paths()

    def _save_persisted_paths(self) -> None:
        settings = QSettings("Techware", "CardProcessSystem")
        settings.setValue("controls/format_path", self._format_path)
        settings.setValue("controls/data_path", self._data_path)
        settings.setValue("controls/output_dir", self._output_dir)
        settings.setValue("controls/apdu_path", self._apdu_path)
        settings.sync()

    def _restore_persisted_paths(self) -> None:
        settings = QSettings("Techware", "CardProcessSystem")
        fmt = str(settings.value("controls/format_path", "") or "")
        data = str(settings.value("controls/data_path", "") or "")
        out = str(settings.value("controls/output_dir", "") or "")
        apdu = str(settings.value("controls/apdu_path", "") or "")
        if out and os.path.isdir(out):
            self._output_dir = out
            self._output_field.setText(out)
        if fmt and os.path.isfile(fmt):
            self._format_path = fmt
            self._format_field.setText(fmt)
            self._format_columns = [l.strip() for l in _read_lines(fmt) if l.strip()]
            self._format_preview_btn.setEnabled(True)
            self._data_btn.setEnabled(True)
        if data and os.path.isfile(data):
            try:
                loaded = [l for l in _read_lines(data) if l.strip()]
                loaded, serials = strip_serial_column(loaded)
            except (OSError, ValueError):
                loaded, serials = [], None
            if loaded:
                self._data_path = data
                self._data_field.setText(data)
                self._data_lines = loaded
                self._row_serials = serials
                self._refresh_header_layout()
                self._refresh_active_total(emit=False)
                self._sync_manual_ui()
                self._data_preview_btn.setEnabled(True)
                self._start_line_btn.setEnabled(True)
        if apdu and os.path.isfile(apdu):
            try:
                script = APDUScript.load(apdu)
            except Exception:
                pass
            else:
                self._apdu_script = script
                self._apdu_path = apdu
                self._script_field.setText(os.path.basename(apdu))
                self._script_field.setToolTip(apdu)
                self._script_preview_btn.setEnabled(True)

    # ── Public settings (for the future production engine) ────────────────
    @property
    def format_file(self) -> str:
        return self._format_path

    @property
    def data_file(self) -> str:
        return self._data_path

    @property
    def data_lines(self) -> list[str]:
        return list(self._data_lines)

    def data_row_count(self) -> int:
        """Number of card data rows (a header line is not counted)."""
        return max(0, len(self._data_lines) - self._header_rows)

    def _data_row_ordinal(self, card_number: int) -> int | None:
        """1-based data-row ordinal (header excluded) for *card_number*.

        When manual card selection is active, card #1 maps to the first
        selected row, card #2 to the second and so on (the feeder pattern);
        otherwise card #N maps directly to data row N.
        """
        try:
            number = int(card_number)
        except (TypeError, ValueError):
            return None
        if number < 1:
            return None
        total = self.data_row_count()
        if self._manual_active and self._manual_selection:
            if number > len(self._manual_selection):
                return None
            ordinal = int(self._manual_selection[number - 1])
        else:
            if number > total:
                return None
            ordinal = number
        if ordinal < 1 or ordinal > total:
            return None
        return ordinal

    def _data_line_index(self, card_number: int) -> int | None:
        """Index into ``_data_lines`` for 1-based *card_number*, or None."""
        if self._row_serials and card_number in self._row_serials:
            ordinal = self._row_serials.index(card_number) + 1
        else:
            ordinal = self._data_row_ordinal(card_number)
        if ordinal is None:
            return None
        index = self._header_rows + ordinal - 1
        if index < 0 or index >= len(self._data_lines):
            return None
        return index

    def _serial_for_ordinal(self, ordinal: int) -> int | None:
        total = self.data_row_count()
        if ordinal < 1 or ordinal > total:
            return None
        if self._row_serials is not None and len(self._row_serials) == total:
            return int(self._row_serials[ordinal - 1])
        return int(ordinal)

    def serial_for(self, card_number: int) -> int | None:
        """Original data-row serial number for 1-based *card_number*.

        Normal data files use 1..N data rows (header excluded).  A loaded
        rejection file keeps its original ``SERIAL_NO`` values.
        """
        ordinal = self._data_row_ordinal(card_number)
        if ordinal is None:
            return None
        return self._serial_for_ordinal(ordinal)

    def data_row_cells(self, card_number: int) -> list[str] | None:
        """Return the data-file row cells for 1-based *card_number* (see
        ``_data_row_ordinal`` for the card-number mapping)."""
        index = self._data_line_index(card_number)
        if index is None:
            return None
        return _split_row(self._data_lines[index])

    def data_row_line(self, card_number: int) -> str | None:
        """Return the raw data-file line for *card_number* (metadata serial
        column excluded when the active file was a rejection file)."""
        index = self._data_line_index(card_number)
        if index is None:
            return None
        return self._data_lines[index]

    def data_header_line(self) -> str:
        """Header line to put on a generated data/rejection file, or "".

        The data file's own header when it has one, otherwise the format
        file's header when a format file is loaded, otherwise "" (the
        generated file is then headerless, like the original).
        """
        if self._header_rows and self._data_lines:
            return self._data_lines[0]
        if self._format_path:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
            except OSError:
                return ""
            return fmt_lines[0] if fmt_lines else ""
        return ""

    def pnumber_for(self, card_number: int) -> str:
        """Return the job file's PNUMBER (sent to the laser) for *card_number*.

        ``""`` when the card has no data row.  The PNUMBER column is taken
        from the header; without one, the first column is used.
        """
        cells = self.data_row_cells(card_number)
        if not cells or not 0 <= self._pnumber_col < len(cells):
            return ""
        return cells[self._pnumber_col].strip()

    def card_no_for(self, card_number: int) -> str:
        """Return the job file's CARDNO for 1-based *card_number*.

        The CARDNO column comes from the format file header when loaded,
        or from a header row in the data file; otherwise the second
        column (PNUMBER, CARDNO) is used.  Returns ``""`` when unavailable.
        """
        cells = self.data_row_cells(card_number)
        if not cells:
            return ""
        if 0 <= self._cardno_col < len(cells):
            return cells[self._cardno_col]
        return ""

    def _refresh_header_layout(self) -> None:
        """Detect a data-file header row and the CARDNO column index."""
        fmt_cols: list[str] = []
        if self._format_path:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
                if fmt_lines:
                    fmt_cols = _split_row(fmt_lines[0])
            except OSError:
                fmt_cols = []
        first = _split_row(self._data_lines[0]) if self._data_lines else []
        header_words = {"PNUMBER", "CARDNO", "CARD_NO", "CARD NO"}
        header_detected = False
        if first:
            upper_first = [cell.strip().upper() for cell in first]
            upper_fmt = [cell.strip().upper() for cell in fmt_cols]
            if upper_fmt and upper_first[: len(upper_fmt)] == upper_fmt:
                header_detected = True
            elif any(cell in header_words for cell in upper_first):
                header_detected = True
        self._header_rows = 1 if header_detected else 0
        header_cells = first if header_detected else (fmt_cols or first)
        upper_cols = [cell.strip().upper() for cell in header_cells]
        self._cardno_col = 1 if len(header_cells) > 1 else 0
        self._pnumber_col = 0
        for index, name in enumerate(upper_cols):
            if name in ("CARDNO", "CARD_NO", "CARD NO") or "CARDNO" in name:
                self._cardno_col = index
                break
        for index, name in enumerate(upper_cols):
            if name == "PNUMBER":
                self._pnumber_col = index
                break
        row_count = max(0, len(self._data_lines) - self._header_rows)
        if self._row_serials is None or len(self._row_serials) != row_count:
            self._row_serials = list(range(1, row_count + 1))

    @property
    def apdu_script(self) -> APDUScript | None:
        return self._apdu_script

    @property
    def output_dir(self) -> str:
        return self._output_dir

    @property
    def laser_columns(self) -> int:
        return self._laser_columns

    @property
    def chipno_start(self) -> int:
        return self._chipno_start

    @property
    def chipno_length(self) -> int:
        return self._chipno_length

    @property
    def ezd_file(self) -> str:
        return self._ezd_file

    @property
    def test_data(self) -> str:
        return self._test_data

    @property
    def rerun_file(self) -> str:
        return self._rerun_path if self._rerun_chk.isChecked() else ""

    @property
    def manual_active(self) -> bool:
        return self._manual_active

    @property
    def manual_selection(self) -> list[int]:
        """Selected data-row serial numbers (in feeder/file order)."""
        result: list[int] = []
        for ordinal in self._manual_selection:
            serial = self._serial_for_ordinal(int(ordinal))
            if serial is not None:
                result.append(serial)
        return result

    @property
    def last_completed(self) -> int:
        return self._last_completed

    def active_card_count(self) -> int:
        """Number of cards the feeder will present in the active pattern.

        With manual card selection ON this is the selected row count;
        otherwise it is the full data-file row count.
        """
        if self._manual_active and self._manual_selection:
            total = self.data_row_count()
            return sum(1 for n in self._manual_selection if 1 <= int(n) <= total)
        return self.data_row_count()

    def _refresh_active_total(self, emit: bool = True) -> int:
        total = self.active_card_count()
        changed = total != self._total_cards
        self._total_cards = total
        if emit and changed:
            self.card_total_changed.emit(total)
        return total

    @property
    def total_cards(self) -> int:
        """Total number of cards in the active feeder pattern."""
        return self._total_cards

    def set_total_cards(self, count: int) -> None:
        """Set the total number of cards in the active feeder pattern."""
        self._total_cards = max(0, int(count))

    def is_last_card(self, card_number: int) -> bool:
        """Return True if *card_number* is the last card in the active pattern."""
        if self._row_serials:
            return card_number == self._row_serials[-1]
        return self._total_cards > 0 and card_number == self._total_cards

    # ── Build ─────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)
        root.addWidget(SectionLabel("CONTROLS"))

        panel = Card("Panel")
        panel.setStyleSheet(
            "Card { border-radius: 14px; } "
            "Card QPushButton, Card QLineEdit { border-radius: 10px; }"
        )
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        # Format file row.
        self._format_btn = self._action_button(
            "LOAD FORMAT FILE", self._load_format, width=210
        )
        self._format_field = self._field("No format loaded (DL_FORMAT.txt)")
        self._format_preview_btn = self._action_button(
            "Preview", self._preview_format, width=110, enabled=False
        )
        layout.addLayout(self._row(self._format_btn, self._format_field, self._format_preview_btn))

        # Data file row.
        self._data_btn = self._action_button(
            "LOAD DATA FILE", self._load_data, width=210, enabled=False
        )
        self._data_field = self._field("No file loaded")
        self._data_preview_btn = self._action_button(
            "Preview", self._preview_data, width=110, enabled=False
        )
        layout.addLayout(self._row(self._data_btn, self._data_field, self._data_preview_btn))

        # Re-run rejected cards row.
        self._rerun_chk = QCheckBox("RE-RUN REJECTED CARDS")
        self._rerun_chk.setMinimumHeight(36)
        self._rerun_chk.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rerun_chk.setToolTip(
            "Load a rejection file (saved by this system for BAD or "
            "unprocessed cards) as the data file: numbering restarts at "
            "card #1 for its rows, in file order. Unticking restores the "
            "previously loaded data file."
        )
        self._rerun_chk.toggled.connect(self._on_rerun_toggled)
        self._rerun_field = self._field("Tick to load a rejection file")
        self._rerun_btn = self._action_button(
            "Choose", self._load_rejection_file, width=110, enabled=False
        )
        self._rerun_preview_btn = self._action_button(
            "Preview", self._preview_rerun, width=100, enabled=False
        )
        layout.addLayout(
            self._row(
                self._rerun_chk,
                self._rerun_field,
                self._rerun_btn,
                self._rerun_preview_btn,
            )
        )

        # APDU script row.
        self._script_btn = self._action_button(
            "LOAD APDU SCRIPT", self._load_script, width=210
        )
        self._script_field = self._field("No script loaded")
        self._script_preview_btn = self._action_button(
            "Preview", self._preview_script, width=110, enabled=False
        )
        layout.addLayout(self._row(self._script_btn, self._script_field, self._script_preview_btn))

        # Output folder row.
        self._output_btn = self._action_button(
            "OUTPUT FOLDER", self._select_output_dir, width=210
        )
        self._output_field = self._field(self._output_dir)
        layout.addLayout(self._row(self._output_btn, self._output_field))

        # Laser columns row.
        self._laser_btn = self._action_button(
            "LASER COLUMNS", self._set_laser_columns, width=210, enabled=True
        )
        self._laser_field = self._field(
            f"Laser will demand {self._laser_columns} columns per card"
        )
        layout.addLayout(self._row(self._laser_btn, self._laser_field))

        # ChipNo digits row.
        self._chipno_btn = self._action_button(
            "CHIPNO DIGITS", self._set_chipno_window, width=210
        )
        self._chipno_field = self._field(self._chipno_summary())
        layout.addLayout(self._row(self._chipno_btn, self._chipno_field))

        # EZD file + test data row.
        self._ezd_field = self._field("", placeholder="Select EZCAD .ezd file (admin)")
        self._ezd_btn = self._action_button("SELECT EZD", self._select_ezd, width=150)
        self._test_data_field = self._field(
            "", placeholder="Test data (e.g. TEST123)", editable=True
        )
        self._test_data_field.textChanged.connect(
            lambda v: setattr(self, "_test_data", v.strip())
        )
        layout.addLayout(
            self._row(self._ezd_field, self._ezd_btn, self._test_data_field, stretches=(3, 0, 2))
        )

        # Manual card selection row.
        self._manual_toggle = button("MANUAL CARD SELECTION", "IoBankButton")
        self._manual_toggle.setCheckable(True)
        self._manual_toggle.setMinimumHeight(36)
        self._manual_toggle.setMinimumWidth(210)
        self._manual_toggle.clicked.connect(self._on_manual_toggled)
        self._manual_select_btn = self._action_button(
            "SELECT ROWS", self._open_manual_selection_dialog, width=150
        )
        self._manual_preview_btn = self._action_button(
            "PREVIEW", self._preview_manual_selection, width=110
        )
        self._manual_toggle.setToolTip(
            "Show the selected cards in the order the PLC will present them."
        )
        self._manual_preview_btn.setToolTip(
            "Show the selected cards in the order the PLC will present them."
        )
        self._manual_field = self._field("–")
        self._manual_count_lbl = QLabel("0 card(s)")
        set_class(self._manual_count_lbl, "Hint")
        layout.addLayout(
            self._row(
                self._manual_toggle,
                self._manual_select_btn,
                self._manual_preview_btn,
                self._manual_field,
                self._manual_count_lbl,
                stretches=(0, 0, 0, 1, 0),
            )
        )

        # Last card completed row.
        self._start_line_btn = self._action_button(
            "LAST CARD COMPLETED", self._set_start_line, width=210, enabled=False
        )
        self._start_line_field = self._field(self._start_line_text(0))
        layout.addLayout(
            self._row(self._start_line_btn, self._start_line_field)
        )

        root.addWidget(panel)
        root.addStretch(1)

    # ── Widget helpers ────────────────────────────────────────────────────
    def _action_button(self, text, slot, width=150, enabled=True):
        btn = button(text, "ToolButton")
        btn.setMinimumHeight(36)
        btn.setMinimumWidth(width)
        btn.setEnabled(enabled)
        btn.clicked.connect(slot)
        return btn

    def _field(self, text, placeholder="", editable=False):
        field = QLineEdit(text)
        set_class(field, "DeviceInput")
        field.setMinimumHeight(36)
        field.setReadOnly(not editable)
        if placeholder:
            field.setPlaceholderText(placeholder)
        return field

    @staticmethod
    def _row(*widgets, stretches=None):
        row = QHBoxLayout()
        row.setSpacing(10)
        for i, widget in enumerate(widgets):
            stretch = stretches[i] if stretches else (1 if i == 1 and len(widgets) > 1 else 0)
            row.addWidget(widget, stretch=stretch)
        return row

    # ── Format / data files ───────────────────────────────────────────────
    def _load_format(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Format File", "", "Format Files (*.txt *.csv);;All Files (*)"
        )
        if not path:
            return
        try:
            lines = [line for line in _read_lines(path) if line.strip()]
        except OSError as exc:
            self.log_message.emit("ERROR", f"Cannot read format file: {exc}")
            QMessageBox.warning(self, "Load Format File", f"Cannot read format file:\n{exc}")
            return
        if len(lines) != 1:
            msg = f"Format file must contain exactly 1 line (found {len(lines)})."
            self.log_message.emit("ERROR", msg)
            QMessageBox.warning(self, "Invalid Format File", msg)
            return
        self._format_path = path
        self._save_persisted_paths()
        self._data_btn.setEnabled(True)
        self._format_field.setText(os.path.basename(path))
        self._format_field.setToolTip(path)
        self._format_preview_btn.setEnabled(True)
        self._refresh_header_layout()
        self.log_message.emit("OK", f"Format file loaded: {os.path.basename(path)}")
        self._refresh_laser_info()

    def _load_data(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load Data File",
            "",
            "Data Files (*.txt *.csv *.in);;All Files (*)",
        )
        if not path:
            return
        try:
            lines = [line for line in _read_lines(path) if line.strip()]
            lines, serials = strip_serial_column(lines)
        except (OSError, ValueError) as exc:
            self.log_message.emit("ERROR", f"Cannot read data file: {exc}")
            QMessageBox.warning(self, "Load Data File", f"Cannot read data file:\n{exc}")
            return
        if not lines:
            msg = "The data file is empty - no card rows were found."
            self.log_message.emit("ERROR", msg)
            QMessageBox.warning(self, "Empty Data File", msg)
            return
        if self._format_path and lines:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
                if fmt_lines:
                    fmt_cols = len(_split_row(fmt_lines[0]))
                    data_cols = len(_split_row(lines[0]))
                    if fmt_cols != data_cols:
                        msg = (
                            f"Column count mismatch: Format file has {fmt_cols} column(s), "
                            f"but data file has {data_cols} column(s)."
                        )
                        self.log_message.emit("ERROR", msg)
                        QMessageBox.warning(self, "Column Mismatch", msg)
                        return
            except OSError:
                pass
        self._activate_data_file(path, lines, serials=serials)

    def _activate_data_file(
        self,
        path: str,
        lines: list[str],
        *,
        persist: bool = True,
        serials: list[int] | None = None,
    ) -> None:
        """Make *lines* (from *path*) the active data file and notify.

        Shared by LOAD DATA FILE and by loading a rejection file for a
        re-run, so a rejection file runs exactly like a normal data file.
        A rejection file is not persisted as the data file (``persist``
        False): restarting the app restores the original job, not the
        rejection file.  *serials* keeps original row serial numbers when
        the source file carried a ``SERIAL_NO`` metadata column.
        """
        same_file = (
            os.path.abspath(path) == os.path.abspath(self._data_path)
            if self._data_path
            else False
        )
        self._data_path = path
        if persist:
            self._save_persisted_paths()
        self._data_lines = list(lines)
        self._row_serials = list(serials) if serials is not None else None
        self._refresh_header_layout()
        reset_manual = False
        if not same_file:
            # A different job: progress/manual rows belonged to the old file.
            self._last_completed = 0
            self._manual_selection = []
            self._manual_active = False
            self._manual_toggle.blockSignals(True)
            self._manual_toggle.setChecked(False)
            self._manual_toggle.blockSignals(False)
            self._sync_manual_ui()
            reset_manual = True
        self._refresh_active_total(emit=False)
        self.data_file_changed.emit(path)
        if reset_manual:
            self.manual_selection_changed.emit([])
        self.card_total_changed.emit(self._total_cards)
        self._data_field.setText(
            f"{os.path.basename(path)} ({self.data_row_count()} rows)"
        )
        self._data_field.setToolTip(path)
        self._data_preview_btn.setEnabled(True)
        self._laser_btn.setEnabled(True)
        self._start_line_btn.setEnabled(True)
        self._start_line_field.setText(self._start_line_text(self._last_completed))
        self._refresh_laser_info()
        self.log_message.emit(
            "OK",
            f"Data file loaded: {os.path.basename(path)} ({self.data_row_count()} cards)",
        )

    def _available_columns(self) -> int:
        """Columns the laser can demand: format header, else first data row."""
        source = ""
        if self._format_path:
            try:
                lines = _read_lines(self._format_path)
                source = lines[0] if lines else ""
            except OSError:
                source = ""
        if not source and self._data_lines:
            source = self._data_lines[0]
        return len(_split_row(source)) if source.strip() else 0

    def _refresh_laser_info(self) -> None:
        available = self._available_columns()
        if self._data_path:
            self._laser_field.setText(
                f"Laser will demand {self._laser_columns} columns per card "
                f"(available: {available})"
            )
        else:
            self._laser_field.setText(
                f"Laser will demand {self._laser_columns} columns per card"
            )

    def _set_laser_columns(self) -> None:
        available = self._available_columns()
        max_cols = 3
        value, ok = QInputDialog.getInt(
            self,
            "Laser Columns",
            "Laser columns demanded per card (1 - {max_cols}):".format(max_cols=max_cols),
            max(1, min(self._laser_columns, max_cols)),
            1,
            max_cols,
            1,
        )
        if not ok:
            return
        self._laser_columns = value
        self._refresh_laser_info()
        self.log_message.emit("INFO", f"Laser column count set to: {value}")

    # ── Re-run rejected cards ─────────────────────────────────────────────
    def _on_rerun_toggled(self, checked: bool) -> None:
        self._rerun_btn.setEnabled(checked)
        if checked:
            return
        active_rerun = self._rerun_path
        self._rerun_path = ""
        self._rerun_field.setText("Tick to load a rejection file")
        self._rerun_field.setToolTip("")
        self._rerun_preview_btn.setEnabled(False)
        # Restore the data file that was active before the rejection file.
        snapshot = self._pre_rerun_snapshot
        self._pre_rerun_snapshot = None
        if (
            snapshot
            and active_rerun
            and self._data_path
            and os.path.abspath(self._data_path) == os.path.abspath(active_rerun)
        ):
            self._activate_data_file(snapshot[0], snapshot[1], serials=snapshot[2])
            self.log_message.emit(
                "INFO",
                f"Re-run off - restored data file: {os.path.basename(snapshot[0])}",
            )

    def _load_rejection_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select the rejection file to re-run",
            self._output_dir or str(Path.home()),
            "Rejection files (*_reject.in *_rejection.in *.in);;Text files (*.txt);;All files (*)",
        )
        if not path:
            return
        try:
            raw_lines = [line for line in _read_lines(path) if line.strip()]
            lines, serials = strip_serial_column(raw_lines)
        except (OSError, ValueError) as exc:
            self.log_message.emit("ERROR", f"Cannot read rejection file: {exc}")
            QMessageBox.warning(self, "Load Rejection File", f"Cannot read rejection file:\n{exc}")
            return
        if not lines:
            msg = "The rejection file is empty - no rejected cards to re-run."
            self.log_message.emit("ERROR", msg)
            QMessageBox.warning(self, "Empty Rejection File", msg)
            return
        # Validate against the current format/header layout before swapping
        # jobs: a rejection file must be a runnable data file.
        old_lines = list(self._data_lines)
        old_serials = list(self._row_serials) if self._row_serials is not None else None
        self._data_lines = lines
        self._row_serials = list(serials) if serials is not None else None
        self._refresh_header_layout()
        count = self.data_row_count()
        if count < 1:
            self._data_lines = old_lines
            self._row_serials = old_serials
            self._refresh_header_layout()
            msg = "The rejection file has no card rows - nothing to re-run."
            self.log_message.emit("ERROR", msg)
            QMessageBox.warning(self, "Empty Rejection File", msg)
            return
        if self._pre_rerun_snapshot is None and self._data_path:
            self._pre_rerun_snapshot = (self._data_path, old_lines, old_serials)
        self._rerun_path = path
        self._rerun_field.setText(os.path.basename(path))
        self._rerun_field.setToolTip(path)
        self._rerun_preview_btn.setEnabled(True)
        self._activate_data_file(path, lines, persist=False, serials=serials)
        self.log_message.emit(
            "OK",
            f"Rejection file loaded to re-run: {os.path.basename(path)} ({count} cards)",
        )

    # ── APDU script ───────────────────────────────────────────────────────
    def _load_script(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load APDU Script", "", "APDU Scripts (*.txt *.csv *.in *.apdu);;All Files (*)"
        )
        if not path:
            return
        try:
            script = APDUScript.load(path)
        except Exception as exc:
            self.log_message.emit("ERROR", f"APDU script could not be loaded: {exc}")
            QMessageBox.warning(self, "Load APDU Script", f"Cannot load APDU script:\n{exc}")
            return
        self._apdu_script = script
        self._apdu_path = path
        self._save_persisted_paths()
        self._script_field.setText(os.path.basename(path))
        self._script_field.setToolTip(path)
        self._script_preview_btn.setEnabled(True)
        self.log_message.emit(
            "OK", f"APDU script loaded: {os.path.basename(path)} ({len(script)} steps)"
        )

    # ── Output folder / EZD / test data ───────────────────────────────────
    def _select_output_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Select Output Folder", self._output_dir
        )
        if not path:
            return
        self._output_dir = path
        self._save_persisted_paths()
        self._output_field.setText(path)
        self._output_field.setToolTip(path)
        self.log_message.emit("INFO", f"Output folder set to: {path}")

    def _select_ezd(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select EZCAD File", "", "EZCAD Files (*.ezd);;All Files (*)"
        )
        if not path:
            return
        self._ezd_file = path
        self._ezd_field.setText(path)
        self._ezd_field.setToolTip(path)
        self.log_message.emit("OK", f"EZCAD file selected: {os.path.basename(path)}")

    # ── ChipNo window ─────────────────────────────────────────────────────
    def _chipno_summary(self) -> str:
        if self._chipno_length <= 0:
            return "Full chip number sent to laser"
        end = self._chipno_start + self._chipno_length - 1
        return f"Laser gets digits {self._chipno_start}-{end} ({self._chipno_length} chars)"

    def _set_chipno_window(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("ChipNo Digits Sent to Laser")
        lay = QVBoxLayout(dlg)
        info = QLabel(
            "Choose which part of the chip number the laser marks.\n\n"
            "Start is the first digit to send, counting from 1.\n"
            "Length is how many digits from there - 0 sends the whole number.\n\n"
            "Example: start 10, length 10 sends digits 10 to 19."
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        form = QFormLayout()
        start_spin = QSpinBox()
        start_spin.setRange(1, 64)
        start_spin.setValue(max(1, self._chipno_start))
        form.addRow("Start digit (1-based):", start_spin)
        len_spin = QSpinBox()
        len_spin.setRange(0, 64)
        len_spin.setValue(max(0, self._chipno_length))
        len_spin.setSpecialValueText("0 - send all")
        form.addRow("Length (digits):", len_spin)
        lay.addLayout(form)
        preview = QLabel()
        preview.setWordWrap(True)
        lay.addWidget(preview)

        def update_preview() -> None:
            sample = "1234567890ABCDEF1234567890"
            start, length = start_spin.value(), len_spin.value()
            window = sample if length <= 0 else sample[start - 1:start - 1 + length]
            preview.setText(f"Example  {sample}  ->  laser gets:  {window}")

        start_spin.valueChanged.connect(update_preview)
        len_spin.valueChanged.connect(update_preview)
        update_preview()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._chipno_start = start_spin.value()
        self._chipno_length = len_spin.value()
        self._chipno_field.setText(self._chipno_summary())
        self.log_message.emit("INFO", f"ChipNo window set: {self._chipno_summary()}")

    # ── Manual card selection ─────────────────────────────────────────────
    def _parse_manual_selection(self, text: str) -> list[int]:
        """Parse "3,4,5" into sorted unique 1-based line numbers."""
        if not text.strip():
            return []
        lines: list[int] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                raise ValueError("empty entry in list")
            try:
                number = int(part)
            except ValueError:
                raise ValueError(f"'{part}' is not a card number") from None
            if number < 1:
                raise ValueError(f"card number must be >= 1 (got {number})")
            if number not in lines:
                lines.append(number)
        return sorted(lines)

    def _feeder_pattern_text(self, limit: int = 12) -> str:
        serials = self.manual_selection
        if not serials:
            return "no rows selected"
        parts = [
            f"card #{number} -> row {serial}"
            for number, serial in enumerate(serials[:limit], start=1)
        ]
        if len(serials) > limit:
            parts.append(f"... (+{len(serials) - limit} more)")
        return ", ".join(parts)

    def _sync_manual_ui(self) -> None:
        serials = self.manual_selection
        self._manual_field.setText(
            ",".join(str(n) for n in serials) or "–"
        )
        self._manual_count_lbl.setText(f"{len(serials)} card(s)")

    def _on_manual_toggled(self, checked: bool) -> None:
        question = (
            "Enable manual card selection?\n\n"
            "The feeder must present the selected rows in file order. "
            "Card #1 maps to the first selected row, card #2 to the second, "
            "and so on, and the job card total becomes the selected count."
            if checked
            else "Disable manual card selection?\n\n"
            "The run will go back to the normal data-file order."
        )
        reply = QMessageBox.question(
            self,
            "Manual Card Selection",
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            self._manual_toggle.blockSignals(True)
            self._manual_toggle.setChecked(not checked)
            self._manual_toggle.blockSignals(False)
            return
        self._manual_active = checked
        self._refresh_active_total(emit=True)
        self._emit_manual_numbers()
        self._start_line_field.setText(self._start_line_text(self._last_completed))
        if checked:
            self.log_message.emit(
                "INFO",
                f"Manual card selection ON — feeder pattern: "
                f"{self._feeder_pattern_text()} ({len(self.manual_selection)} card(s)).",
            )
        else:
            self.log_message.emit(
                "INFO",
                f"Manual card selection OFF — full data file order "
                f"({self.data_row_count()} card(s)).",
            )

    def _emit_manual_numbers(self) -> None:
        """Tell LIVE OUTPUT the selected row serials, only while manual
        selection is ON (an inactive selection must not change the # column)."""
        self.manual_selection_changed.emit(
            self.manual_selection if self._manual_active else []
        )

    def _open_manual_selection_dialog(self) -> None:
        if not self._data_lines:
            QMessageBox.warning(
                self, "Manual Selection", "Load a data file first to select rows."
            )
            return
        data_lines = self._data_lines[self._header_rows :]
        if not data_lines:
            QMessageBox.warning(
                self, "Manual Selection", "The loaded data file has no card rows to select."
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Select Rows")
        dlg.resize(760, 460)
        lay = QVBoxLayout(dlg)
        lay.addWidget(
            QLabel("Tick the cards to run, in feeder/file order (S.No = data row):")
        )

        fmt_cols: list[str] = []
        if self._format_path:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
                if fmt_lines:
                    fmt_cols = _split_row(fmt_lines[0])
            except OSError:
                pass
        if not fmt_cols and data_lines:
            fmt_cols = [f"Col {i + 1}" for i in range(len(_split_row(data_lines[0])))]

        headers = ["Select", "S.No"] + fmt_cols
        table = QTableWidget(len(data_lines), len(headers))
        set_class(table, "DataTable")
        table.setHorizontalHeaderLabels(headers)
        for index, line in enumerate(data_lines):
            ordinal = index + 1
            serial = self._serial_for_ordinal(ordinal) or ordinal
            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk_item.setCheckState(
                Qt.CheckState.Checked
                if ordinal in self._manual_selection
                else Qt.CheckState.Unchecked
            )
            chk_item.setData(Qt.ItemDataRole.UserRole, ordinal)
            table.setItem(index, 0, chk_item)
            serial_item = QTableWidgetItem(str(serial))
            serial_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(index, 1, serial_item)
            for c, val in enumerate(_split_row(line)[: len(fmt_cols)]):
                table.setItem(index, c + 2, QTableWidgetItem(val))
        lay.addWidget(table)

        range_row = QHBoxLayout()
        range_row.addWidget(QLabel("Start:"))
        start_spin = QSpinBox()
        start_spin.setRange(1, max(1, table.rowCount()))
        start_spin.setValue(1)
        range_row.addWidget(start_spin)

        range_row.addWidget(QLabel("End:"))
        end_spin = QSpinBox()
        end_spin.setRange(1, max(1, table.rowCount()))
        end_spin.setValue(max(1, table.rowCount()))
        range_row.addWidget(end_spin)

        manual_sel_btn = QPushButton("Manual Select")
        def _select_range() -> None:
            s = min(start_spin.value(), end_spin.value())
            e = max(start_spin.value(), end_spin.value())
            for r in range(table.rowCount()):
                row_num = r + 1
                table.item(r, 0).setCheckState(
                    Qt.CheckState.Checked if s <= row_num <= e else Qt.CheckState.Unchecked
                )
        manual_sel_btn.clicked.connect(_select_range)
        range_row.addWidget(manual_sel_btn)
        range_row.addStretch(1)
        lay.addLayout(range_row)

        btn_row = QHBoxLayout()
        sel_all_btn = QPushButton("Select All")
        sel_all_btn.clicked.connect(
            lambda: [table.item(r, 0).setCheckState(Qt.CheckState.Checked) for r in range(table.rowCount())]
        )
        btn_row.addWidget(sel_all_btn)

        unsel_all_btn = QPushButton("UnSelect All")
        unsel_all_btn.clicked.connect(
            lambda: [table.item(r, 0).setCheckState(Qt.CheckState.Unchecked) for r in range(table.rowCount())]
        )
        btn_row.addWidget(unsel_all_btn)
        btn_row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        btn_row.addWidget(buttons)
        lay.addLayout(btn_row)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        selected = sorted(
            table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            for r in range(table.rowCount())
            if table.item(r, 0).checkState() == Qt.CheckState.Checked
        )
        self._manual_selection = selected
        self._sync_manual_ui()
        self._refresh_active_total(emit=True)
        self._emit_manual_numbers()
        self._start_line_field.setText(self._start_line_text(self._last_completed))
        self.log_message.emit(
            "INFO",
            f"Manual card selection: {len(selected)} card(s) selected — "
            f"feeder pattern: {self._feeder_pattern_text()}.",
        )

    def _preview_manual_selection(self) -> None:
        if not self._manual_selection:
            QMessageBox.information(
                self, "Manual Selection", "No cards selected yet. Use SELECT ROWS first."
            )
            return
        self._emit_manual_numbers()
        data_lines = self._data_lines[self._header_rows :]
        rows: list[list[str]] = []
        for ordinal in self._manual_selection:
            if 1 <= ordinal <= len(data_lines):
                serial = self._serial_for_ordinal(ordinal) or ordinal
                rows.append(
                    [str(serial)] + _split_row(data_lines[ordinal - 1])
                )
        columns: list[str] = []
        if self._format_path:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
                if fmt_lines:
                    columns = _split_row(fmt_lines[0])
            except OSError:
                pass
        if not columns and rows:
            columns = [f"Col {i + 1}" for i in range(max(0, len(rows[0]) - 1))]
        self._show_table_preview(
            "Manual Selection Preview", ["S.No"] + columns, rows
        )

    # ── Last card completed ───────────────────────────────────────────────
    def _start_line_text(self, line: int) -> str:
        if line <= 0:
            return "Last card: 0  (feeder starts from card #1)"
        total = self.active_card_count()
        if total > 0 and line >= total:
            return f"Last card completed: #{line}  (all {total} cards done)"
        return f"Last card completed: #{line}  (feeder starts from #{line + 1})"

    def set_last_completed(self, line: int, good: bool | None = None) -> None:
        """Update the last processed card number (run progress / manual set).

        The number is shown regardless of whether that card was good or
        bad — LAST CARD COMPLETED contains only the last processed card
        number.  The optional *good* argument is accepted for signal
        compatibility and ignored.
        """
        self._last_completed = max(0, int(line))
        self._start_line_field.setText(
            f"Last card completed: #{self._last_completed}"
        )
        self.log_message.emit(
            "INFO",
            f"Last card processed: #{self._last_completed}",
        )

    def _set_start_line(self) -> None:
        total = self.active_card_count()
        if total <= 0:
            QMessageBox.warning(
                self, "No Job File", "Load a job file first to choose a start card."
            )
            return
        value, ok = QInputDialog.getInt(
            self,
            "Set Last Card Completed",
            f"Enter the last processed card number (good or bad).\n\n"
            f"  0 = No card done yet - feeder will start from card #1\n"
            f"  N = Card #N was last processed - feeder will start from card #(N+1)\n\n"
            f"Job file has {total} cards.  Range: 1 - {total}.",
            min(max(1, self._last_completed), total),
            1,
            total,
            1,
        )
        if not ok:
            return
        next_card = 1 if value == 0 else value + 1
        confirm = QMessageBox.question(
            self,
            "Confirm Start Position",
            f"Set last completed card to #{value}?\n\n"
            f"Feeder numbering will start from card #{next_card}.\n\n"
            "This position is forced: it overrides what the output files "
            "say and is kept until you change it or load another job.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.set_last_completed(value)
        self.last_card_set_manually.emit(value)
        self.log_message.emit(
            "INFO",
            f"Last card completed set to #{value} (manual) - "
            f"feeder will start from card #{next_card}.",
        )

    # ── Previews ──────────────────────────────────────────────────────────
    def _preview_format(self) -> None:
        if not self._format_path:
            return
        try:
            lines = [l for l in _read_lines(self._format_path) if l.strip()]
        except OSError as exc:
            QMessageBox.warning(self, "Preview Error", f"Cannot preview file:\n{exc}")
            return
        columns = _split_row(lines[0]) if lines else []
        self._show_table_preview(
            f"Format Preview - {os.path.basename(self._format_path)}", columns, []
        )

    def _preview_rerun(self) -> None:
        if not self._rerun_path or not os.path.isfile(self._rerun_path):
            return
        try:
            lines = [l for l in _read_lines(self._rerun_path) if l.strip()]
        except OSError as exc:
            QMessageBox.warning(self, "Rejection File Preview", f"Cannot read file:\n{exc}")
            return
        parsed = [_split_row(line) for line in lines[1:]]
        row_labels = [r[0] if r else "" for r in parsed]
        rows = [r[1:] for r in parsed]
        columns = _split_row(lines[0])[1:] if lines else []
        if not columns:
            width = max((len(r) for r in rows), default=1)
            columns = [f"Col {i + 1}" for i in range(width)]
        self._show_table_preview(
            f"Rejection File — {os.path.basename(self._rerun_path)} ({len(rows)} row(s))",
            columns,
            rows,
            row_labels=row_labels,
        )

    def _preview_data(self) -> None:
        if not self._data_path:
            return
        rows = [_split_row(line) for line in self._data_lines]
        columns: list[str] = []
        if self._format_path:
            try:
                fmt_lines = [l for l in _read_lines(self._format_path) if l.strip()]
                if fmt_lines:
                    columns = _split_row(fmt_lines[0])
            except OSError:
                pass
        if not columns:
            columns = rows[0] if rows else []
        self._show_table_preview(
            f"Job Preview - {os.path.basename(self._data_path)}",
            columns,
            rows,
        )

    def _preview_script(self) -> None:
        if not self._apdu_path:
            return
        try:
            with open(self._apdu_path, encoding="utf-8-sig", errors="replace") as handle:
                content = handle.read()
        except OSError as exc:
            QMessageBox.warning(self, "Preview Error", f"Cannot preview file:\n{exc}")
            return
        self._show_text_preview(
            f"APDU Script Preview - {os.path.basename(self._apdu_path)}", content
        )

    def _show_text_preview(self, title: str, content: str) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(640, 420)
        lay = QVBoxLayout(dlg)
        text = QTextEdit()
        text.setReadOnly(True)
        set_class(text, "DeviceInput")
        text.setPlainText(content)
        lay.addWidget(text)
        bottom = QHBoxLayout()
        total_lbl = QLabel(f"Total Rows: {len(content.splitlines())}")
        total_lbl.setStyleSheet("color: #d92d20; font-size: 12px; font-weight: bold;")
        bottom.addWidget(total_lbl)
        bottom.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)
        dlg.exec()

    def _show_table_preview(
        self,
        title: str,
        columns: list[str],
        rows: list[list[str]],
        *,
        row_labels: list[str] | None = None,
    ) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(720, 420)
        lay = QVBoxLayout(dlg)
        table = QTableWidget(len(rows), max(1, len(columns)))
        set_class(table, "DataTable")
        table.setHorizontalHeaderLabels(columns or ["(empty)"])
        if row_labels is not None:
            table.setVerticalHeaderLabels(row_labels)
        for r, row in enumerate(rows):
            for c, value in enumerate(row[: table.columnCount()]):
                table.setItem(r, c, QTableWidgetItem(value))
        lay.addWidget(table)
        bottom = QHBoxLayout()
        total_lbl = QLabel(f"Total Rows: {len(rows)}")
        total_lbl.setStyleSheet("color: #d92d20; font-size: 12px; font-weight: bold;")
        bottom.addWidget(total_lbl)
        bottom.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)
        dlg.exec()
