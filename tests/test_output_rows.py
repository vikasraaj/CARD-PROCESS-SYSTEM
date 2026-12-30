import unittest

from qt_support import app

from app.live_output import ROW_FINISHED, ROW_PROCESSING, ROW_REJECTED
from app.theme import PALETTE
from app.ui.logs_page import LogsPage


class OutputRowTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.page = LogsPage()

    def _backgrounds(self, row: int) -> set[str]:
        return {
            self.page._data_table.item(row, c).background().color().name().lower()
            for c in range(self.page._data_table.columnCount())
        }

    def test_row_starts_blue_then_turns_green_or_red(self) -> None:
        self.page.add_output_row(1, "C1", "", status=ROW_PROCESSING)
        self.assertEqual(self.page.output_row_status(1), ROW_PROCESSING)
        self.assertEqual(
            self._backgrounds(0), {PALETTE["row_processing"].lower()}
        )

        self.assertTrue(
            self.page.update_output_row(
                1, chip_no="CHIP1", status=ROW_FINISHED
            )
        )
        self.assertEqual(self.page.output_row_status(1), ROW_FINISHED)
        self.assertEqual(self._backgrounds(0), {PALETTE["row_finished"].lower()})
        self.assertEqual(self.page.output_rows[0][3], "CHIP1")

        self.assertTrue(self.page.set_output_row_status(1, ROW_REJECTED))
        self.assertEqual(self.page.output_row_status(1), ROW_REJECTED)
        self.assertEqual(self._backgrounds(0), {PALETTE["row_rejected"].lower()})

    def test_drop_rows_after_clears_status_lookup(self) -> None:
        self.page.add_output_row(1, "C1", "K1", status=ROW_FINISHED)
        self.page.add_output_row(2, "C2", "K2", status=ROW_PROCESSING)
        self.page.drop_output_rows_after(1)
        self.assertTrue(self.page.has_output_row(1))
        self.assertFalse(self.page.has_output_row(2))
        self.assertIsNone(self.page.output_row_status(2))
        self.assertEqual(self.page.output_row_status(1), ROW_FINISHED)

    def test_hash_column_is_table_position_without_manual_selection(self) -> None:
        self.page.add_output_row(1, "A", "1")
        self.page.add_output_row(2, "B", "2")
        self.assertEqual([r[0] for r in self.page.output_rows], ["1", "2"])

    def test_manual_selection_maps_card_to_its_selected_row(self) -> None:
        self.page.set_manual_row_numbers([5, 9, 12])
        self.page.add_output_row(2, "B", "2")
        self.assertEqual(self.page.output_rows[0][0], "9")

    def test_card_skipped_by_selection_does_not_shift_numbers(self) -> None:
        self.page.set_manual_row_numbers([5, 9, 12])
        self.page.add_output_row(3, "C", "3")
        self.assertEqual(self.page.output_rows[0][0], "12")

    def test_drop_rows_after_manual_reset(self) -> None:
        for n in range(1, 6):
            self.page.add_output_row(n, f"C{n}", f"K{n}")
        self.page.drop_output_rows_after(2)
        self.assertEqual([r[1] for r in self.page.output_rows], ["1", "2"])


if __name__ == "__main__":
    unittest.main()
