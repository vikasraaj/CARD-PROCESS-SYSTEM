"""Typed data models and binary parsers for SCR3310 V2 responses."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterable, Tuple

from .extended_atr_constants import (
    READER_INFO_EXTENDED_SIZE,
    STATUS_WORDS,
    InputDeviceType,
    PowerUpSequence,
    SupportedProtocol,
    VoltageClass,
)
from .extended_atr_exceptions import CardStatusError, ResponseParseError


def _decode_bcd(value: int) -> int:
    """Decode a single BCD byte (e.g., 0x61 -> 61)."""
    high = (value >> 4) & 0x0F
    low = value & 0x0F
    if high > 9 or low > 9:
        raise ResponseParseError(f"Invalid BCD byte: 0x{value:02X}")
    return high * 10 + low


def _decode_serial(raw_bytes: bytes, declared_len: int) -> str:
    """Decode the serial number field from READER_GET_INFO_EXTENDED.

    The manual table states "Unicode serial number (MSB first)", while the
    actual wire capture on page 29 (`35 00 33 00 36 00 ...`) is UTF-16LE.
    This decoder handles UTF-16LE cleanly and falls back to ASCII/Latin-1
    if the payload does not match UTF-16LE framing.
    """
    length = min(max(declared_len, 0), len(raw_bytes))
    slice_bytes = raw_bytes[:length]
    if not slice_bytes:
        return ""

    # UTF-16LE check: even length and null high bytes typical of ASCII serial numbers
    if len(slice_bytes) % 2 == 0 and all(b == 0 for b in slice_bytes[1::2]):
        return slice_bytes.decode("utf-16-le").rstrip("\x00")

    # Fallback: UTF-16BE if null bytes are in even positions
    if len(slice_bytes) % 2 == 0 and all(b == 0 for b in slice_bytes[0::2]):
        return slice_bytes.decode("utf-16-be").rstrip("\x00")

    # Final fallback: ASCII bytes with embedded NULs stripped
    return slice_bytes.replace(b"\x00", b"").decode("latin-1").strip()


@dataclass(frozen=True)
class ReaderInfoExtended:
    """Parsed response from READER_GET_INFO_EXTENDED (0x1E, Section 6.1.2.12)."""

    major_version: int
    minor_version: int
    supported_modes: int
    supported_protocols: SupportedProtocol
    input_device_raw: int
    personality: int
    max_slots: int
    serial_length: int
    serial_number: str
    raw: bytes

    @property
    def firmware_version(self) -> str:
        """Formatted firmware version string (e.g., '1.00' or '6.01')."""
        return f"{self.major_version}.{self.minor_version:02d}"

    @property
    def input_device(self) -> InputDeviceType | int:
        """Decoded InputDeviceType enum when recognized, otherwise raw int."""
        try:
            return InputDeviceType(self.input_device_raw)
        except ValueError:
            return self.input_device_raw

    @property
    def supports_t0(self) -> bool:
        return bool(self.supported_protocols & SupportedProtocol.T0)

    @property
    def supports_t1(self) -> bool:
        return bool(self.supported_protocols & SupportedProtocol.T1)

    @classmethod
    def from_bytes(cls, data: Iterable[int] | bytes) -> "ReaderInfoExtended":
        """Parse the 38-byte SCARD_READER_GETINFO_PARAMS_EX structure."""
        buf = bytes(data)
        if len(buf) < READER_INFO_EXTENDED_SIZE:
            raise ResponseParseError(
                f"READER_GET_INFO_EXTENDED expected at least {READER_INFO_EXTENDED_SIZE} "
                f"bytes, got {len(buf)}"
            )
        (
            major_bcd,
            minor_bcd,
            supported_modes,
            supported_protocols_raw,
            input_device_raw,
            personality,
            max_slots,
            serial_len,
            serial_raw,
        ) = struct.unpack("<BBBHHBBB28s", buf[:READER_INFO_EXTENDED_SIZE])

        return cls(
            major_version=_decode_bcd(major_bcd),
            minor_version=_decode_bcd(minor_bcd),
            supported_modes=supported_modes,
            supported_protocols=SupportedProtocol(supported_protocols_raw),
            input_device_raw=input_device_raw,
            personality=personality,
            max_slots=max_slots,
            serial_length=serial_len,
            serial_number=_decode_serial(serial_raw, serial_len),
            raw=buf[:READER_INFO_EXTENDED_SIZE],
        )


@dataclass(frozen=True)
class PowerUpSettings:
    """Parsed response from CONTACT_GET_SET_POWERUPSEQUENCE (0x04, 0xFE)."""

    sequence: PowerUpSequence
    retry_delay_ms: int
    voltage_classes: VoltageClass

    @property
    def class_a_enabled(self) -> bool:
        return bool(self.voltage_classes & VoltageClass.CLASS_A_5V)

    @property
    def class_b_enabled(self) -> bool:
        return bool(self.voltage_classes & VoltageClass.CLASS_B_3V)

    @property
    def class_c_enabled(self) -> bool:
        return bool(self.voltage_classes & VoltageClass.CLASS_C_1V8)

    @classmethod
    def from_bytes(cls, data: Iterable[int] | bytes) -> "PowerUpSettings":
        buf = bytes(data)
        if len(buf) < 3:
            raise ResponseParseError(
                f"Power-up settings expected 3 bytes, got {len(buf)}"
            )
        try:
            seq = PowerUpSequence(buf[0])
        except ValueError as exc:
            raise ResponseParseError(
                f"Invalid power-up sequence byte: 0x{buf[0]:02X}"
            ) from exc
        return cls(
            sequence=seq,
            retry_delay_ms=buf[1],
            voltage_classes=VoltageClass(buf[2] & 0x07),
        )


@dataclass(frozen=True)
class APDUResponse:
    """Structured APDU response separating payload data and SW1/SW2."""

    data: bytes
    sw1: int
    sw2: int

    @property
    def sw(self) -> int:
        return (self.sw1 << 8) | self.sw2

    @property
    def sw_tuple(self) -> Tuple[int, int]:
        return (self.sw1, self.sw2)

    @property
    def status_description(self) -> str:
        return STATUS_WORDS.get((self.sw1, self.sw2), "UNKNOWN STATUS WORD")

    @property
    def is_success(self) -> bool:
        return self.sw1 == 0x90 and self.sw2 == 0x00

    def raise_for_status(self) -> "APDUResponse":
        """Raise CardStatusError if SW1/SW2 is not 90 00."""
        if not self.is_success:
            raise CardStatusError(self.sw1, self.sw2)
        return self

    @classmethod
    def from_bytes(cls, raw: Iterable[int] | bytes) -> "APDUResponse":
        buf = bytes(raw)
        if len(buf) < 2:
            raise ResponseParseError(
                f"APDU response must contain at least 2 status bytes, got {len(buf)}"
            )
        return cls(data=buf[:-2], sw1=buf[-2], sw2=buf[-1])
