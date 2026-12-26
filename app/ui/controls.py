"""Controls page: format/data files, output folder, laser/chipno settings, and card selection."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..theme import set_class
from .widgets import Card, button


class ControlsPage(QWidget):
    """CONTROLS tab matching the production configuration layout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._format_path = ""
        self._data_path = ""
        self._reject_path = ""
        self._ezd_path = ""
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        scroll.setWidget(container)
        outer.addWidget(scroll)

        root = QVBoxLayout(container)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        panel = Card("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        btn_style = "padding: 6px 12px; color: #000000; border: 1px solid #1d2939; font-weight: bold;"
        ro_style = "background: #f2f4f7; color: #66707a; border: 1px solid #d0d5dd; padding: 6px;"

        # 1. LOAD FORMAT FILE
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        b_fmt = button("📄  LOAD FORMAT FILE", "RefreshButton")
        b_fmt.setFixedWidth(185)
        b_fmt.setStyleSheet(btn_style)
        b_fmt.clicked.connect(self._load_format)
        self._fmt_field = QLineEdit()
        self._fmt_field.setReadOnly(True)
        self._fmt_field.setPlaceholderText("No format loaded (DL_FORMAT.txt)")
        self._fmt_field.setStyleSheet(ro_style)
        b_fmt_prev = button("👁  Preview", "RefreshButton")
        b_fmt_prev.setStyleSheet(btn_style)
        b_fmt_prev.clicked.connect(lambda: self._preview_file("Format File", self._format_path))
        r1.addWidget(b_fmt)
        r1.addWidget(self._fmt_field, stretch=1)
        r1.addWidget(b_fmt_prev)
        layout.addLayout(r1)

        # 2. LOAD DATA FILE
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        b_data = button("📁  LOAD DATA FILE", "RefreshButton")
        b_data.setFixedWidth(185)
        b_data.setStyleSheet(btn_style)
        b_data.clicked.connect(self._load_data)
        self._data_field = QLineEdit()
        self._data_field.setReadOnly(True)
        self._data_field.setPlaceholderText("No file loaded")
        self._data_field.setStyleSheet(ro_style)
        b_data_prev = button("👁  Preview", "RefreshButton")
        b_data_prev.setStyleSheet(btn_style)
        b_data_prev.clicked.connect(lambda: self._preview_file("Data File", self._data_path))
        r2.addWidget(b_data)
        r2.addWidget(self._data_field, stretch=1)
        r2.addWidget(b_data_prev)
        layout.addLayout(r2)

        # 3. RE-RUN REJECTED CARDS
        r3 = QHBoxLayout()
        r3.setSpacing(8)
        self._rerun_chk = QCheckBox("RE-RUN REJECTED CARDS")
        self._rerun_chk.setFixedWidth(185)
        self._reject_field = QLineEdit()
        self._reject_field.setReadOnly(True)
        self._reject_field.setPlaceholderText("Tick to load a rejection file")
        self._reject_field.setStyleSheet(ro_style)
        b_choose = button("📄  Choose", "RefreshButton")
        b_choose.setStyleSheet(btn_style)
        b_choose.clicked.connect(self._choose_reject)
        r3.addWidget(self._rerun_chk)
        r3.addWidget(self._reject_field, stretch=1)
        r3.addWidget(b_choose)
        layout.addLayout(r3)

        # 4. OUTPUT FOLDER
        r4 = QHBoxLayout()
        r4.setSpacing(8)
        b_out = button("💾  OUTPUT FOLDER", "RefreshButton")
        b_out.setFixedWidth(185)
        b_out.setStyleSheet(btn_style)
        b_out.clicked.connect(self._choose_output)
        self._out_field = QLineEdit(os.path.expanduser("~"))
        self._out_field.setReadOnly(True)
        self._out_field.setStyleSheet(ro_style)
        r4.addWidget(b_out)
        r4.addWidget(self._out_field, stretch=1)
        layout.addLayout(r4)

        # 5. LASER COLUMNS
        r5 = QHBoxLayout()
        r5.setSpacing(8)
        b_laser = button("🖨  LASER COLUMNS", "RefreshButton")
        b_laser.setFixedWidth(185)
        b_laser.setStyleSheet(btn_style)
        self._laser_cols_field = QLineEdit("Laser will demand 3 columns per card")
        self._laser_cols_field.setStyleSheet(ro_style)
        r5.addWidget(b_laser)
        r5.addWidget(self._laser_cols_field, stretch=1)
        layout.addLayout(r5)

        # 6. CHIPNO DIGITS
        r6 = QHBoxLayout()
        r6.setSpacing(8)
        b_chip = button("🔢  CHIPNO DIGITS", "RefreshButton")
        b_chip.setFixedWidth(185)
        b_chip.setStyleSheet(btn_style)
        self._chip_field = QLineEdit("Full chip number sent to laser")
        self._chip_field.setStyleSheet(ro_style)
        r6.addWidget(b_chip)
        r6.addWidget(self._chip_field, stretch=1)
        layout.addLayout(r6)

        # 7. EZCAD .ezd file + SELECT EZD + Test data
        r7 = QHBoxLayout()
        r7.setSpacing(8)
        self._ezd_field = QLineEdit()
        self._ezd_field.setReadOnly(True)
        self._ezd_field.setPlaceholderText("Select EZCAD .ezd file (admin)")
        self._ezd_field.setStyleSheet(ro_style)
        b_ezd = button("📁  SELECT EZD", "RefreshButton")
        b_ezd.setStyleSheet(btn_style)
        b_ezd.clicked.connect(self._choose_ezd)
        self._test_data_field = QLineEdit()
        self._test_data_field.setPlaceholderText("Test data (e.g. TEST123)")
        self._test_data_field.setStyleSheet(ro_style)
        r7.addWidget(self._ezd_field, stretch=1)
        r7.addWidget(b_ezd)
        r7.addWidget(self._test_data_field, stretch=1)
        layout.addLayout(r7)

        # 8. MANUAL CARD SELECTION
        r8 = QHBoxLayout()
        r8.setSpacing(8)
        b_manual = button("MANUAL CARD SELECTION", "RefreshButton")
        b_manual.setFixedWidth(185)
        b_manual.setStyleSheet(btn_style)
        b_rows = button("📋  SELECT ROWS", "RefreshButton")
        b_rows.setStyleSheet(btn_style)
        b_sel_prev = button("👁  PREVIEW", "RefreshButton")
        b_sel_prev.setStyleSheet(btn_style)
        self._sel_field = QLineEdit("—")
        self._sel_field.setReadOnly(True)
        self._sel_field.setStyleSheet(ro_style)
        self._cards_count = QLabel("0 card(s)")
        self._cards_count.setStyleSheet("color: #475467; font-size: 12px;")
        r8.addWidget(b_manual)
        r8.addWidget(b_rows)
        r8.addWidget(b_sel_prev)
        r8.addWidget(self._sel_field, stretch=1)
        r8.addWidget(self._cards_count)
        layout.addLayout(r8)

        # 9. LAST CARD COMPLETE
        r9 = QHBoxLayout()
        r9.setSpacing(8)
        b_last = button("LAST CARD COMPLETE", "RefreshButton")
        b_last.setFixedWidth(185)
        b_last.setStyleSheet(btn_style)
        self._last_field = QLineEdit("Last card: 0  (PLC will start from card #1)")
        self._last_field.setReadOnly(True)
        self._last_field.setStyleSheet(ro_style)
        r9.addWidget(b_last)
        r9.addWidget(self._last_field, stretch=1)
        layout.addLayout(r9)

        root.addWidget(panel)
        root.addStretch(1)

    def _load_format(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Format File", "", "Text Files (*.txt);;All Files (*)")
        if path:
            self._format_path = path
            self._fmt_field.setText(path)

    def _load_data(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Data File", "", "All Files (*)")
        if path:
            self._data_path = path
            self._data_field.setText(path)

    def _choose_reject(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Rejection File", "", "All Files (*)")
        if path:
            self._reject_path = path
            self._reject_field.setText(path)

    def _choose_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder", self._out_field.text())
        if folder:
            self._out_field.setText(folder)

    def _choose_ezd(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select EZCAD File", "", "EzCad Files (*.ezd);;All Files (*)")
        if path:
            self._ezd_path = path
            self._ezd_field.setText(path)

    def _preview_file(self, title: str, path: str) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(560, 360)
        v = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        if path and os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                txt.setPlainText(fh.read())
        else:
            txt.setPlainText("No file loaded.")
        v.addWidget(txt)
        dlg.exec()
