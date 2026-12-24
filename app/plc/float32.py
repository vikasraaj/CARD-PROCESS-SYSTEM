"""IEEE-754 float32 values stored in 32-bit Keyence devices.

Transport position, offset and speed occupy two consecutive DM words (low
word first) and are interpreted by the PLC as 32-bit float values.  Host
Link transfers those same two words as a signed 32-bit ``.L`` value, so the
application encodes the float bits into that signed integer on write and
decodes them again on read.
"""

from __future__ import annotations

import math
import struct


def encode_float32(value: float) -> int:
    """Return the signed 32-bit ``.L`` representation of *value*."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a number, got {value!r}")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("Value must be a finite number")
    try:
        raw = struct.pack("<f", value)
    except (OverflowError, struct.error) as exc:
        raise ValueError("Value is outside the 32-bit float range") from exc
    return struct.unpack("<i", raw)[0]


def decode_float32(raw: int) -> float:
    """Decode a signed 32-bit ``.L`` value as an IEEE-754 float32."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Expected a 32-bit integer, got {raw!r}")
    try:
        packed = struct.pack("<i", raw)
    except struct.error as exc:
        raise ValueError(f"Value {raw} does not fit a signed 32-bit integer") from exc
    return struct.unpack("<f", packed)[0]


def format_float32(value: float) -> str:
    """Format a float32 for display without binary rounding noise."""
    if not math.isfinite(value):
        return "--"
    text = f"{value:.7g}"
    return "0" if text == "-0" else text
