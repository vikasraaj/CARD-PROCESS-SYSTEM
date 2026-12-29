"""ISO 7816 APDU helpers, script parsing and script execution.

Ported from the Card Perso System (``core/apdu.py`` and the
``APDUScriptRunner`` in ``core/usb_reader.py``) for the manual ATR test.

Script file format
------------------
Each line:  PREFIX:HEXBYTES

    RST:00E000000C620A82013883023F008A0105
    Q:00CA024600
    P:%6F01,9000

Prefixes:
    RST   warm reset command (its failure is tolerated)
    Q     query / GET DATA
    P     expected answer; "%6F01,9000" names status words accepted as OK
          for the command above it
    CMD   any other APDU command

Blank lines and lines starting with # are ignored.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

# ── Status word table ────────────────────────────────────────────────────────

_SW_TABLE: dict[tuple, str] = {
    (0x90, 0x00): "Success",
    (0x00, 0x00): "No status word — card or reader gave no answer",
    (0x61, None): "More bytes available (use GET RESPONSE)",
    (0x62, None): "Warning — card state not changed",
    (0x63, None): "Authentication failed (wrong key or counter)",
    (0x65, 0x81): "Memory failure — card could not write",
    (0x67, 0x00): "Wrong length (Lc or Le)",
    (0x68, None): "Invalid CLA or INS byte",
    (0x6C, None): "Wrong Le — correct length in SW2",
    (0x69, 0x81): "Command not allowed — wrong file type",
    (0x69, 0x82): "Security conditions not satisfied",
    (0x69, 0x83): "Authentication method blocked",
    (0x69, 0x84): "Data not allowed in this state",
    (0x69, 0x85): "Conditions of use not satisfied",
    (0x69, 0x86): "Command not allowed — no file selected",
    (0x6A, 0x80): "Wrong data in the command",
    (0x6A, 0x81): "Function not supported",
    (0x6A, 0x82): "File or application not found",
    (0x6A, 0x83): "Record not found",
    (0x6A, 0x84): "Not enough memory in the card",
    (0x6A, 0x86): "Incorrect P1/P2 parameters",
    (0x6A, 0x87): "Lc does not match P1/P2",
    (0x6A, 0x88): "Referenced data not found",
    (0x6B, 0x00): "Wrong offset (beyond file end)",
    (0x6D, 0x00): "Instruction (INS) not supported",
    (0x6E, 0x00): "Class (CLA) not supported",
    (0x6F, 0x00): "Unknown error (no precise diagnosis)",
    (0x6F, 0x01): "Unknown error (no precise diagnosis) — command refused",
}

_SW_REASON: dict[tuple, str] = {
    (0x90, 0x00): "The card accepted the command.",
    (0x00, 0x00): (
        "No status word came back. The card may have been removed during the "
        "command, or the reader did not answer."
    ),
    (0x61, None): "The card has more data. It is read with GET RESPONSE.",
    (0x6C, None): "The card wants a different Le. The command is sent again.",
    (0x67, 0x00): "The command length is wrong. Check the Lc and Le bytes.",
    (0x69, 0x82): (
        "The card wants a security step first. Put the SELECT, log-in or key "
        "command before the query in the script."
    ),
    (0x69, 0x83): "The card is blocked after too many wrong keys or PINs.",
    (0x69, 0x85): (
        "The card is not in a state that allows this command. Most cards need "
        "a SELECT of the file, or a log-in step, before GET DATA."
    ),
    (0x6A, 0x81): (
        "The card does not support this function. Check the CLA, INS, P1 and "
        "P2 bytes. The script may match another card type."
    ),
    (0x6A, 0x82): "The card has no such file or application. Send a SELECT first.",
    (0x6A, 0x86): "The P1 or P2 byte is wrong for this card.",
    (0x6A, 0x88): "The card has no data for this tag. Check the P1/P2 bytes.",
    (0x6D, 0x00): "The card does not know this instruction (INS).",
    (0x6E, 0x00): "The card does not know this class (CLA).",
    (0x6F, 0x00): "The card refused the command and gave no reason.",
    (0x6F, 0x01): (
        "The card refused this query command. It may not support this CLA, "
        "INS or P1/P2 combination, or it needs a SELECT or log-in first."
    ),
}


# ══════════════════════════════════════════════════════════════════════════
class APDUManager:
    """Builds, sends and interprets ISO 7816 APDU commands."""

    #: How many automatic follow-up commands (Le correction / GET RESPONSE)
    #: one step may chain before giving up.
    MAX_SW_CHAIN = 4

    # ── Hex helpers ──────────────────────────────────────────────────────
    @staticmethod
    def to_hex(data) -> str:
        return " ".join(f"{b:02X}" for b in data)

    @staticmethod
    def from_hex(hex_str: str) -> list[int]:
        clean = "".join(hex_str.split())
        if len(clean) % 2:
            raise ValueError(f"Odd number of hex digits: {hex_str!r}")
        return [int(clean[i:i + 2], 16) for i in range(0, len(clean), 2)]

    # ── Status word helpers ──────────────────────────────────────────────
    @staticmethod
    def sw_description(sw1: int, sw2: int) -> str:
        desc = _SW_TABLE.get((sw1, sw2)) or _SW_TABLE.get((sw1, None))
        return desc or f"Unknown SW ({sw1:02X} {sw2:02X})"

    @staticmethod
    def is_success(sw1: int, sw2: int) -> bool:
        return sw1 == 0x90 and sw2 == 0x00

    @staticmethod
    def sw_reason(sw1: int, sw2: int) -> str:
        reason = _SW_REASON.get((sw1, sw2)) or _SW_REASON.get((sw1, None))
        if reason:
            return reason
        if not (sw1 or sw2):
            return "No status word came back. Check that the card is seated."
        return f"The card refused the command with SW {sw1:02X} {sw2:02X}."

    # ── Transmit ─────────────────────────────────────────────────────────
    def transmit(self, conn, apdu: list[int], _depth: int = 0) -> tuple[list[int], int, int]:
        """Send one APDU, following SW 6C xx / SW 61 xx automatically.

        Returns (data, sw1, sw2). On a card communication error:
        ([], 0x00, 0x00).
        """
        try:
            data, sw1, sw2 = conn.transmit(apdu)
        except Exception:
            return [], 0x00, 0x00

        if _depth >= self.MAX_SW_CHAIN:
            return data, sw1, sw2

        if sw1 == 0x6C:  # card wants a different Le
            corrected = self._with_le(apdu, sw2)
            return self.transmit(conn, corrected, _depth=_depth + 1)

        if sw1 == 0x61:  # more data available
            get_response = [0x00, 0xC0, 0x00, 0x00, sw2]
            more, next_sw1, next_sw2 = self.transmit(
                conn, get_response, _depth=_depth + 1
            )
            return (data or []) + (more or []), next_sw1, next_sw2

        return data, sw1, sw2

    @staticmethod
    def _with_le(apdu: list[int], le: int) -> list[int]:
        """Return *apdu* with its Le byte set to *le* (0 encodes 256)."""
        body = list(apdu)
        if len(body) == 4:                 # case 1: no Le yet
            body.append(le)
        elif len(body) == 5:               # case 2: Le is the last byte
            body[-1] = le
        elif len(body) == 5 + body[4]:     # case 3: Lc + data, no Le
            body.append(le)
        elif len(body) == 6 + body[4]:     # case 4: Lc + data + Le
            body[-1] = le
        else:
            body.append(le)
        return body


# ══════════════════════════════════════════════════════════════════════════
@dataclass
class ScriptStep:
    type: str                       # RST | Q | P | CMD
    label: str
    apdu: list[int] = field(default_factory=list)
    pattern: str = ""
    expected_sw: list[tuple[int, int]] = field(default_factory=list)


class APDUScript:
    """Parses an APDU script text file into an ordered list of steps."""

    def __init__(self, steps: list[ScriptStep], path: str = "") -> None:
        self.steps = steps
        self.path = path

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @classmethod
    def load(cls, filepath: str) -> "APDUScript":
        """Parse *filepath*. Raises FileNotFoundError / ValueError."""
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"APDU script file not found: {filepath}")

        steps: list[ScriptStep] = []
        # utf-8-sig: a Windows editor may save the script with a BOM.
        with open(filepath, "r", encoding="utf-8-sig") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if ":" not in line:
                    continue

                prefix, _, payload = line.partition(":")
                prefix = prefix.strip().upper()
                payload = payload.strip()

                if prefix == "P":
                    expected = cls._parse_expected_sw(payload)
                    if expected and steps and steps[-1].type != "P":
                        steps[-1].expected_sw = list(
                            dict.fromkeys(steps[-1].expected_sw + expected)
                        )
                        continue
                    steps.append(ScriptStep(
                        type="P",
                        label=f"P (validate: {payload[:30]})",
                        pattern=payload,
                    ))
                    continue

                hex_payload = payload.split("#", 1)[0].strip()
                if not hex_payload:
                    continue
                try:
                    apdu = APDUManager.from_hex(hex_payload)
                except ValueError:
                    continue
                steps.append(ScriptStep(
                    type=prefix,
                    label=f"{prefix} {APDUManager.to_hex(apdu)}",
                    apdu=apdu,
                ))

        if not steps:
            raise ValueError(f"APDU script has no valid commands: {filepath}")
        return cls(steps, path=filepath)

    @staticmethod
    def _parse_expected_sw(payload: str) -> list[tuple[int, int]]:
        """Parse "%6F01" or "%6F01,9000" into tolerated status words."""
        text = (payload or "").strip()
        if not text.startswith("%"):
            return []
        result: list[tuple[int, int]] = []
        for part in text[1:].replace(",", " ").split():
            if len(part) != 4:
                continue
            try:
                result.append((int(part[:2], 16), int(part[2:], 16)))
            except ValueError:
                continue
        return result

    def __len__(self) -> int:
        return len(self.steps)


# ══════════════════════════════════════════════════════════════════════════
@dataclass
class StepResult:
    label: str
    ok: bool
    apdu_hex: str = ""
    response_hex: str = ""
    sw1: int = 0
    sw2: int = 0
    note: str = ""

    @property
    def status_word(self) -> str:
        return f"{self.sw1:02X} {self.sw2:02X}"


def decode_chip_no(data: list[int]) -> str:
    """Turn the data returned by a query into the chip number text.

    Printable ASCII (ignoring 00/FF padding at the end) is returned as text,
    e.g. ``N10050041R``.  Anything else is returned as upper-case hex of the
    full response so no byte is silently dropped.
    """
    if not data:
        return ""
    trimmed = list(data)
    while trimmed and trimmed[-1] in (0x00, 0xFF):
        trimmed.pop()
    if trimmed and all(0x20 <= byte <= 0x7E for byte in trimmed):
        return bytes(trimmed).decode("ascii").strip()
    return "".join(f"{byte:02X}" for byte in data)


@dataclass
class ScriptOutcome:
    """Result of running an APDU script for one card in production."""

    ok: bool
    chip_no: str = ""
    failed_step: str = ""
    error: str = ""


class APDUScriptRunner:
    """Executes a parsed APDUScript against an open card connection."""

    def __init__(self) -> None:
        self._apdu = APDUManager()

    def run_for_chip(self, conn, script: APDUScript) -> ScriptOutcome:
        """Run *script* for production and return the card's chip number.

        The chip number is the response data of the first ``Q`` (GET DATA)
        step that returns data.  The run stops at the first failing step
        (``RST`` failures are tolerated, as in the manual test), so a card
        is never sent further commands after an error.
        """
        chip_no = ""
        for result in self.iter_steps(conn, script):
            if not result.apdu_hex:
                continue  # P validation lines carry no command
            kind = result.label.split(" ", 1)[0]
            if not result.ok:
                if kind == "RST":
                    continue
                return ScriptOutcome(
                    ok=False,
                    chip_no=chip_no,
                    failed_step=result.label,
                    error=result.note or f"SW {result.status_word}",
                )
            if kind == "Q" and not chip_no and result.response_hex:
                chip_no = decode_chip_no(APDUManager.from_hex(result.response_hex))
        return ScriptOutcome(ok=True, chip_no=chip_no)

    def iter_steps(self, conn, script: APDUScript):
        """Yield a StepResult per script step (P steps are validation only)."""
        for step in script.steps:
            if step.type == "P":
                yield StepResult(
                    label=step.label,
                    ok=True,
                    note=f"Validation pattern: {step.pattern}",
                )
                continue

            data, sw1, sw2 = self._apdu.transmit(conn, step.apdu)
            ok = self._apdu.is_success(sw1, sw2)
            if not ok and (sw1, sw2) in step.expected_sw:
                ok = True

            yield StepResult(
                label=step.label,
                ok=ok,
                apdu_hex=APDUManager.to_hex(step.apdu),
                response_hex=APDUManager.to_hex(data) if data else "",
                sw1=sw1,
                sw2=sw2,
                note="" if ok else self._apdu.sw_reason(sw1, sw2),
            )
