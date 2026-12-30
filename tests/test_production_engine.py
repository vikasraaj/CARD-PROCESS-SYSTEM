import threading
import time
import unittest
from unittest import mock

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

    def read_device(self, device):
        return 0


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


class FakeTrace(QObject):
    """Card number per station, plus the result store the engine consults."""

    belt_stepped = pyqtSignal(int, str)

    def __init__(self, card: int | None):
        super().__init__()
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
        # Keep existing tests fast; wait-time delay tests override this.
        engine._wait_time_ms = lambda _device: 0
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


class ResultBitLatchTests(EngineTestCase):
    def test_good_result_bit_pulses_on_then_off(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY", FakeJob(_script()), contact=FakeContact(), card=7
        )
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1507"],
            [("R1507", True), ("R1507", False)],
        )

    def test_bad_result_bit_stays_on_and_plc_owns_clear(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY",
            FakeJob(_script()),
            contact=FakeContact(ok=False),
            card=3,
        )
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        # No timed pulse-off: the BAD bit remains ON while the card dwells.
        time.sleep(0.2)
        self.assertIn(("R1508", True), plc.writes)
        self.assertNotIn(("R1508", False), plc.writes)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

        # CPS never writes BAD OFF: the PLC clears the bit itself.
        self.trace.belt_stepped.emit(1, "st04=#3")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

    def test_laser_bad_latches_in_laser_mode(self) -> None:
        engine, plc, traced = self.make(
            "LASER MODE ONLY", FakeJob(pnumbers={}), card=9
        )
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        time.sleep(0.15)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1512"], [("R1512", True)]
        )
        self.trace.belt_stepped.emit(1, "st08=#9")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1512"], [("R1512", True)]
        )

    def test_nfc_bad_latches_in_nfc_mode(self) -> None:
        with mock.patch("app.production.NFC_SCAN_TIMEOUT_S", 0.02):
            engine, plc, traced = self.make(
                "NFC MODE ONLY", FakeJob(), card=4
            )
            engine._on_poll_done(_ready(nfc=True))
            self.assertTrue(
                self.wait_until(lambda: any(t[0] == "nfc" for t in traced))
            )
        time.sleep(0.15)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1510"], [("R1510", True)]
        )
        self.trace.belt_stepped.emit(1, "st07=#4")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1510"], [("R1510", True)]
        )

    def test_bad_result_bit_turns_on_when_wait_time_ends(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY",
            FakeJob(_script()),
            contact=FakeContact(ok=False),
            card=3,
        )
        engine._wait_time_ms = lambda _device: 150
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        # The BAD result is on the belt immediately, but the PLC bit waits
        # for the configured device wait time measured from the ready edge.
        self.assertNotIn(("R1508", True), plc.writes)
        self.assertTrue(
            self.wait_until(
                lambda: ("R1508", True) in plc.writes, timeout=2.0
            )
        )
        self.assertNotIn(("R1508", False), plc.writes)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )
        self.trace.belt_stepped.emit(1, "st04=#3")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

    def test_bad_result_bit_turns_on_immediately_if_wait_already_ended(self) -> None:
        contact = FakeContact(ok=False, delay=0.15)
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY", FakeJob(_script()), contact=contact, card=3
        )
        engine._wait_time_ms = lambda _device: 20
        engine._on_poll_done(_ready(atr=True))
        # While the device cycle is still running, the BAD bit is not ON yet.
        time.sleep(0.06)
        self.assertNotIn(("R1508", True), plc.writes)
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.assertTrue(
            self.wait_until(lambda: ("R1508", True) in plc.writes, timeout=1.0)
        )
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

    def test_laser_bad_waits_for_wait_time_end(self) -> None:
        engine, plc, traced = self.make(
            "LASER MODE ONLY", FakeJob(pnumbers={}), card=9
        )
        engine._wait_time_ms = lambda _device: 120
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "laser" for t in traced)))
        self.assertNotIn(("R1512", True), plc.writes)
        self.assertTrue(
            self.wait_until(lambda: ("R1512", True) in plc.writes, timeout=1.0)
        )
        self.trace.belt_stepped.emit(1, "st08=#9")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1512"], [("R1512", True)]
        )

    def test_nfc_bad_waits_for_wait_time_end(self) -> None:
        with mock.patch("app.production.NFC_SCAN_TIMEOUT_S", 0.02):
            engine, plc, traced = self.make(
                "NFC MODE ONLY", FakeJob(), card=4
            )
            engine._wait_time_ms = lambda _device: 150
            engine._on_poll_done(_ready(nfc=True))
            self.assertTrue(
                self.wait_until(lambda: any(t[0] == "nfc" for t in traced))
            )
            self.assertNotIn(("R1510", True), plc.writes)
            self.assertTrue(
                self.wait_until(
                    lambda: ("R1510", True) in plc.writes, timeout=1.0
                )
            )
        self.trace.belt_stepped.emit(1, "st07=#4")
        time.sleep(0.1)
        app().processEvents()
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1510"], [("R1510", True)]
        )

    def test_belt_move_before_wait_end_does_not_cancel_pending_bad(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY",
            FakeJob(_script()),
            contact=FakeContact(ok=False),
            card=3,
        )
        engine._wait_time_ms = lambda _device: 120
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.trace.belt_stepped.emit(1, "st04=#3")
        self.assertTrue(
            self.wait_until(
                lambda: ("R1508", True) in plc.writes, timeout=1.0
            )
        )
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

    def test_contact_laser_mode_both_bad_bits_wait_for_wait_time_end(self) -> None:
        laser = FakeLaser(result=(False, "laser rejected"))
        engine, plc, traced = self.make(
            "CONTACT + LASER MODE",
            FakeJob(_script(), pnumbers={1: "P1"}),
            contact=FakeContact(ok=False),
            laser=laser,
            card=1,
        )
        # Generous wait time: ATR deadline is measured from the ATR ready
        # edge, so 120 ms expired before the laser cycle even traced.
        engine._wait_time_ms = lambda _device: 1500
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(
            self.wait_until(lambda: any(t[0] == "atr" for t in traced))
        )
        self.assertNotIn(("R1508", True), plc.writes)
        engine._on_poll_done(_ready(laser=True, trigger=True))
        self.assertTrue(
            self.wait_until(lambda: any(t[0] == "laser" for t in traced))
        )
        self.assertNotIn(("R1508", True), plc.writes)
        self.assertNotIn(("R1512", True), plc.writes)
        self.assertTrue(
            self.wait_until(
                lambda: ("R1508", True) in plc.writes
                and ("R1512", True) in plc.writes,
                timeout=5.0,
            )
        )
        self.trace.belt_stepped.emit(1, "st04=#1")
        time.sleep(0.1)
        app().processEvents()
        self.assertNotIn(("R1508", False), plc.writes)
        self.assertNotIn(("R1512", False), plc.writes)

    def test_pending_bad_cancelled_on_idle_reset(self) -> None:
        engine, plc, traced = self.make(
            "CONTACT MODE ONLY",
            FakeJob(_script()),
            contact=FakeContact(ok=False),
            card=3,
        )
        engine._wait_time_ms = lambda _device: 120
        self.state.set_machine_state(MACHINE_RUNNING)
        engine._on_poll_done(_ready(atr=True))
        self.assertTrue(self.wait_until(lambda: any(t[0] == "atr" for t in traced)))
        self.state.set_machine_state(MACHINE_IDLE)
        time.sleep(0.2)
        app().processEvents()
        self.assertNotIn(("R1508", True), plc.writes)

    def test_wait_time_read_clamps_and_falls_back(self) -> None:
        engine, plc, _traced = self.make(
            "CONTACT MODE ONLY", FakeJob(_script()), card=1
        )
        del engine._wait_time_ms  # use the real PLC register reader
        plc.read_device = lambda _device: 1000
        self.assertEqual(engine._wait_time_ms("atr"), 3001)
        plc.read_device = lambda _device: 12000
        self.assertEqual(engine._wait_time_ms("atr"), 10000)
        plc.read_device = lambda _device: 4500
        self.assertEqual(engine._wait_time_ms("nfc"), 4500)

        def failing(_device):
            raise RuntimeError("read failed")

        plc.read_device = failing
        self.assertEqual(engine._wait_time_ms("laser"), 5000)

    def test_wait_time_reads_each_device_register(self) -> None:
        from app.plc_transport import WAIT_DEVICE

        engine, plc, _traced = self.make(
            "CONTACT + LASER MODE", FakeJob(_script()), card=1
        )
        del engine._wait_time_ms
        seen: list[str] = []
        values = {"atr": 3100, "nfc": 3200, "laser": 3300}

        def read(device):
            seen.append(device)
            for name, address in WAIT_DEVICE.items():
                if address == device:
                    return values[name]
            return 0

        plc.read_device = read
        self.assertEqual(engine._wait_time_ms("atr"), 3100)
        self.assertEqual(engine._wait_time_ms("nfc"), 3200)
        self.assertEqual(engine._wait_time_ms("laser"), 3300)
        self.assertEqual(seen, [WAIT_DEVICE["atr"], WAIT_DEVICE["nfc"], WAIT_DEVICE["laser"]])

    def test_bad_bits_stay_on_across_belt_move_and_are_never_written_off(self) -> None:
        engine, plc, _traced = self.make(
            "CONTACT + LASER MODE", FakeJob(_script()), card=1
        )
        engine._set_result("laser", None, False)
        engine._set_result("atr", None, False)
        self.assertIn(("R1512", True), plc.writes)
        self.assertIn(("R1508", True), plc.writes)
        self.trace.belt_stepped.emit(1, "st04=#1")
        time.sleep(0.1)
        app().processEvents()
        self.assertNotIn(("R1512", False), plc.writes)
        self.assertNotIn(("R1508", False), plc.writes)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1512"], [("R1512", True)]
        )
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )

    def test_good_result_does_not_write_bad_bit_off(self) -> None:
        engine, plc, _traced = self.make(
            "CONTACT MODE ONLY", FakeJob(_script()), card=1
        )
        engine._set_result("atr", None, False)
        engine._set_result("atr", None, True)
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1508"], [("R1508", True)]
        )
        self.assertEqual(
            [w for w in plc.writes if w[0] == "R1507"],
            [("R1507", True), ("R1507", False)],
        )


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
