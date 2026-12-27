"""PLC device-ready bits (R1500-R1503) — defined now, for future use.

These bits are provided by the PLC to say a device is ready
(ATR READY, ATS READ, LASER READY, LASER TRIGGER READY).  They are
intentionally **not polled, logged or shown anywhere yet**: this module
only records their names and addresses so future work can use them
without re-deriving the map.  Import ``READY_BITS`` when that feature
is built; nothing in the running application reads these devices today.
"""

from __future__ import annotations

#: Ready bit names in PLC order, with their bit devices (one bank R1500+).
READY_BITS: tuple[tuple[str, str], ...] = (
    ("ATR READY", "R1500"),
    ("ATS READ", "R1501"),
    ("LASER READY", "R1502"),
    ("LASER TRIGGER READY", "R1503"),
)

#: First ready device and how many consecutive ready bits there are.
READY_BASE_DEVICE = READY_BITS[0][1]
READY_COUNT = len(READY_BITS)
