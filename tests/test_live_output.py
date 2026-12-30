import unittest

from qt_support import app

from app.live_output import (
    MODE_REQUIRED_DEVICES,
    ROW_FINISHED,
    ROW_PROCESSING,
    ROW_REJECTED,
    output_row_state,
    required_devices,
)
from app.state import MODES
from app.ui.logs_page import LogsPage
from app.ui.main_window import MainWindow


class _FakeState:
    def __init__(self, mode: str) -> None:
        self.mode = mode


class _FakeControls:
    def __init__(self) -> None:
        self.total_cards = 3
        self.manual_active = False

    def card_no_for(self, card_number: int) -> str:
        return f"CARD{card_number}"

    def pnumber_for(self, card_number: int) -> str:
        return f"PN{card_number}"

    def serial_for(self, card_number: int) -> int:
        return card_number

    def data_row_line(self, card_number: int) -> str:
        return f"PN{card_number},CARD{card_number}"

    def data_header_line(self) -> str:
        return "PNUMBER,CARDNO"


class _FakeLogs:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, str]] = []

    def add(self, level: str, message: str, category: str = "SYSTEM") -> None:
        self.entries.append((level, message, category))


class _Harness:
    """Bind MainWindow's LIVE OUTPUT lifecycle methods to lightweight fakes."""

    _rejected_cards = MainWindow._rejected_cards
    _on_card_entered = MainWindow._on_card_entered
    _start_output_row = MainWindow._start_output_row
    _refresh_output_row = MainWindow._refresh_output_row
    _record_output_row = MainWindow._record_output_row
    _record_laser_output_row = MainWindow._record_laser_output_row
    _on_production_card_traced = MainWindow._on_production_card_traced
    _on_card_completed_rejection = MainWindow._on_card_completed_rejection

    def __init__(self, mode: str) -> None:
        self._state = _FakeState(mode)
        self._controls_page = _FakeControls()
        self._logs_page = LogsPage()
        self._logs = _FakeLogs()
        self._output_cards_seen: set[int] = set()
        self._attempted_cards: set[int] = set()
        self._bad_card_reasons: dict[int, str] = {}
        self._row_modes: dict[int, str] = {}
        self._card_results: dict[int, dict[str, bool]] = {}


class LiveOutputStateTests(unittest.TestCase):
    def test_required_devices_for_all_modes(self) -> None:
        self.assertEqual(required_devices("TRANSPORT ONLY MODE"), ())
        self.assertEqual(required_devices("CONTACT MODE ONLY"), ("atr",))
        self.assertEqual(required_devices("NFC MODE ONLY"), ("nfc",))
        self.assertEqual(required_devices("LASER MODE ONLY"), ("laser",))
        self.assertEqual(
            required_devices("CONTACT + LASER MODE"), ("atr", "laser")
        )
        self.assertEqual(required_devices("NFC + LASER MODE"), ("nfc", "laser"))
        for mode in MODES:
            self.assertIn(mode, MODE_REQUIRED_DEVICES)

    def test_every_mode_starts_under_process_blue(self) -> None:
        for mode in MODES:
            self.assertEqual(output_row_state(mode, {}), ROW_PROCESSING)

    def test_single_device_modes_finish_green_or_red(self) -> None:
        for mode, device in (
            ("CONTACT MODE ONLY", "atr"),
            ("NFC MODE ONLY", "nfc"),
            ("LASER MODE ONLY", "laser"),
        ):
            self.assertEqual(
                output_row_state(mode, {device: True}), ROW_FINISHED
            )
            self.assertEqual(
                output_row_state(mode, {device: False}), ROW_REJECTED
            )

    def test_combined_modes_stay_blue_until_all_devices_finish(self) -> None:
        for mode, first in (
            ("CONTACT + LASER MODE", "atr"),
            ("NFC + LASER MODE", "nfc"),
        ):
            self.assertEqual(
                output_row_state(mode, {first: True}), ROW_PROCESSING
            )
            self.assertEqual(
                output_row_state(mode, {first: True, "laser": True}),
                ROW_FINISHED,
            )
            # Any BAD device rejects the row immediately.
            self.assertEqual(
                output_row_state(mode, {first: False, "laser": True}),
                ROW_REJECTED,
            )
            self.assertEqual(
                output_row_state(mode, {first: True, "laser": False}),
                ROW_REJECTED,
            )

    def test_rejected_flag_wins_and_exit_finishes_non_rejected_row(self) -> None:
        self.assertEqual(
            output_row_state(
                "CONTACT MODE ONLY", {"atr": True}, rejected=True
            ),
            ROW_REJECTED,
        )
        self.assertEqual(
            output_row_state("TRANSPORT ONLY MODE", {}, exited=True),
            ROW_FINISHED,
        )
        self.assertEqual(
            output_row_state(
                "CONTACT + LASER MODE", {"atr": True}, exited=True
            ),
            ROW_FINISHED,
        )


class LiveOutputFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        app()

    def test_contact_good_row_blue_then_green_with_chip(self) -> None:
        h = _Harness("CONTACT MODE ONLY")
        h._on_card_entered(1)
        self.assertEqual(h._logs_page.output_row_status(1), ROW_PROCESSING)
        self.assertEqual(
            h._logs_page.output_rows, [("1", "1", "CARD1", "-")]
        )
        h._on_production_card_traced("atr", 1, True, "CHIP1")
        self.assertEqual(h._logs_page.output_row_status(1), ROW_FINISHED)
        self.assertEqual(
            h._logs_page.output_rows, [("1", "1", "CARD1", "CHIP1")]
        )

    def test_bad_device_turns_row_red_immediately(self) -> None:
        for mode, device in (
            ("CONTACT MODE ONLY", "atr"),
            ("NFC MODE ONLY", "nfc"),
            ("LASER MODE ONLY", "laser"),
        ):
            with self.subTest(mode=mode):
                h = _Harness(mode)
                h._on_card_entered(1)
                self.assertEqual(
                    h._logs_page.output_row_status(1), ROW_PROCESSING
                )
                h._on_production_card_traced(device, 1, False, "")
                self.assertEqual(
                    h._logs_page.output_row_status(1), ROW_REJECTED
                )

    def test_laser_only_row_uses_pnumber_and_cardno(self) -> None:
        h = _Harness("LASER MODE ONLY")
        h._on_card_entered(1)
        self.assertEqual(
            h._logs_page.output_rows, [("1", "1", "PN1", "CARD1")]
        )
        self.assertEqual(h._logs_page.output_row_status(1), ROW_PROCESSING)
        h._on_production_card_traced("laser", 1, True, "")
        self.assertEqual(h._logs_page.output_row_status(1), ROW_FINISHED)

    def test_combined_modes_stay_blue_until_second_device(self) -> None:
        for mode, first, chip in (
            ("CONTACT + LASER MODE", "atr", "CHIP1"),
            ("NFC + LASER MODE", "nfc", "UID1"),
        ):
            with self.subTest(mode=mode):
                h = _Harness(mode)
                h._on_card_entered(1)
                h._on_production_card_traced(first, 1, True, chip)
                self.assertEqual(
                    h._logs_page.output_row_status(1), ROW_PROCESSING
                )
                self.assertEqual(h._logs_page.output_rows[0][3], chip)
                h._on_production_card_traced("laser", 1, True, "")
                self.assertEqual(
                    h._logs_page.output_row_status(1), ROW_FINISHED
                )

                h._on_card_entered(2)
                h._on_production_card_traced(first, 2, True, "TAIL2")
                h._on_production_card_traced("laser", 2, False, "")
                self.assertEqual(
                    h._logs_page.output_row_status(2), ROW_REJECTED
                )

                h._on_card_entered(3)
                h._on_production_card_traced(first, 3, False, "")
                self.assertEqual(
                    h._logs_page.output_row_status(3), ROW_REJECTED
                )
                h._on_production_card_traced("laser", 3, True, "")
                self.assertEqual(
                    h._logs_page.output_row_status(3), ROW_REJECTED
                )

    def test_transport_only_row_turns_green_or_red_at_outfeeder(self) -> None:
        h = _Harness("TRANSPORT ONLY MODE")
        h._on_card_entered(1)
        self.assertEqual(h._logs_page.output_row_status(1), ROW_PROCESSING)
        h._on_card_completed_rejection(1, True)
        self.assertEqual(h._logs_page.output_row_status(1), ROW_FINISHED)

        h._on_card_entered(2)
        self.assertEqual(h._logs_page.output_row_status(2), ROW_PROCESSING)
        h._on_card_completed_rejection(2, False)
        self.assertEqual(h._logs_page.output_row_status(2), ROW_REJECTED)

    def test_unprocessed_card_and_bad_outfeeder_turn_red(self) -> None:
        h = _Harness("CONTACT MODE ONLY")
        h._on_card_entered(1)
        h._on_card_completed_rejection(1, True)
        self.assertEqual(h._logs_page.output_row_status(1), ROW_REJECTED)
        self.assertIn(1, h._rejected_cards())
        self.assertEqual(h._rejected_cards()[1], "NOT PROCESSED")

        h._on_card_entered(2)
        h._on_production_card_traced("atr", 2, True, "CHIP2")
        self.assertEqual(h._logs_page.output_row_status(2), ROW_FINISHED)
        h._on_card_completed_rejection(2, False)
        self.assertEqual(h._logs_page.output_row_status(2), ROW_REJECTED)
        self.assertEqual(h._rejected_cards()[2], "BAD AT OUTFEEDER")

    def test_manual_selection_serial_keeps_row_keyed_by_card_number(self) -> None:
        h = _Harness("CONTACT MODE ONLY")
        h._logs_page.set_manual_row_numbers([5, 9, 12])
        h._on_card_entered(2)
        self.assertEqual(h._logs_page.output_rows[0][0], "9")
        self.assertEqual(h._logs_page.output_row_status(2), ROW_PROCESSING)
        h._on_production_card_traced("atr", 2, True, "CHIP2")
        self.assertEqual(h._logs_page.output_rows[0], ("9", "2", "CARD2", "CHIP2"))
        self.assertEqual(h._logs_page.output_row_status(2), ROW_FINISHED)


if __name__ == "__main__":
    unittest.main()
