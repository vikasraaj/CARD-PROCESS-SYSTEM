import unittest

from qt_support import app

from app.ui.logs_page import LogsPage


class OutputRowTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.page = LogsPage()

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
