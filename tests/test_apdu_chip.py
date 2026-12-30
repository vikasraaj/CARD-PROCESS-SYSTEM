import unittest

from app.apdu import APDUManager, APDUScript, ScriptStep, decode_chip_no
from app.apdu import APDUScriptRunner


class FakeConnection:
    """Answers each transmitted APDU from a fixed table: apdu hex -> reply."""

    def __init__(self, replies: dict[str, tuple[list[int], int, int]]) -> None:
        self._replies = replies
        self.sent: list[str] = []

    def transmit(self, apdu):
        key = APDUManager.to_hex(apdu).replace(" ", "")
        self.sent.append(key)
        return self._replies.get(key, ([], 0x6A, 0x82))


def _script(*steps: ScriptStep) -> APDUScript:
    return APDUScript(list(steps))


def _q(hex_text: str) -> ScriptStep:
    apdu = APDUManager.from_hex(hex_text)
    return ScriptStep(type="Q", label=f"Q {APDUManager.to_hex(apdu)}", apdu=apdu)


def _cmd(hex_text: str, kind: str = "CMD") -> ScriptStep:
    apdu = APDUManager.from_hex(hex_text)
    return ScriptStep(type=kind, label=f"{kind} {APDUManager.to_hex(apdu)}", apdu=apdu)


def _ascii(text: str) -> list[int]:
    return list(text.encode("ascii"))


class DecodeChipNoTests(unittest.TestCase):
    def test_ascii_with_padding_is_text(self) -> None:
        self.assertEqual(decode_chip_no(_ascii("N10050041R") + [0, 0]), "4E313030353030343152")

    def test_ff_padding_is_removed(self) -> None:
        self.assertEqual(decode_chip_no(_ascii("ABC") + [0xFF]), "414243")

    def test_non_printable_bytes_are_dropped_and_text_kept(self) -> None:
        self.assertEqual(decode_chip_no([0x4E, 0x31, 0x00, 0xFF, 0x41]), "4E3100FF41")

    def test_binary_only_gives_empty_text(self) -> None:
        self.assertEqual(decode_chip_no([0x04, 0xA1, 0x00]), "04A1")

    def test_empty_response(self) -> None:
        self.assertEqual(decode_chip_no([]), "")


class RunForChipTests(unittest.TestCase):
    def test_success_returns_chip_from_first_query(self) -> None:
        conn = FakeConnection({
            "00A40400": ([], 0x90, 0x00),
            "00CA024600": (_ascii("N10050041R"), 0x90, 0x00),
        })
        script = _script(_cmd("00A40400", "CMD"), _q("00CA024600"))

        outcome = APDUScriptRunner().run_for_chip(conn, script)

        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.chip_no, "4E313030353030343152")

    def test_failed_step_stops_run_and_fails(self) -> None:
        conn = FakeConnection({
            "00A40400": ([], 0x6A, 0x82),
            "00CA024600": (_ascii("N1"), 0x90, 0x00),
        })
        # The first command is a CMD step (not RST), so its failure is fatal.
        script = _script(_cmd("00A40400"), _q("00CA024600"))

        outcome = APDUScriptRunner().run_for_chip(conn, script)

        self.assertFalse(outcome.ok)
        self.assertNotIn("00CA024600", conn.sent)

    def test_reset_failure_is_tolerated(self) -> None:
        conn = FakeConnection({
            "00CA024600": (_ascii("N1"), 0x90, 0x00),
        })
        script = _script(_cmd("00E000000C", "RST"), _q("00CA024600"))

        outcome = APDUScriptRunner().run_for_chip(conn, script)

        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.chip_no, "4E31")

    def test_query_failure_fails_even_without_chip(self) -> None:
        conn = FakeConnection({})
        script = _script(_q("00CA024600"))

        outcome = APDUScriptRunner().run_for_chip(conn, script)

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.chip_no, "")

    def test_script_without_query_passes_with_empty_chip(self) -> None:
        conn = FakeConnection({"00A40400": ([], 0x90, 0x00)})
        script = _script(_cmd("00A40400"))

        outcome = APDUScriptRunner().run_for_chip(conn, script)

        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.chip_no, "")


if __name__ == "__main__":
    unittest.main()
