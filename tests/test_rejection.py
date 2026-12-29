import os
import tempfile
import unittest
from unittest import mock

from qt_support import app

from app.rejection import build_rejection_lines, compute_rejected_cards
from app.ui import controls as controls_module
from app.ui.controls import ControlsPage
from app.ui.logs_page import LogsPage


class ComputeRejectedTests(unittest.TestCase):
    def test_bad_card_is_rejected_even_with_output_row(self) -> None:
        rejected = compute_rejected_cards({2: "ATR BAD"}, {1, 2, 3}, {1, 2, 3})
        self.assertEqual(rejected, {2: "ATR BAD"})

    def test_attempted_without_output_is_not_processed(self) -> None:
        rejected = compute_rejected_cards({}, {1, 2, 3}, {1, 3})
        self.assertEqual(rejected, {2: "NOT PROCESSED"})

    def test_never_attempted_and_good_cards_are_not_rejected(self) -> None:
        rejected = compute_rejected_cards({}, {1}, {1})
        self.assertEqual(rejected, {})

    def test_bad_reason_wins_over_not_processed(self) -> None:
        rejected = compute_rejected_cards({5: "LASER BAD"}, {5}, set())
        self.assertEqual(rejected, {5: "LASER BAD"})


class BuildLinesTests(unittest.TestCase):
    def test_header_then_rows_in_card_order(self) -> None:
        lines = build_rejection_lines({3: "P3, C3", 1: "P1, C1"}, "PNUMBER, CARDNO")
        self.assertEqual(lines, ["PNUMBER, CARDNO", "P1, C1", "P3, C3"])

    def test_no_rows_no_header(self) -> None:
        self.assertEqual(build_rejection_lines({}, "PNUMBER, CARDNO"), [])


class ControlsRejectionTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.page = ControlsPage()
        self.page._data_path = "job.txt"
        self.page._data_lines = ["PNUMBER, CARDNO", "P1, C1", "P2, C2", "P3, C3"]
        self.page._refresh_header_layout()

    def test_data_row_line_and_header(self) -> None:
        self.assertEqual(self.page.data_header_line(), "PNUMBER, CARDNO")
        self.assertEqual(self.page.data_row_line(2), "P2, C2")
        self.assertIsNone(self.page.data_row_line(99))

    def test_headerless_row_line(self) -> None:
        self.page._data_lines = ["P1, C1", "P2, C2"]
        self.page._refresh_header_layout()
        self.assertEqual(self.page.data_header_line(), "")
        self.assertEqual(self.page.data_row_line(1), "P1, C1")

    def _write(self, text: str) -> str:
        fd, path = tempfile.mkstemp(suffix="_reject.in")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_loading_rejection_file_makes_it_the_data_file_and_untick_restores(self) -> None:
        rej = self._write("PNUMBER, CARDNO\nP2, C2\nP3, C3\n")
        with mock.patch.object(
            controls_module.QFileDialog, "getOpenFileName", return_value=(rej, "")
        ):
            self.page._rerun_chk.setChecked(True)
            self.page._load_rejection_file()
        self.assertEqual(self.page.data_row_count(), 2)
        self.assertEqual(self.page.pnumber_for(1), "P2")
        self.assertEqual(self.page.card_no_for(2), "C3")
        self.assertEqual(self.page.rerun_file, rej)

        self.page._rerun_chk.setChecked(False)
        self.assertEqual(self.page.data_file, "job.txt")
        self.assertEqual(self.page.data_row_count(), 3)
        self.assertEqual(self.page.rerun_file, "")

    def test_empty_rejection_file_is_refused(self) -> None:
        rej = self._write("PNUMBER, CARDNO\n")
        with (
            mock.patch.object(
                controls_module.QFileDialog, "getOpenFileName", return_value=(rej, "")
            ),
            mock.patch.object(controls_module.QMessageBox, "warning", return_value=None),
        ):
            self.page._load_rejection_file()
        self.assertEqual(self.page.data_file, "job.txt")
        self.assertEqual(self.page.data_row_count(), 3)


class LogsPageRejectSaveTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.page = LogsPage()
        self.tmp = tempfile.mkdtemp()

    def test_save_reject_writes_runnable_lines(self) -> None:
        lines = ["PNUMBER, CARDNO", "P2, C2", "P5, C5"]
        self.page.set_rejection_lines_getter(lambda: lines)
        target = os.path.join(self.tmp, "job_reject.in")
        with mock.patch.object(
            LogsPage.__module__ and __import__("app.ui.logs_page", fromlist=["QFileDialog"]).QFileDialog,
            "getSaveFileName",
            return_value=(target, ""),
        ):
            self.page._save_reject()
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "PNUMBER, CARDNO\nP2, C2\nP5, C5\n")

    def test_save_reject_with_none_tells_operator_and_writes_nothing(self) -> None:
        self.page.set_rejection_lines_getter(lambda: [])
        with mock.patch("app.ui.logs_page.QMessageBox.information") as info:
            self.page._save_reject()
        info.assert_called_once()
        self.assertEqual(os.listdir(self.tmp), [])


if __name__ == "__main__":
    unittest.main()
