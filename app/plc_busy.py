"""PLC busy bits (R1200-R1208) — defined now, silent for future use.

These nine bits report which station is busy.  They are intentionally
**not polled, logged or shown anywhere yet**: this module only records
their names and addresses so future work (e.g. a busy indication on the
PLC CONTROL station strip) can use them without re-deriving the map.
Import ``BUSY_BITS`` when that feature is built; nothing in the running
application reads these devices today.
"""

from __future__ import annotations

#: Busy bit names in PLC order, with their bit devices (one bank R1200+).
BUSY_BITS: tuple[tuple[str, str], ...] = (
    ("FEEDER BUSY", "R1200"),
    ("DOUBLE BUSY", "R1201"),
    ("COLOR BUSY", "R1202"),
    ("ATR BUSY", "R1203"),
    ("FLIP BUSY", "R1204"),
    ("ATS BUSY", "R1205"),
    ("LASER BUSY", "R1206"),
    ("OUTFEEDER BUSY", "R1207"),
    ("CENTERING BUSY", "R1208"),
)

#: First busy device and how many consecutive busy bits there are.
BUSY_BASE_DEVICE = BUSY_BITS[0][1]
BUSY_COUNT = len(BUSY_BITS)
