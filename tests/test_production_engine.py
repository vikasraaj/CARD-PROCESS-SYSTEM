import threading
import time
import unittest

from qt_support import app

from PyQt6.QtCore import QObject, pyqtSignal

from app.apdu import APDUScript, ScriptOutcome, ScriptStep
from app.production import ProductionEngine
from app.state import (
    MACHINE_IDLE,
    MACHINE_PAUSED,
    MACHINE_READY,
    MACHINE_RUNNING,
    AppState,
)


class FakePlc(QObject):
    status_changed = pyqtSignal(str, str, str)

    def __init__(self) -> None:
        super().__init__()
        self.status = "connected"
        self.writes: list[tuple[str, bool]] = []

    def write_device(self, device, on):
        self.writes.append((device, on))

    def read_bits(self, device, count):
        return [False] * count


class FakeContact:
    def __init__(self, ok: bool = True, chip: str = "N10050041R", delay: float = 0.0):
        self.ok = ok
        self.chip = chip
        self.delay = delay
        self.calls = 0
        self._lock = threading.Lock()

    def run_script(self, script):
        with self._lock:
            self.calls += 1
        time.sleep(self.delay)
        return ScriptOutcome(ok=self.ok, chip_no=self.chip if self.ok else "", error="" if self.ok else "failed")

    def get_atr(self):
        return "3B"


class FakeNfc:
    def inventory(self, timeout=None):
        return None


class FakeLaser:
    def __init__(self, result=(True, "sent to laser")):
        self.result = result
        self.sent: list[str] = []

    def send(self, text):
        self.sent.append(text)
        return self.result


class FakeTrace:
    """Card number per station, plus the result store the engine consults."""

    def __init__(self, card: int | None):
        self.card = card
        self.results: dict[tuple[str, int], bool] = {}

    def card_number_at(self, position):
        return self.card

    def result_for(self, device, card_number):
        return self.results.get((device, card_number))

    def record_result(self, device, card_number, good):
        self.results[(device, card_number)] = good

    def clear_processed(self, *args):
        pass


class FakeJob:
    def __init__(self, script=None, pnumbers=None):
        self._script = script
        self._pnumbers = pnumbers or {}

    @property
    def apdu_script(self):
        return self._script

    def pnumber_for(self, card_number):
        return self._pnumbers.get(card_number, "")


def _script() -> APDUScript:
    return APDUScript([ScriptStep(type="Q", label="Q 00CA024600", apdu=[0, 0xCA, 2, 0x46, 0])])


def _ready(atr=False, nfc=False, laser=False, trigger=False) -> list[bool]:
    return [atr, nfc, laser, trigger]


class EngineTestCase(unittest.TestCase):
    def make(self, mode, job, contact=None, laser=None, card=1, trace=None):
        state = AppState()
        state.set_mode(mode)
        plc = FakePlc()
        trace = trace or FakeTrace(card)
        engine = ProductionEngine(
            plc, contact or FakeContact(), FakeNfc(), laser or FakeLaser(),
            state, trace, job,
        )
        engine._timer.stop()
        traced: list = []
        engine.card_traced.connect(lambda d, n, g, c: traced.append((d, n, g, c)))
        engine.failed.connect(lambda m: traced.append(("FAIL", m)))
        self.state, self.plc, self.trace, self.engine = state, plc, trace, engine
        return engine, plc, traced

    def wait_until(self, predicate, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            app().processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False


class AtrTests(EngineTestCase):
    def test_script_pass_records_chip_and_good_bit(self) -> None:
        contact = FakeContact()
        engine, plc, traced = self.make("CONTACT MODE ONLY", FakeJob(_script()), contact=contact, card=7)
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.assertIn(("atr", 7, True, "N10050041R"), traced)
        self.assertIn(("R1507", True), plc.writes)

    def test_script_fail_sets_bad_only(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY", FakeJob(_script()), contact=FakeContact(ok=False), card=3
        )
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.assertIn(("atr", 3, False, ""), traced)
        self.assertIn(("R1508", True), plc.writes)
        self.assertNotIn(("R1507", True), plc.writes)

    def test_rising_edge_only(self) -> None:
        contact = FakeContact()
        engine, _plc, _traced = self.make("CONTACT MODE ONLY", FakeJob(_script()), contact=contact)
        engine._on_poll_done(_ready(atr=True))
        self.wait_until(lambda: contact.calls == 1)
        engine._on_poll_done(_ready(atr=True))
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(contact.calls, 1)


class PauseResumeTests(EngineTestCase):
    def test_pause_then_resume_with_ready_still_on_does_not_rerun_laser(self) -> None:
        laser = FakeLaser()
        engine, _plc, traced = self.make(
            "LASER MODE ONLY", FakeJob(pnumbers={1: "P1001"}), laser=laser, card=1
        )
        self.state.set_machine_state(MACHINE_RUNNING)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        self.state.set_machine_state(MACHINE_PAUSED)
        self.state.set_machine_state(MACHINE_RUNNING)
        # Ready/trigger are still ON for the card that already was marked.
        engine._on_poll_done(_ready(laser=True, trigger=True))
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(laser.sent, ["P1001"])

    def test_new_run_from_idle_or_ready_clears_edge_memory(self) -> None:
        contact = FakeContact()
        engine, _plc, _traced = self.make("CONTACT MODE ONLY", FakeJob(_script()), contact=contact, card=1)
        engine._on_poll_done(_ready(atr=True))
        self.wait_until(lambda: contact.calls == 1)
        self.state.set_machine_state(MACHINE_IDLE)
        self.state.set_machine_state(MACHINE_READY)
        self.trace.results.clear()
        self.state.set_machine_state(MACHINE_RUNNING)
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: contact.calls == 2))


class DuplicateGuardTests(EngineTestCase):
    def test_second_edge_while_cycle_in_flight_does_not_run_again(self) -> None:
        contact = FakeContact(delay=0.3)
        engine, _plc, _traced = self.make("CONTACT MODE ONLY", FakeJob(_script()), contact=contact, card=4)
        engine._on_poll_done(_ready(atr=True))
        engine._on_poll_done(_ready(atr=False))
        engine._on_poll_done(_ready(atr=True))
        self.wait_until(lambda: contact.calls >= 1 and not engine._in_flight, timeout=5)
        self.assertEqual(contact.calls, 1)

    def test_card_with_existing_result_is_not_run_again(self) -> None:
        laser = FakeLaser()
        trace = FakeTrace(9)
        trace.results[("laser", 9)] = True
        engine, _plc, _traced = self.make(
            "LASER MODE ONLY", FakeJob(pnumbers={9: "P9"}), laser=laser, trace=trace
        )
        engine._on_poll_done(_ready(laser=True, trigger=True))
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(laser.sent, [])


class LaserTests(EngineTestCase):
    def test_sends_pnumber_and_reports_good(self) -> None:
        laser = FakeLaser()
        engine, plc, traced = self.make("LASER MODE ONLY", FakeJob(pnumbers={1: "P1001"}), laser=laser)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        self.assertEqual(laser.sent, ["P1001"])
        self.assertIn(("laser", 1, True, ""), traced)

    def test_trigger_required(self) -> None:
        laser = FakeLaser()
        engine, _plc, _traced = self.make("LASER MODE ONLY", FakeJob(pnumbers={1: "P"}), laser=laser)
        engine._on_poll_done(_ready(laser=True, trigger=False))
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(laser.sent, [])

    def test_refused_send_is_bad(self) -> None:
        laser = FakeLaser(result=(False, "laser is not connected"))
        engine, plc, traced = self.make("LASER MODE ONLY", FakeJob(pnumbers={2: "P2"}), laser=laser, card=2)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        self.assertIn(("laser", 2, False, ""), traced)
        self.assertIn(("R1512", True), plc.writes)

    def test_missing_pnumber_is_bad_and_not_sent(self) -> None:
        laser = FakeLaser()
        engine, _plc, traced = self.make("LASER MODE ONLY", FakeJob(pnumbers={}), laser=laser, card=9)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        self.assertEqual(laser.sent, [])
        self.assertIn(("laser", 9, False, ""), traced)

    def test_ignored_in_contact_only_mode(self) -> None:
        laser = FakeLaser()
        engine, _plc, _traced = self.make("CONTACT MODE ONLY", FakeJob(pnumbers={1: "P"}), laser=laser)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(laser.sent, [])


if __name__ == "__main__":
    unittest.main()
