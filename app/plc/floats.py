"""IEEE-754 float and double helpers for the Keyence KV Host Link client.

Host Link has no native float format suffix, but it can move raw 32-bit data
through the signed ``.L`` format.  A single-precision float occupies two
16-bit words (one ``.L`` value); a double-precision float occupies four
16-bit words (two consecutive ``.L`` values, low 32 bits first):

    DM10.F  -> RD DM10.L            (one signed 32-bit bit pattern)
    DM10.DF -> RDS DM10.L 2         (low 32 bits, high 32 bits)

The helpers below convert between Python floats and those signed 32-bit
bit patterns.
"""

from __future__ import annotations

import math
import struct
from typing import Sequence

#: Number of signed 32-bit ``.L`` values used by each float format.
FLOAT32_LONGS = 1
FLOAT64_LONGS = 2


def _as_float(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a number, got {value!r}")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"Value is outside the {label} range") from exc
    if not math.isfinite(number):
        raise ValueError("Value must be a finite number")
    return number


def encode_float32(value: float) -> int:
    """Return the signed 32-bit ``.L`` representation of a float32 *value*."""
    number = _as_float(value, "32-bit float")
    try:
        raw = struct.pack("<f", number)
    except (OverflowError, struct.error) as exc:
        raise ValueError("Value is outside the 32-bit float range") from exc
    if not math.isfinite(struct.unpack("<f", raw)[0]):
        raise ValueError("Value is outside the 32-bit float range")
    return struct.unpack("<i", raw)[0]


def decode_float32(raw: int) -> float:
    """Decode one signed 32-bit ``.L`` value as an IEEE-754 float32."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Expected a 32-bit integer, got {raw!r}")
    try:
        packed = struct.pack("<i", raw)
    except struct.error as exc:
        raise ValueError(f"Value {raw} does not fit a signed 32-bit integer") from exc
    return struct.unpack("<f", packed)[0]


def encode_float64(value: float) -> tuple[int, int]:
    """Return the two signed 32-bit ``.L`` values (low, high) of a float64."""
    number = _as_float(value, "64-bit float")
    raw = struct.pack("<d", number)
    return struct.unpack("<ii", raw)


def decode_float64(
    words_or_low: object, high: int | None = None
) -> float:
    """Decode two signed 32-bit ``.L`` values (low, high) as a float64.

    Accepts either ``(low, high)`` as separate arguments or a 2-item
    sequence such as ``[low, high]``.
    """
    if high is None:
        if not isinstance(words_or_low, (list, tuple)) or len(words_or_low) != 2:
            raise ValueError(f"Expected 2 signed 32-bit words, got {words_or_low!r}")
        low, high = words_or_low
    else:
        low = words_or_low
    for part in (low, high):
        if isinstance(part, bool) or not isinstance(part, int):
            raise ValueError(
                f"Expected signed 32-bit integers, got {(low, high)!r}"
            )
    try:
        packed = struct.pack("<ii", low, high)
    except struct.error as exc:
        raise ValueError(
            f"Read values {(low, high)!r} do not fit signed 32-bit integers"
        ) from exc
    return struct.unpack("<d", packed)[0]


def format_float32(value: float) -> str:
    """Format a float32 for display without binary rounding noise."""
    if not math.isfinite(value):
        return "--"
    text = f"{value:.7g}"
    return "0" if text == "-0" else text


def format_float64(value: float) -> str:
    """Format a float64 for display without binary rounding noise."""
    if not math.isfinite(value):
        return "--"
    text = f"{value:.15g}"
    return "0" if text == "-0" else text
