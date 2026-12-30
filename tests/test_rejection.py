import os
import tempfile
import unittest
from unittest import mock

from qt_support import app

from app.rejection import (
    build_rejection_lines,
    compute_rejected_cards,
    strip_serial_column,
)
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
    def test_serial_column_then_header_then_rows_in_serial_order(self) -> None:
        lines = build_rejection_lines({3: "P3, C3", 1: "P1, C1"}, "PNUMBER, CARDNO")
        self.assertEqual(
            lines,
            ["SERIAL_NO,PNUMBER,CARDNO", "1,P1,C1", "3,P3,C3"],
        )

    def test_headerless_file_keeps_serial_metadata_line(self) -> None:
        lines = build_rejection_lines({7: "P7;C7"})
        self.assertEqual(lines, ["SERIAL_NO", "7,P7,C7"])

    def test_no_rows_no_header(self) -> None:
        self.assertEqual(build_rejection_lines({}, "PNUMBER, CARDNO"), [])


class StripSerialTests(unittest.TestCase):
    def test_strips_serial_column_and_returns_original_serials(self) -> None:
        lines, serials = strip_serial_column(
            ["SERIAL_NO,PNUMBER,CARDNO", "2,P2,C2", "5,P5,C5"]
        )
        self.assertEqual(lines, ["PNUMBER,CARDNO", "P2,C2", "P5,C5"])
        self.assertEqual(serials, [2, 5])

    def test_strips_header_only_serial_metadata(self) -> None:
        lines, serials = strip_serial_column(["SERIAL_NO", "2,P2,C2"])
        self.assertEqual(lines, ["P2,C2"])
        self.assertEqual(serials, [2])

    def test_plain_data_file_is_unchanged(self) -> None:
        original = ["PNUMBER,CARDNO", "P1,C1"]
        lines, serials = strip_serial_column(original)
        self.assertEqual(lines, original)
        self.assertIsNone(serials)

    def test_invalid_serial_is_reported(self) -> None:
        with self.assertRaises(ValueError):
            strip_serial_column(["SERIAL_NO", "x,P1,C1"])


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

    def test_serial_for_normal_file_is_data_row_number(self) -> None:
        self.assertEqual(self.page.serial_for(1), 1)
        self.assertEqual(self.page.serial_for(3), 3)
        self.assertIsNone(self.page.serial_for(4))

    def test_manual_selection_maps_card_number_to_selected_row_and_serial(self) -> None:
        self.page._manual_selection = [3, 1]
        self.page._manual_active = True
        totals: list[int] = []
        self.page.card_total_changed.connect(totals.append)
        self.page._sync_manual_ui()
        self.page._refresh_active_total(emit=True)

        self.assertEqual(self.page.manual_selection, [3, 1])
        self.assertEqual(self.page.pnumber_for(1), "P3")
        self.assertEqual(self.page.pnumber_for(2), "P1")
        self.assertEqual(self.page.card_no_for(2), "C1")
        self.assertEqual(self.page.serial_for(1), 3)
        self.assertEqual(self.page.serial_for(2), 1)
        self.assertIsNone(self.page.serial_for(3))
        self.assertEqual(self.page.total_cards, 2)
        self.assertTrue(self.page.is_last_card(2))
        self.assertFalse(self.page.is_last_card(1))
        self.assertEqual(totals, [2])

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
        self.assertEqual(self.page.serial_for(1), 1)
        self.assertEqual(self.page.serial_for(2), 2)
        self.assertEqual(self.page.rerun_file, rej)

        self.page._rerun_chk.setChecked(False)
        self.assertEqual(self.page.data_file, "job.txt")
        self.assertEqual(self.page.data_row_count(), 3)
        self.assertEqual(self.page.serial_for(1), 1)
        self.assertEqual(self.page.rerun_file, "")

    def test_rejection_file_serial_column_is_stripped_and_original_serials_kept(self) -> None:
        rej = self._write("SERIAL_NO,PNUMBER,CARDNO\n2,P2,C2\n5,P5,C5\n")
        with mock.patch.object(
            controls_module.QFileDialog, "getOpenFileName", return_value=(rej, "")
        ):
            self.page._rerun_chk.setChecked(True)
            self.page._load_rejection_file()
        self.assertEqual(self.page.data_row_count(), 2)
        self.assertEqual(self.page.pnumber_for(1), "P2")
        self.assertEqual(self.page.card_no_for(1), "C2")
        self.assertEqual(self.page.serial_for(1), 2)
        self.assertEqual(self.page.serial_for(2), 5)
        self.assertEqual(self.page.data_row_line(2), "P5,C5")

        # Selecting row 2 of the rejection file maps card #1 to original row 5.
        self.page._manual_selection = [2]
        self.page._manual_active = True
        self.assertEqual(self.page.pnumber_for(1), "P5")
        self.assertEqual(self.page.serial_for(1), 5)
        self.assertEqual(self.page.active_card_count(), 1)

        self.page._rerun_chk.setChecked(False)
        self.assertEqual(self.page.data_file, "job.txt")
        self.assertEqual(self.page.serial_for(2), 2)
        self.assertEqual(self.page.pnumber_for(2), "P2")

    def test_headerless_serial_rejection_file_loads_as_data_rows(self) -> None:
        rej = self._write("SERIAL_NO\n4,P4,C4\n9,P9,C9\n")
        with mock.patch.object(
            controls_module.QFileDialog, "getOpenFileName", return_value=(rej, "")
        ):
            self.page._rerun_chk.setChecked(True)
            self.page._load_rejection_file()
        self.assertEqual(self.page.data_row_count(), 2)
        self.assertEqual(self.page.data_header_line(), "")
        self.assertEqual(self.page.pnumber_for(1), "P4")
        self.assertEqual(self.page.serial_for(2), 9)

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
        lines = ["SERIAL_NO,PNUMBER,CARDNO", "2,P2,C2", "5,P5,C5"]
        self.page.set_rejection_lines_getter(lambda: lines)
        target = os.path.join(self.tmp, "job_reject.in")
        with mock.patch.object(
            LogsPage.__module__ and __import__("app.ui.logs_page", fromlist=["QFileDialog"]).QFileDialog,
            "getSaveFileName",
            return_value=(target, ""),
        ):
            self.page._save_reject()
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(
                fh.read(), "SERIAL_NO,PNUMBER,CARDNO\n2,P2,C2\n5,P5,C5\n"
            )

    def test_save_reject_with_none_tells_operator_and_writes_nothing(self) -> None:
        self.page.set_rejection_lines_getter(lambda: [])
        with mock.patch("app.ui.logs_page.QMessageBox.information") as info:
            self.page._save_reject()
        info.assert_called_once()
        self.assertEqual(os.listdir(self.tmp), [])


if __name__ == "__main__":
    unittest.main()
