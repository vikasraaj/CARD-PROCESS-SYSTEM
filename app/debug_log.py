"""Structured main debug log helpers and software-state snapshot formatting.

Keeps formatting, category inference, filtering and state-snapshot assembly
pure and UI-independent so ``LogPanel`` only renders entries and unit tests
can verify every rule directly.

Operator-facing rule: never include raw PLC register/bit addresses here.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

LEVELS: tuple[str, ...] = ("STATE", "INFO", "OK", "WARN", "ERROR")

CATEGORIES: tuple[str, ...] = (
    "SYSTEM",
    "STATE",
    "MODE",
    "DEVICE",
    "PLC",
    "JOB",
    "BELT",
    "PROD",
    "TEST",
    "UI",
    "AUTH",
    "FILES",
)


@dataclass(frozen=True)
class LogEntry:
    """One structured line in the main software debug log."""

    timestamp: str
    level: str
    category: str
    message: str

    def format_line(self) -> str:
        return f"[{self.timestamp}] {self.level:<5} [{self.category:<6}] {self.message}"


def now_timestamp() -> str:
    """Current wall-clock time as ``HH:MM:SS.mmm`` for ordering fast events."""
    now = datetime.datetime.now()
    return f"{now:%H:%M:%S}.{now.microsecond // 1000:03d}"


def normalize_level(level: str) -> str:
    upper = (level or "INFO").strip().upper()
    return upper if upper in LEVELS else "INFO"


def infer_category(message: str, explicit: str | None = None) -> str:
    """Return an explicit category or infer a readable tag from *message*."""
    if explicit:
        tag = explicit.strip().upper()
        return tag[:6]
    text = (message or "").strip()
    upper = text.upper()

    if any(
        upper.startswith(prefix)
        for prefix in (
            "PLC CONTROLLER:",
            "LASER CONTROLLER:",
            "NFC READER:",
            "CONTACT READER:",
        )
    ):
        if " -> " in text and any(
            k in upper for k in ("INVENTORY", "GET ATR", "READER INFO", "BEEP", "READ", "SEND ")
        ):
            return "TEST"
        return "DEVICE"
    if upper.startswith("DEVICE STATE:"):
        return "DEVICE"
    if upper.startswith(("MACHINE STATE", "STATE SNAPSHOT")):
        return "STATE"
    if "WORKING MODE" in upper:
        return "MODE"
    if any(
        k in upper
        for k in (
            "TESTING STARTED",
            "TESTING STOPPED",
            "LASER PRINT TEST",
            "OPENED IN EZCAD",
            "FAILED TO OPEN EZCAD",
            "EZCAD",
            "SELECT AT LEAST ONE MODULE",
            "BEEP TEST",
        )
    ):
        return "TEST"
    if any(
        k in upper
        for k in (
            "FORMAT FILE",
            "DATA FILE",
            "REJECTION FILE",
            "RE-RUN",
            "APDU SCRIPT",
            "MANUAL CARD SELECTION",
            "MANUAL SELECTION",
            "CHIPNO",
            "LASER COLUMN",
            "OUTPUT FOLDER",
        )
    ):
        return "JOB"
    if any(
        k in upper
        for k in (
            "SAVED ",
            "AUTO-SAVED",
            "SAVE ALL",
            "CLEARED PRODUCTION",
        )
    ):
        return "FILES"
    if any(
        k in upper
        for k in (
            "BELT ",
            "DOUBLE CARD",
            "OUTFEEDER",
            "CARD NUMBERING",
            "STATION ",
        )
    ):
        return "BELT"
    if upper.startswith("PRODUCTION") or "CYCLE " in upper:
        return "PROD"
    if any(
        k in upper
        for k in (
            "INITIALIZE",
            "START ",
            "PAUSE",
            "FINAL ",
            "RESET ",
            "EMPTY ",
            "PLC ",
            "WAIT TIME",
            "COLOR SENSE",
            "FLIPPER",
            "MANUAL CONTROL",
        )
    ):
        return "PLC"
    if any(k in upper for k in ("ADMIN", "DEVELOPER", "LOGIN", "LOGOUT", "PASSWORD")):
        return "AUTH"
    if upper.startswith(("SWITCHED TAB", "VIEW ->")):
        return "UI"
    return "SYSTEM"


def make_entry(
    level: str,
    message: str,
    category: str | None = None,
    timestamp: str | None = None,
) -> LogEntry:
    norm_level = normalize_level(level)
    tag = infer_category(message, category)
    ts = timestamp or now_timestamp()
    clean_msg = " ".join((message or "").splitlines()).strip()
    return LogEntry(timestamp=ts, level=norm_level, category=tag, message=clean_msg)


_DEVICE_DETAIL_LABEL = {
    "atr": "CHIP",
    "nfc": "UID",
    "laser": "PNUMBER",
}


def format_production_line(
    device: str, card_number: int, good: bool, detail: str = ""
) -> str:
    """Concise production-log line for one card processed by *device*.

    Production logs keep only what operators need: card number, the chip /
    UID / PNUMBER value when available, and the GOOD/BAD outcome.
    """
    status = "GOOD" if good else "BAD"
    key = (device or "").strip().lower()
    label = _DEVICE_DETAIL_LABEL.get(key)
    detail = (detail or "").strip()
    if good and detail and label:
        return f"Card #{int(card_number)} · {label} {detail} -> {status}"
    return f"Card #{int(card_number)} -> {status}"


def matches_filter(
    entry: LogEntry,
    *,
    level_filter: str = "ALL",
    category_filter: str = "ALL",
    search: str = "",
) -> bool:
    """True when *entry* passes the active View dialog filters."""
    lvl = (level_filter or "ALL").strip().upper()
    if lvl and lvl != "ALL" and entry.level != lvl:
        return False
    cat = (category_filter or "ALL").strip().upper()
    if cat and cat != "ALL" and entry.category != cat:
        return False
    needle = (search or "").strip().lower()
    if needle:
        haystack = f"{entry.timestamp} {entry.level} {entry.category} {entry.message}".lower()
        if needle not in haystack:
            return False
    return True


def format_state_snapshot(
    *,
    machine_state: str,
    mode: str,
    active_devices: tuple[str, ...],
    initialized: bool,
    initializing: bool,
    plc_running: bool,
    paused: bool,
    speed_cph: int,
    device_statuses: dict[str, str],
    job_name: str,
    job_total: int,
    output_done: int,
    rejected_count: int,
    last_completed: int,
    belt_stations: str,
    active_alarms: int,
) -> str:
    """Assemble a concise, human-readable one-line snapshot of software state."""
    active_txt = "+".join(d.upper() for d in active_devices) if active_devices else "NONE"
    plc_flags = (
        f"init={'YES' if initialized else ('BUSY' if initializing else 'NO')}, "
        f"run={'ON' if plc_running else 'OFF'}, "
        f"pause={'ON' if paused else 'OFF'}"
    )
    devs = ", ".join(f"{name}={state}" for name, state in device_statuses.items())
    job_txt = (
        f"{job_name} (output {output_done}/{job_total}, rejected {rejected_count}, "
        f"last=#{last_completed})"
        if job_name
        else f"no data file (last=#{last_completed})"
    )
    return (
        f"State={machine_state} | Mode={mode} [{active_txt}] | "
        f"PLC({plc_flags}) | Speed={speed_cph} cph | "
        f"Belt=[{belt_stations}] | Job={job_txt} | "
        f"Alarms={active_alarms} | Devices({devs})"
    )
