"""Tests for structured main debug log and production-only logs."""

import os
import re
import tempfile
import time
import unittest
from unittest import mock

from qt_support import app

from app.debug_log import (
    format_production_line,
    format_state_snapshot,
    infer_category,
    make_entry,
    matches_filter,
    normalize_level,
)
from app.production import ProductionEngine
from app.state import (
    MACHINE_IDLE,
    MACHINE_PAUSED,
    MACHINE_RUNNING,
    AppState,
)
from app.ui.log_panel import LogPanel
from app.ui.logs_page import LogsPage

from test_production_engine import (
    FakeContact,
    FakeJob,
    FakeLaser,
    FakeNfc,
    FakePlc,
    FakeTrace,
    _ready,
    _script,
)

_RAW_PLC_ADDRESS = re.compile(r"\b(?:R\d{3,4}|DM\d+(?:\.\w+)?|LR\d+|B\d{2})\b")
_TIMESTAMP = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3}$")


class DebugLogHelperTests(unittest.TestCase):
    def test_normalize_level_falls_back_to_info(self) -> None:
        self.assertEqual(normalize_level("error"), "ERROR")
        self.assertEqual(normalize_level(" warning "), "INFO")
        self.assertEqual(normalize_level(""), "INFO")

    def test_entry_format_has_millisecond_timestamp_level_and_category(self) -> None:
        entry = make_entry("warn", "Something odd happened")
        self.assertEqual(entry.level, "WARN")
        self.assertRegex(entry.timestamp, _TIMESTAMP)
        self.assertEqual(entry.category, "SYSTEM")
        self.assertEqual(
            entry.format_line(),
            f"[{entry.timestamp}] WARN  [SYSTEM] Something odd happened",
        )

    def test_multiline_message_is_collapsed_to_one_line(self) -> None:
        entry = make_entry("INFO", "line one\nline two\r\nline three")
        self.assertEqual(entry.message, "line one line two line three")

    def test_category_inference_covers_every_area(self) -> None:
        cases = {
            "MODE": "Working mode: CONTACT MODE ONLY -> NFC MODE ONLY · active devices: nfc.",
            "JOB": "Data file loaded: job.in — 10 card(s) total.",
            "BELT": "Card #3 injected at station 02 (DOUBLE CARD).",
            "PROD": "Production result: ATR card #3 -> GOOD.",
            "FILES": "Saved production logs (3 row(s)) -> C:\\out\\logs.txt",
            "PLC": "PLC initialized state: INITIALIZED (YES).",
            "DEVICE": "Device state: PLC CONTROLLER connected -> connected.",
            "AUTH": "Admin login succeeded: Admin mode unlocked.",
            "UI": "Switched tab -> PRODUCTION LOGS.",
            "TEST": "PLC CONTROLLER: READ -> 1 (OK)",
            "SYSTEM": "Application started.",
        }
        for expected, message in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(infer_category(message), expected)

    def test_explicit_category_overrides_inference(self) -> None:
        entry = make_entry("INFO", "anything", "TEST")
        self.assertEqual(entry.category, "TEST")

    def test_matches_filter_checks_level_category_and_search(self) -> None:
        entry = make_entry("ERROR", "Belt dropped card #12", "BELT")
        self.assertTrue(matches_filter(entry))
        self.assertTrue(matches_filter(entry, level_filter="ERROR"))
        self.assertFalse(matches_filter(entry, level_filter="OK"))
        self.assertTrue(matches_filter(entry, category_filter="BELT"))
        self.assertFalse(matches_filter(entry, category_filter="PROD"))
        self.assertTrue(matches_filter(entry, search="#12"))
        self.assertTrue(matches_filter(entry, search="belt"))
        self.assertFalse(matches_filter(entry, search="laser"))

    def test_state_snapshot_contains_all_live_fields(self) -> None:
        text = format_state_snapshot(
            machine_state="RUNNING",
            mode="CONTACT + LASER MODE",
            active_devices=("atr", "laser"),
            initialized=True,
            initializing=False,
            plc_running=True,
            paused=False,
            speed_cph=3600,
            device_statuses={"PLC CONTROLLER": "connected", "NFC READER": "waiting"},
            job_name="job.in",
            job_total=10,
            output_done=4,
            rejected_count=1,
            last_completed=5,
            belt_stations="st04=#5, st08=#4",
            active_alarms=2,
        )
        for fragment in (
            "State=RUNNING",
            "Mode=CONTACT + LASER MODE [ATR+LASER]",
            "init=YES",
            "run=ON",
            "pause=OFF",
            "Speed=3600 cph",
            "Belt=[st04=#5, st08=#4]",
            "job.in (output 4/10, rejected 1, last=#5)",
            "Alarms=2",
            "PLC CONTROLLER=connected",
        ):
            self.assertIn(fragment, text)
        self.assertIsNone(_RAW_PLC_ADDRESS.search(text))

    def test_state_snapshot_without_job_or_devices(self) -> None:
        text = format_state_snapshot(
            machine_state="IDLE",
            mode="TRANSPORT ONLY MODE",
            active_devices=(),
            initialized=False,
            initializing=True,
            plc_running=False,
            paused=False,
            speed_cph=0,
            device_statuses={},
            job_name="",
            job_total=0,
            output_done=0,
            rejected_count=0,
            last_completed=0,
            belt_stations="empty",
            active_alarms=0,
        )
        self.assertIn("Mode=TRANSPORT ONLY MODE [NONE]", text)
        self.assertIn("init=BUSY", text)
        self.assertIn("no data file (last=#0)", text)
        self.assertIn("Devices()", text)

    def test_production_line_format(self) -> None:
        self.assertEqual(
            format_production_line("atr", 7, True, "N10050041R"),
            "Card #7 · CHIP N10050041R -> GOOD",
        )
        self.assertEqual(
            format_production_line("nfc", 3, True, "04A1B2C3"),
            "Card #3 · UID 04A1B2C3 -> GOOD",
        )
        self.assertEqual(
            format_production_line("laser", 2, True, "P1002"),
            "Card #2 · PNUMBER P1002 -> GOOD",
        )
        self.assertEqual(format_production_line("atr", 7, False, "N1"), "Card #7 -> BAD")
        self.assertEqual(format_production_line("laser", 2, True, ""), "Card #2 -> GOOD")


class ProductionDebugEventTests(unittest.TestCase):
    def make(self, mode, job=None, contact=None, laser=None, card=1):
        state = AppState()
        state.set_mode(mode)
        plc = FakePlc()
        trace = FakeTrace(card)
        engine = ProductionEngine(
            plc,
            contact or FakeContact(),
            FakeNfc(),
            laser or FakeLaser(),
            state,
            trace,
            job or FakeJob(_script()),
        )
        engine._timer.stop()
        engine._wait_time_ms = lambda _device: 0
        events: list[tuple[str, str]] = []
        failures: list[str] = []
        engine.debug_event.connect(lambda level, msg: events.append((level, msg)))
        engine.failed.connect(lambda msg: failures.append(msg))
        return engine, state, plc, failures, events

    def wait_until(self, predicate, timeout=5.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            app().processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def assert_no_raw_addresses(self, events) -> None:
        for _level, message in events:
            self.assertIsNone(
                _RAW_PLC_ADDRESS.search(message),
                f"raw PLC address leaked into log: {message}",
            )

    def test_machine_state_transitions_emit_debug_events(self) -> None:
        engine, state, _plc, _fails, events = self.make("CONTACT + LASER MODE")
        state.set_machine_state(MACHINE_RUNNING)
        state.set_machine_state(MACHINE_PAUSED)
        state.set_machine_state(MACHINE_IDLE)
        messages = [msg for _lvl, msg in events]
        self.assertTrue(any("ARMED for RUNNING" in m and "active=atr+laser" in m for m in messages))
        self.assertTrue(any("PAUSED — ready-edge memory" in m for m in messages))
        self.assertTrue(any("reset on IDLE" in m for m in messages))
        self.assert_no_raw_addresses(events)

    def test_paused_to_running_emits_resumed(self) -> None:
        _engine, state, _plc, _fails, events = self.make("CONTACT + LASER MODE")
        state.set_machine_state(MACHINE_RUNNING)
        state.set_machine_state(MACHINE_PAUSED)
        state.set_machine_state(MACHINE_RUNNING)
        self.assertTrue(
            any("RESUMED" in msg and "preserved" in msg for _lvl, msg in events)
        )

    def test_ready_edge_and_cycle_completion_are_logged(self) -> None:
        contact = FakeContact()
        engine, state, _plc, _fails, events = self.make(
            "CONTACT MODE ONLY", job=FakeJob(_script()), contact=contact, card=7
        )
        state.set_machine_state(MACHINE_RUNNING)
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(
            self.wait_until(lambda: any("ATR cycle GOOD" in m for _l, m in events))
        )
        self.assertTrue(
            any("ATR ready -> running APDU script for card #7 at station 04" in m for _l, m in events)
        )
        cycle = [e for e in events if "ATR cycle GOOD" in e[1]][0]
        self.assertEqual(cycle[0], "OK")
        self.assertIn("card #7 at station 04", cycle[1])
        self.assertIn("chip='N10050041R'", cycle[1])
        self.assertIn(" ms", cycle[1])
        self.assert_no_raw_addresses(events)

    def test_duplicate_trigger_is_logged_as_warning(self) -> None:
        contact = FakeContact(delay=0.25)
        engine, _state, _plc, _fails, events = self.make(
            "CONTACT MODE ONLY", job=FakeJob(_script()), contact=contact, card=4
        )
        engine._on_poll_done(_ready(atr=True))
        engine._on_poll_done(_ready(atr=False))
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(
            self.wait_until(lambda: any("Skipped duplicate ATR trigger" in m for _l, m in events))
        )
        dup = [e for e in events if "Skipped duplicate ATR trigger" in e[1]][0]
        self.assertEqual(dup[0], "WARN")
        self.assertIn("card #4", dup[1])
        self.wait_until(lambda: not engine._in_flight, timeout=5)

    def test_poll_failure_is_deduplicated_and_recovery_logged(self) -> None:
        engine, _state, _plc, failures, events = self.make("CONTACT MODE ONLY")
        engine._on_poll_done("connection timeout")
        engine._on_poll_done("connection timeout")
        engine._on_poll_done("connection timeout")
        self.assertEqual(len(failures), 1)
        engine._on_poll_done(_ready())
        self.assertTrue(any("Production poll recovered" in m for _l, m in events))
        engine._on_poll_done("connection timeout")
        self.assertEqual(len(failures), 2)

    def test_plc_disconnect_resets_edge_memory_and_logs(self) -> None:
        engine, _state, _plc, _fails, events = self.make("CONTACT MODE ONLY")
        engine._last_ready["atr"] = True
        engine._on_plc_status("PLC CONTROLLER", "disconnected", "socket closed")
        self.assertFalse(engine._last_ready["atr"])
        self.assertTrue(any("PLC disconnected" in m for _l, m in events))
        self.assert_no_raw_addresses(events)


class LogPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.tmp = tempfile.mkdtemp()
        self._home_patch = mock.patch(
            "app.ui.log_panel.os.path.expanduser", return_value=self.tmp
        )
        self._home_patch.start()
        self.panel = LogPanel()

    def tearDown(self) -> None:
        self._home_patch.stop()

    def test_add_records_structured_entry_and_formats_row(self) -> None:
        self.panel.add("INFO", "Application started.", "SYSTEM")
        entry = self.panel.entries[0]
        self.assertEqual(entry.level, "INFO")
        self.assertEqual(entry.category, "SYSTEM")
        self.assertRegex(entry.timestamp, _TIMESTAMP)
        self.assertEqual(self.panel._list.count(), 1)
        self.assertIn("[SYSTEM] Application started.", self.panel._list.item(0).text())
        self.assertIn("1 entries", self.panel._summary_lbl.text())
        self.assertIn("Application started.", self.panel._latest_lbl.text())

    def test_entries_are_auto_saved_to_daily_file(self) -> None:
        self.panel.add("ERROR", "PLC alarm active", "PLC")
        out_dir = os.path.join(self.tmp, "CardProcessSystem_Output")
        files = os.listdir(out_dir)
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0], r"^autosave_\d{4}-\d{2}-\d{2}\.txt$")
        with open(os.path.join(out_dir, files[0]), encoding="utf-8") as fh:
            content = fh.read()
        self.assertIn("ERROR [PLC", content)
        self.assertIn("PLC alarm active", content)

    def test_entries_are_capped_at_max_rows(self) -> None:
        self.panel.MAX_ROWS = 3
        for i in range(5):
            self.panel.add("INFO", f"message {i}")
        self.assertEqual(len(self.panel.entries), 3)
        self.assertEqual(self.panel._list.count(), 3)
        self.assertTrue(self.panel.entries[-1].message.endswith("message 4"))

    def test_state_snapshot_uses_registered_provider(self) -> None:
        self.panel.set_state_snapshot_provider(lambda: "State=IDLE | Mode=CONTACT MODE ONLY [ATR]")
        self.panel.log_state_snapshot("test")
        entry = self.panel.entries[-1]
        self.assertEqual(entry.level, "STATE")
        self.assertEqual(entry.category, "STATE")
        self.assertEqual(
            entry.message,
            "State snapshot (test): State=IDLE | Mode=CONTACT MODE ONLY [ATR]",
        )

    def test_view_dialog_filters_by_level_category_and_search(self) -> None:
        self.panel.set_state_snapshot_provider(lambda: "State=RUNNING")
        self.panel.add("ERROR", "PLC alarm active", "PLC")
        self.panel.add("OK", "Card #3 finished", "PROD")
        self.panel.add("INFO", "Working mode changed", "MODE")
        self.panel._view_logs()
        try:
            self.assertEqual(self.panel._view_state_lbl.text(), "State=RUNNING")
            self.assertEqual(len(self.panel._filtered_entries()), 3)

            self.panel._view_level_cb.setCurrentText("ERROR")
            self.assertEqual(len(self.panel._filtered_entries()), 1)
            self.assertEqual(self.panel._filtered_entries()[0].category, "PLC")

            self.panel._view_level_cb.setCurrentText("ALL")
            self.panel._view_cat_cb.setCurrentText("PROD")
            self.assertEqual(len(self.panel._filtered_entries()), 1)

            self.panel._view_cat_cb.setCurrentText("ALL")
            self.panel._view_search.setText("mode")
            self.assertEqual(len(self.panel._filtered_entries()), 1)
        finally:
            self.panel._view_dlg.accept()

    def test_clear_removes_entries_and_list(self) -> None:
        self.panel.add("WARN", "one")
        self.panel.add("ERROR", "two")
        self.panel.clear()
        self.assertEqual(self.panel.entries, [])
        self.assertEqual(self.panel._list.count(), 0)
        self.assertEqual(self.panel._summary_lbl.text(), "0 entries")


class LogsPageProductionTests(unittest.TestCase):
    def setUp(self) -> None:
        app()
        self.page = LogsPage()
        self.messages: list[tuple[str, str]] = []
        self.page.log_message.connect(lambda lvl, msg: self.messages.append((lvl, msg)))
        self.tmp = tempfile.mkdtemp()

    def test_device_logs_are_bounded(self) -> None:
        with mock.patch("app.ui.logs_page._MAX_DEVICE_LINES", 3):
            for i in range(5):
                self.page.add_contact_log(f"Card #{i} -> GOOD")
        self.assertEqual(len(self.page._contact_logs), 3)
        self.assertIn("Card #4 -> GOOD", self.page._contact_logs[0])

    def test_save_logs_and_output_emit_main_log_messages(self) -> None:
        self.page.add_output_row(1, "C1", "CHIP1")
        log_target = os.path.join(self.tmp, "job_logs.txt")
        out_target = os.path.join(self.tmp, "job_output.csv")
        with mock.patch(
            "app.ui.logs_page.QFileDialog.getSaveFileName", return_value=(log_target, "")
        ):
            self.page._save_logs()
        with mock.patch(
            "app.ui.logs_page.QFileDialog.getSaveFileName", return_value=(out_target, "")
        ):
            self.page._save_output()
        self.assertTrue(os.path.exists(log_target))
        self.assertTrue(os.path.exists(out_target))
        self.assertTrue(any("Saved production logs (1 row(s))" in m for _l, m in self.messages))
        self.assertTrue(any("Saved live output (1 row(s))" in m for _l, m in self.messages))
        for _lvl, msg in self.messages:
            self.assertIsNone(_RAW_PLC_ADDRESS.search(msg))

    def test_auto_save_all_logs_even_without_dialog(self) -> None:
        self.page.add_output_row(1, "C1", "CHIP1")
        self.page.auto_save_all(self.tmp, "job.in")
        self.assertTrue(any("Auto-saved production files (1 output row(s))" in m for _l, m in self.messages))

    def test_clear_all_clears_device_logs_and_output(self) -> None:
        self.page.add_plc_exchange("RUNNING", "ON")
        self.page.add_contact_log("Card #1 -> GOOD")
        self.page.add_nfc_log("Card #1 -> GOOD")
        self.page.add_laser_transaction("OUT", "Card #1 -> GOOD")
        self.page.add_output_row(1, "C1", "CHIP1")
        self.page.clear_all()
        self.assertEqual(self.page._plc_log.toPlainText(), "")
        self.assertEqual(self.page._contact_logs, [])
        self.assertEqual(self.page._nfc_logs, [])
        self.assertEqual(self.page._laser_logs, [])
        self.assertEqual(self.page.output_rows, [])
        self.assertTrue(any("Cleared production logs and live output." in m for _l, m in self.messages))

    def test_testing_exchanges_no_longer_feed_production_logs(self) -> None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(
            os.path.join(root, "app", "ui", "main_window.py"), encoding="utf-8"
        ) as fh:
            source = fh.read()
        self.assertNotIn("_on_exchange_row", source)
        self.assertNotIn("_testing_page._row", source)
        for line in source.splitlines():
            if any(
                token in line
                for token in (
                    "_logs.add(",
                    "add_plc_exchange(",
                    "add_contact_log(",
                    "add_nfc_log(",
                    "add_laser_transaction(",
                )
            ):
                self.assertIsNone(
                    _RAW_PLC_ADDRESS.search(line),
                    f"raw PLC address in operator log call: {line.strip()}",
                )


if __name__ == "__main__":
    unittest.main()
