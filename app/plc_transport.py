"""Transport mode device activation and wait-time control.

Defines which devices (ATR/contact, NFC, laser) are active in each working
mode, tracks device ready/busy/result bits from the PLC, and manages the
per-device wait time (1 ms unit, max 10 s) stored as 32-bit integers at
DM50.D (ATR), DM52.D (ATS/NFC) and DM54.D (laser timeout).  Each device
wait time must be strictly greater than the NFC bad-result blocking window.

Device activation by mode:

    TRANSPORT ONLY MODE   -> ATR off, NFC off, Laser off
    CONTACT MODE ONLY     -> ATR on,  NFC off, Laser off   (contact reader)
    NFC MODE ONLY         -> ATR off, NFC on,  Laser off
    LASER MODE ONLY       -> ATR off, NFC off, Laser on
    CONTACT + LASER MODE  -> ATR on,  NFC off, Laser on
    NFC + LASER MODE      -> ATR off, NFC on,  Laser on

All devices are independent for starting work but dependent on each other's
busy bit when two devices are active in the same mode
(CONTACT + LASER, NFC + LASER): one must finish its cycle before the other
starts, so the software never has both busy at once.

When the PLC makes a device ready for work it turns on that device's ready
bit; the device then waits for its good or bad result bit within the
configured wait time.
"""

from __future__ import annotations

# ── Mode → device activation ───────────────────────────────────────────────
#: Which devices are active in each working mode.
#: ``atr`` = contact reader (ATR), ``nfc`` = NFC reader, ``laser`` = laser.
MODE_DEVICES: dict[str, dict[str, bool]] = {
    "TRANSPORT ONLY MODE":   {"atr": False, "nfc": False, "laser": False},
    "CONTACT MODE ONLY":     {"atr": True,  "nfc": False, "laser": False},
    "NFC MODE ONLY":         {"atr": False, "nfc": True,  "laser": False},
    "LASER MODE ONLY":       {"atr": False, "nfc": False, "laser": True},
    "CONTACT + LASER MODE":  {"atr": True,  "nfc": False, "laser": True},
    "NFC + LASER MODE":      {"atr": False, "nfc": True,  "laser": True},
}

# ── Device PLC bit addresses ───────────────────────────────────────────────
#: Ready bits — PLC turns ON when the device is made ready for work.
DEVICE_READY: dict[str, str] = {
    "atr":   "R1500",  # ATR READY
    "nfc":   "R1501",  # ATS READ  (NFC ready)
    "laser": "R1502",  # LASER READY
}

#: Busy bits — PLC holds ON while the device is working.
DEVICE_BUSY: dict[str, str] = {
    "atr":   "R1203",  # ATR BUSY
    "nfc":   "R1205",  # ATS BUSY  (NFC busy)
    "laser": "R1206",  # LASER BUSY
}

#: Good result bits — PLC turns ON when the device reports GOOD.
DEVICE_GOOD: dict[str, str] = {
    "atr":   "R1507",  # ATR RESULT GOOD
    "nfc":   "R1509",  # ATS RESULT GOOD (NFC)
    "laser": "R1511",  # LASER RESULT GOOD
}

#: Bad result bits — PLC turns ON when the device reports BAD.
DEVICE_BAD: dict[str, str] = {
    "atr":   "R1508",  # ATR RESULT BAD
    "nfc":   "R1510",  # ATS RESULT BAD (NFC)
    "laser": "R1512",  # LASER RESULT BAD
}

# ── Wait times (1 ms unit, max 10 s = 10000 ms) ────────────────────────────
#: Device → data address for the wait time (.D 32-bit integer; each address
#: occupies two DM words, hence the two-word spacing).
WAIT_DEVICE: dict[str, str] = {
    "atr":   "DM50.D",
    "nfc":   "DM52.D",
    "laser": "DM54.D",
}

#: NFC bad-result blocking window in milliseconds.  The production engine
#: withholds an NFC BAD result bit for this full window, so every device wait
#: time must be strictly greater than it or the PLC would time out first.
NFC_BAD_BLOCKING_MS = 3000

WAIT_MIN_MS = NFC_BAD_BLOCKING_MS + 1
WAIT_MAX_MS = 10000
WAIT_DEFAULT_MS = 5000

#: Empty machine bit — PLC turns ON to eject all remaining cards from belt.
EMPTY_MACHINE_DEVICE = "R415"


def active_devices(mode: str) -> dict[str, bool]:
    """Return ``{device: active}`` for *mode* (all False for unknown mode)."""
    return dict(MODE_DEVICES.get(mode, {"atr": False, "nfc": False, "laser": False}))


def device_names() -> tuple[str, ...]:
    """Device keys in a stable order: atr, nfc, laser."""
    return ("atr", "nfc", "laser")


def active_device_names(mode: str) -> tuple[str, ...]:
    """Return the names of devices active in *mode*, in stable order."""
    devs = active_devices(mode)
    return tuple(name for name in device_names() if devs.get(name, False))


def wait_min_ms() -> int:
    return WAIT_MIN_MS


def wait_max_ms() -> int:
    return WAIT_MAX_MS


def wait_default_ms() -> int:
    return WAIT_DEFAULT_MS
