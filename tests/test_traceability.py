import unittest

from qt_support import app  # noqa: F401  (creates the QApplication)

from PyQt6.QtCore import QObject, pyqtSignal

from app.plc_trace import STATION_STEP_MM, CardTraceability
from app.state import AppState


class FakePlc(QObject):
    status_changed = pyqtSignal(str, str, str)

    def __init__(self) -> None:
        super().__init__()
        self.status = "disconnected"  # keeps the trace's own poll idle


class TraceabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.trace = CardTraceability(FakePlc(), AppState())
        self.trace._timer.stop()
        self.failures: list[str] = []
        self.trace.failed.connect(self.failures.append)

    def tearDown(self) -> None:
        self.trace.stop()

    def _poll(self, position: float, double_good: bool) -> None:
        self.trace._on_poll_done((position, double_good))

    def test_good_card_at_double_card_gets_number_and_shifts(self) -> None:
        self._poll(0.0, False)  # baseline
        self._poll(0.0, True)  # card #1 injected at station 2
        self.assertEqual(self.trace.card_number_at(2), 1)
        self._poll(STATION_STEP_MM, False)  # one belt step
        self.assertEqual(self.trace.card_number_at(3), 1)
        self.assertIsNone(self.trace.card_number_at(2))

    def test_reset_tracking_clears_results_of_previous_sequence(self) -> None:
        self.trace.record_result("atr", 5, False)
        self.assertIsNotNone(self.trace.result_for("atr", 5))
        self.trace.reset_tracking(1)
        self.assertIsNone(self.trace.result_for("atr", 5))

    def test_huge_position_jump_does_not_drop_cards(self) -> None:
        self._poll(0.0, False)
        self._poll(0.0, True)  # card #1 at station 2
        self._poll(STATION_STEP_MM * 500, False)  # counter reset / bad read
        self.assertEqual(self.trace.card_number_at(2), 1)
        self.assertEqual(len(self.failures), 1)
        self.assertIn("jumped", self.failures[0])

    def test_multi_step_move_is_applied_in_full(self) -> None:
        self._poll(0.0, False)
        self._poll(0.0, True)
        self._poll(STATION_STEP_MM * 3, False)
        self.assertEqual(self.trace.card_number_at(5), 1)


if __name__ == "__main__":
    unittest.main()
