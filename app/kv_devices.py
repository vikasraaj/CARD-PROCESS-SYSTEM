"""Device types, address parsing, validation and value encoding for Keyence KV Host Link.

Address model notes
-------------------
* Word devices (DM, EM, FM, ZF, TM, Z, CM, T, C, ...) use plain decimal numbers.
* Hex devices (B, W) use hexadecimal numbers, e.g. ``B1A0`` or ``W7FFF``.
* Bit devices R, MR, LR and CR use Keyence's *channel + bit* notation written as one
  decimal number: ``channel * 100 + bit`` where ``bit`` is 00..15.  ``R100`` is
  channel 1 bit 0, ``R115`` is channel 1 bit 15, ``MR399915`` is channel 3999 bit 15.
  Zero suppression is allowed, so ``R00100`` equals ``R100``.  The ``R`` prefix may be
  omitted: a bare number such as ``100`` or ``100.S`` means ``R100`` / ``R100.S``.
* XYM aliases are accepted on input and converted to Keyence notation:
  ``X``/``Y`` -> ``R``, ``M`` -> ``MR``, ``L`` -> ``LR``, ``D`` -> ``DM``,
  ``E`` -> ``EM``, ``F`` -> ``FM``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Sequence, Union

from .kv_errors import KVProtocolError, KVValidationError
from .kv_floats import (
    FLOAT32_LONGS,
    FLOAT64_LONGS,
    decode_float32,
    decode_float64,
    encode_float32,
    encode_float64,
)

INTEGER_FORMATS = ("U", "S", "D", "L", "H")
FLOAT_FORMATS = ("F", "DF")
FORMATS = INTEGER_FORMATS + FLOAT_FORMATS
WIDE_FORMATS = ("D", "L", "F", "DF")
Value = Union[bool, int, float]


@dataclass(frozen=True)
class DeviceType:
    name: str
    is_bit: bool = False
    channel_bit: bool = False  # bit device addressed as channel*100 + bit
    addr_base: int = 10
    min_addr: int = 0
    max_addr: Optional[int] = None  # None = no client-side range check
    default_fmt: Optional[str] = None
    max_count_16: int = 1000
    max_count_32: int = 500
    writable: bool = True
    tc_struct: bool = False  # T/C style replies: contact, current value, set value


def _tc(name: str, *, tc_struct: bool = False, writable: bool = True) -> DeviceType:
    return DeviceType(
        name,
        default_fmt="D",
        min_addr=0,
        max_addr=3999,
        max_count_16=120,
        max_count_32=120,
        writable=writable,
        tc_struct=tc_struct,
    )


DEVICE_TYPES = {
    # Bit devices
    "R": DeviceType("R", is_bit=True, channel_bit=True, min_addr=0, max_addr=199915),
    "B": DeviceType("B", is_bit=True, addr_base=16, min_addr=0, max_addr=0x7FFF),
    "MR": DeviceType("MR", is_bit=True, channel_bit=True, min_addr=0, max_addr=399915),
    "LR": DeviceType("LR", is_bit=True, channel_bit=True, min_addr=0, max_addr=99915),
    "CR": DeviceType("CR", is_bit=True, channel_bit=True, min_addr=0, max_addr=7915),
    # Data memory and registers
    "DM": DeviceType("DM", min_addr=0, max_addr=65534, default_fmt="U"),
    "EM": DeviceType("EM", min_addr=0, max_addr=65534, default_fmt="U"),
    "FM": DeviceType("FM", min_addr=0, max_addr=32767, default_fmt="U"),
    "ZF": DeviceType("ZF", min_addr=0, max_addr=524287, default_fmt="U"),
    "W": DeviceType("W", addr_base=16, min_addr=0, max_addr=0x7FFF, default_fmt="U"),
    "TM": DeviceType(
        "TM", min_addr=0, max_addr=511, default_fmt="U", max_count_16=512, max_count_32=256
    ),
    # Spec lists Z01-Z10, but a real KV-X310 accepts Z0..Z10 (11 registers).
    "Z": DeviceType(
        "Z", min_addr=0, max_addr=10, default_fmt="U", max_count_16=11, max_count_32=11
    ),
    "CM": DeviceType("CM", min_addr=0, max_addr=7599, default_fmt="U"),
    # Timers and counters (32-bit devices, default format .D)
    # T and C return contact, current value and set value; TC/CC/TS/CS return one value.
    "T": _tc("T", tc_struct=True),
    "TC": _tc("TC"),
    "TS": _tc("TS", writable=False),
    "C": _tc("C", tc_struct=True),
    "CC": _tc("CC"),
    "CS": _tc("CS", writable=False),
    # Additional internal device types accepted by the PLC (ranges are not range-checked here)
    "VB": DeviceType("VB", default_fmt="U"),
    "AT": DeviceType("AT", default_fmt="U"),
    "VM": DeviceType("VM", default_fmt="U"),
    "CTH": DeviceType("CTH", default_fmt="D", max_count_16=120, max_count_32=120, tc_struct=True),
}

_XYM_WORD_ALIASES = {"D": "DM", "E": "EM", "F": "FM"}
_XYM_INDEX_ALIASES = {"M": ("MR", 63999), "L": ("LR", 15999)}

_DEVICE_RE = re.compile(r"^([A-Z]+)([0-9A-F]+)(?:\.([A-Z]+))?$")
_BARE_RELAY_RE = re.compile(r"^([0-9]+)(?:\.([A-Z]+))?$")
_XYM_XY_RE = re.compile(r"^([0-9]*)([0-9A-F])$")


def _check_range(dtype: DeviceType, address: int, spec: str) -> None:
    if address < dtype.min_addr or (dtype.max_addr is not None and address > dtype.max_addr):
        if dtype.max_addr is None:
            bounds = f">= {dtype.min_addr}"
        else:
            bounds = f"{dtype.min_addr}..{dtype.max_addr}"
        raise KVValidationError(
            f"Device address out of range in {spec!r}: {dtype.name} allows {bounds}"
        )


def _validate_float_spec(dtype: DeviceType, address: int, fmt: Optional[str], spec: str) -> None:
    if fmt not in FLOAT_FORMATS:
        return
    if dtype.is_bit or dtype.default_fmt != "U":
        raise KVValidationError(
            f"Float format '.{fmt}' is only valid for ordinary word devices: {spec!r}"
        )
    if dtype.max_addr is not None:
        words = 4 if fmt == "DF" else 2
        if address + words - 1 > dtype.max_addr:
            raise KVValidationError(
                f"Device {spec!r} needs {words} words from "
                f"{dtype.name}{address}, past the end of {dtype.name} ({dtype.max_addr})"
            )


@dataclass(frozen=True)
class Device:
    """A parsed, validated device reference such as ``DM100.S`` or ``R100``."""

    dtype: DeviceType
    address: int  # canonical numeric address (channel*100+bit for R/MR/LR/CR)
    text: str  # canonical address text without the prefix
    fmt: Optional[str] = None  # explicit format suffix, or None

    @property
    def prefix(self) -> str:
        return self.dtype.name

    @property
    def name(self) -> str:
        return f"{self.dtype.name}{self.text}"

    @property
    def is_bit(self) -> bool:
        return self.dtype.is_bit

    @property
    def effective_fmt(self) -> Optional[str]:
        return self.fmt if self.fmt is not None else self.dtype.default_fmt

    @property
    def is_wide(self) -> bool:
        return self.effective_fmt in WIDE_FORMATS

    @property
    def is_float(self) -> bool:
        """True for the pseudo-float formats ``.F`` (32-bit) and ``.DF`` (64-bit)."""
        return self.effective_fmt in FLOAT_FORMATS

    @property
    def is_double(self) -> bool:
        return self.effective_fmt == "DF"

    @property
    def wire_longs(self) -> int:
        """Number of consecutive signed 32-bit ``.L`` values this device uses."""
        if self.is_double:
            return FLOAT64_LONGS
        if self.is_float:
            return FLOAT32_LONGS
        return 1

    @property
    def bit_offset(self) -> Optional[int]:
        """Bit offset inside the channel for bit devices (0..15), else None."""
        if not self.dtype.is_bit:
            return None
        if self.dtype.channel_bit:
            return self.address % 100
        if self.dtype.addr_base == 16:
            return self.address % 16
        return None

    def command_text(self) -> str:
        return f"{self.name}.{self.fmt}" if self.fmt else self.name

    def wire_command_text(self) -> str:
        """Device text for the Host Link wire command.

        Float formats are not supported by the protocol, so they travel as
        raw bits through the signed 32-bit ``.L`` format.
        """
        if self.is_float:
            return f"{self.name}.L"
        return self.command_text()

    def __str__(self) -> str:
        return self.command_text()


def parse_device(spec: str) -> Device:
    """Parse and validate a device specification like ``"DM100.S"`` or ``"R100"``."""
    if not isinstance(spec, str):
        raise KVValidationError(f"Device must be a string, got {type(spec).__name__}")
    text = spec.strip().upper()
    if not text:
        raise KVValidationError("Device specification must not be empty")
    match = _DEVICE_RE.match(text)
    if match:
        prefix, addr_text, fmt = match.group(1), match.group(2), match.group(3)
    else:
        # The R (relay) prefix may be omitted: "100" means "R100".
        bare = _BARE_RELAY_RE.match(text)
        if not bare:
            raise KVValidationError(f"Invalid device specification: {spec!r}")
        prefix, addr_text, fmt = "R", bare.group(1), bare.group(2)
    if fmt is not None and fmt not in FORMATS:
        raise KVValidationError(
            f"Invalid format suffix '.{fmt}' in {spec!r}; "
            "expected one of .U .S .D .L .H .F .DF"
        )

    if prefix in _XYM_WORD_ALIASES:
        prefix = _XYM_WORD_ALIASES[prefix]
    elif prefix in _XYM_INDEX_ALIASES:
        if not addr_text.isdigit():
            raise KVValidationError(f"XYM device {spec!r} needs a decimal address")
        target, limit = _XYM_INDEX_ALIASES[prefix]
        index = int(addr_text, 10)
        if index > limit:
            raise KVValidationError(
                f"Device address out of range in {spec!r}: {prefix} allows 0..{limit}"
            )
        channel, bit = divmod(index, 16)
        address = channel * 100 + bit
        _validate_float_spec(DEVICE_TYPES[target], address, fmt, spec)
        return Device(DEVICE_TYPES[target], address, str(address), fmt)
    elif prefix in ("X", "Y"):
        xy = _XYM_XY_RE.match(addr_text)
        if not xy:
            raise KVValidationError(f"Invalid XYM relay address in {spec!r}")
        channel_text, bit_text = xy.group(1), xy.group(2)
        channel = int(channel_text, 10) if channel_text else 0
        bit = int(bit_text, 16)
        if bit > 15 or channel > 1999:
            raise KVValidationError(f"Device address out of range in {spec!r}: X/Y allows 0000..1999F")
        address = channel * 100 + bit
        _validate_float_spec(DEVICE_TYPES["R"], address, fmt, spec)
        return Device(DEVICE_TYPES["R"], address, str(address), fmt)

    dtype = DEVICE_TYPES.get(prefix)
    if dtype is None:
        raise KVValidationError(f"Unknown device type {prefix!r} in {spec!r}")

    if fmt in FLOAT_FORMATS and dtype.is_bit:
        raise KVValidationError(
            f"Float format '.{fmt}' is only valid for ordinary word devices: {spec!r}"
        )

    if dtype.channel_bit:
        if not addr_text.isdigit():
            raise KVValidationError(f"Device {dtype.name} needs a decimal address: {spec!r}")
        address = int(addr_text, 10)
        bit = address % 100
        if bit > 15:
            raise KVValidationError(
                f"Invalid bit number {bit:02d} in {spec!r}: the bit part of {dtype.name} "
                "must be 00..15 (address = channel*100 + bit)"
            )
        _check_range(dtype, address, spec)
        canonical = str(address)
    elif dtype.addr_base == 16:
        address = int(addr_text, 16)
        _check_range(dtype, address, spec)
        canonical = format(address, "X")
    else:
        if not addr_text.isdigit():
            raise KVValidationError(f"Device {dtype.name} needs a decimal address: {spec!r}")
        address = int(addr_text, 10)
        _check_range(dtype, address, spec)
        canonical = str(address)

    _validate_float_spec(dtype, address, fmt, spec)

    return Device(dtype, address, canonical, fmt)


def validate_count(device: Device, count: int) -> None:
    """Validate the device count for a consecutive read/write against the PLC limits."""
    if isinstance(count, bool) or not isinstance(count, int):
        raise KVValidationError(f"Count must be an integer, got {count!r}")
    if count < 1:
        raise KVValidationError(f"Count must be at least 1, got {count}")
    if device.is_float:
        wire_count = count * device.wire_longs
        limit = device.dtype.max_count_32
        if wire_count > limit:
            max_devices = limit // device.wire_longs
            raise KVValidationError(
                f"Count {count} exceeds the {device.effective_fmt} limit of "
                f"{max_devices} for {device.name}"
            )
        return
    limit = device.dtype.max_count_32 if device.is_wide else device.dtype.max_count_16
    if count > limit:
        width = "32-bit" if device.is_wide else "16-bit/bit"
        raise KVValidationError(
            f"Count {count} exceeds the {width} limit of {limit} for {device.name}"
        )


_NUMERIC_LIMITS = {
    "U": (0x0000, 0xFFFF),
    "S": (-0x8000, 0x7FFF),
    "D": (0x00000000, 0xFFFFFFFF),
    "L": (-0x80000000, 0x7FFFFFFF),
    "H": (0x0000, 0xFFFF),
}


def encode_numeric(value: Union[int, str], fmt: str) -> str:
    """Format a numeric value for transmission according to a format suffix."""
    if fmt not in INTEGER_FORMATS:
        raise KVValidationError(
            f"Invalid integer format {fmt!r}; expected one of .U .S .D .L .H"
        )
    if fmt == "H" and isinstance(value, str):
        try:
            value = int(value.strip(), 16)
        except ValueError:
            raise KVValidationError(f"Value {value!r} is not valid hexadecimal") from None
    if isinstance(value, bool) or not isinstance(value, int):
        raise KVValidationError(f"Value for '.{fmt}' must be an integer, got {value!r}")
    low, high = _NUMERIC_LIMITS[fmt]
    if not low <= value <= high:
        raise KVValidationError(f"Value {value} is out of range for '.{fmt}' ({low}..{high})")
    if fmt == "U":
        return f"{value:05d}"
    if fmt == "S":
        return f"{value:+06d}"
    if fmt == "D":
        return f"{value:010d}"
    if fmt == "L":
        return f"{value:+011d}"
    return f"{value:04X}"


def encode_bit(value: Value) -> str:
    """Format a single bit value as ``0`` or ``1``."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int) and value in (0, 1):
        return str(value)
    raise KVValidationError(f"Bit value must be True/False or 0/1, got {value!r}")


def _float_validation_error(exc: ValueError) -> KVValidationError:
    return KVValidationError(str(exc))


def encode_tokens(device: Device, value: Value) -> list[str]:
    """Format *value* as the Host Link wire tokens for *device*.

    Integer and bit devices produce one token.  ``.F`` produces one signed
    ``.L`` token (32-bit float bits); ``.DF`` produces two signed ``.L``
    tokens (64-bit double bits, low 32 bits first).
    """
    if not device.dtype.writable:
        raise KVValidationError(f"{device.dtype.name} is read-only and cannot be written")
    if device.effective_fmt == "F":
        try:
            raw = encode_float32(value)
        except ValueError as exc:
            raise _float_validation_error(exc) from None
        return [encode_numeric(raw, "L")]
    if device.effective_fmt == "DF":
        try:
            low, high = encode_float64(value)
        except ValueError as exc:
            raise _float_validation_error(exc) from None
        return [encode_numeric(low, "L"), encode_numeric(high, "L")]
    if device.is_bit and device.fmt is None:
        return [encode_bit(value)]
    return [encode_numeric(value, device.effective_fmt or "U")]


def encode_value(device: Device, value: Value) -> str:
    """Format a value for writing to ``device`` using its explicit or default format."""
    return " ".join(encode_tokens(device, value))


def parse_number(token: str, fmt: Optional[str]) -> int:
    """Parse one numeric field of a PLC response."""
    token = token.strip()
    if not token:
        raise KVProtocolError("Empty numeric field in PLC response")
    try:
        return int(token, 16) if fmt == "H" else int(token, 10)
    except ValueError:
        raise KVProtocolError(f"Invalid numeric value {token!r} in PLC response") from None


def decode_tokens(device: Device, tokens: Sequence[str]) -> Value:
    """Parse the wire token(s) of one device response.

    ``.F`` expects one signed 32-bit token and returns a float; ``.DF``
    expects two and returns a float decoded from low/high 32-bit halves.
    """
    if device.is_float:
        expected = device.wire_longs
        if len(tokens) != expected:
            noun = "field" if expected == 1 else "fields"
            raise KVProtocolError(
                f"Expected {expected} {noun} for {device.name}, got {tokens!r}"
            )
        raw = [parse_number(token, "L") for token in tokens]
        try:
            if device.is_double:
                return decode_float64(raw[0], raw[1])
            return decode_float32(raw[0])
        except ValueError as exc:
            raise KVProtocolError(str(exc)) from None
    if len(tokens) != 1:
        raise KVProtocolError(
            f"Expected 1 field for {device.name}, got {tokens!r}"
        )
    return decode_value(device, tokens[0])


def decode_value(device: Device, token: str) -> Value:
    """Parse one response field for ``device`` (bool for 1-bit reads, int otherwise)."""
    if device.is_bit and device.effective_fmt is None:
        if token == "0":
            return False
        if token == "1":
            return True
        raise KVProtocolError(f"Invalid bit value {token!r} in PLC response")
    if device.is_float:
        return decode_tokens(device, token.split())
    return parse_number(token, device.effective_fmt)


def format_mac(words: Sequence[int]) -> str:
    """Format three 16-bit words as a MAC address string ``XX:XX:XX:XX:XX:XX``."""
    parts = []
    for word in words:
        parts.append(f"{(word >> 8) & 0xFF:02X}")
        parts.append(f"{word & 0xFF:02X}")
    return ":".join(parts)
