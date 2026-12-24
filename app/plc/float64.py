"""IEEE-754 64-bit float values stored in Keyence DM registers.

The transport position, offset and speed are double-precision floats.  Each
value occupies four consecutive 16-bit DM words (low word first), which Host
Link transfers as two consecutive 32-bit ``.L`` values (signed bit patterns):

    DM10.L -> low 32 bits, DM12.L -> high 32 bits

The application encodes the double bits into two signed 32-bit integers on
write and decodes them again on read.
"""

from __future__ import annotations

import math
import struct

#: Number of consecutive 32-bit ``.L`` values in one 64-bit double.
LONG_COUNT = 2


def encode_float64(value: float) -> tuple[int, int]:
    """Return the two signed 32-bit ``.L`` words of *value* (low, high)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a number, got {value!r}")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError("Value is outside the 64-bit float range") from exc
    if not math.isfinite(value):
        raise ValueError("Value must be a finite number")
    raw = struct.pack("<d", value)
    return struct.unpack("<ii", raw)


def decode_float64(words: object) -> float:
    """Decode two signed 32-bit ``.L`` words (low, high) as a float64."""
    if not isinstance(words, (list, tuple)) or len(words) != LONG_COUNT:
        raise ValueError(
            f"Expected {LONG_COUNT} signed 32-bit words, got {words!r}"
        )
    low, high = words
    for part in (low, high):
        if isinstance(part, bool) or not isinstance(part, int):
            raise ValueError(f"Expected signed 32-bit integers, got {words!r}")
    try:
        packed = struct.pack("<ii", low, high)
    except struct.error as exc:
        raise ValueError(
            f"Read values {words!r} do not fit signed 32-bit integers"
        ) from exc
    return struct.unpack("<d", packed)[0]


def format_float64(value: float) -> str:
    """Format a float64 for display without binary rounding noise."""
    if not math.isfinite(value):
        return "--"
    text = f"{value:.15g}"
    return "0" if text == "-0" else text
