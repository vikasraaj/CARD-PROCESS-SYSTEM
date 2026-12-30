"""PLC result bits (R1507-R1512).

When CPS completes a station operation it sets the matching result bit on
the PLC (good or bad) for the PLC program to use:

    ATR    GOOD -> R1507    BAD -> R1508
    ATS    GOOD -> R1509    BAD -> R1510
    LASER  GOOD -> R1511    BAD -> R1512

The production engine writes these bits through the ``DEVICE_GOOD`` /
``DEVICE_BAD`` maps in ``app/plc_transport.py``: GOOD bits are pulsed ON for
~100 ms, while BAD bits turn ON at the device wait-time end and stay latched
ON until the belt moves or the PLC clears them itself.
"""

from __future__ import annotations

#: Result bit names in PLC order, with their bit devices (bank R1507+).
RESULT_BITS: tuple[tuple[str, str], ...] = (
    ("ATR RESULT GOOD", "R1507"),
    ("ATR RESULT BAD", "R1508"),
    ("ATS RESULT GOOD", "R1509"),
    ("ATS RESULT BAD", "R1510"),
    ("LASER RESULT GOOD", "R1511"),
    ("LASER RESULT BAD", "R1512"),
)

#: First result device and how many consecutive result bits there are.
RESULT_BASE_DEVICE = RESULT_BITS[0][1]
RESULT_COUNT = len(RESULT_BITS)
