"""High-level Python API for all Identiv SCR3310 V2 features."""

from __future__ import annotations

import struct
from contextlib import contextmanager
from typing import Dict, Iterable, Iterator, List, Optional, Tuple, Union

from .extended_atr_constants import (
    DEFAULT_READER_PREFIXES,
    USB_PID,
    ClockDivisor,
    EscapeCommand,
    GuardTimeType,
    PowerUpSequence,
    PowerUpSubCommand,
    ReaderMode,
    VoltageClass,
    WaitTimeType,
)
from .extended_atr_exceptions import (
    ReaderNotFoundError,
    ResponseParseError,
    ValidationError,
)
from .extended_atr_models import APDUResponse, PowerUpSettings, ReaderInfoExtended
from .extended_atr_transport import PCSCTransport, TransportProtocol


def _validate_uint8(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 0xFF):
        raise ValidationError(f"{name} must be an integer in range 0..255, got {value!r}")
    return value


def _validate_uint16(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 0xFFFF):
        raise ValidationError(f"{name} must be an integer in range 0..65535, got {value!r}")
    return value


def _validate_uint32(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 0xFFFFFFFF):
        raise ValidationError(
            f"{name} must be an integer in range 0..4294967295, got {value!r}"
        )
    return value


def _require_len(data: bytes, expected: int, command_name: str) -> bytes:
    if len(data) < expected:
        raise ResponseParseError(
            f"{command_name} expected at least {expected} byte(s), got {len(data)}: "
            f"{data.hex(' ').upper()}"
        )
    return data


class SCR3310V2Reader:
    """Full-featured controller for the Identiv SCR3310 V2 contact smart card reader.

    Supports both:
      - Standard ISO/IEC 7816 PC/SC operations (T=0, T=1 APDU transmit, ATR, status)
      - All documented SCR3310 V2 CCID Escape commands (Section 6.1.2)

    Usage:
        with SCR3310V2Reader() as reader:
            info = reader.get_info_extended()
            print(f"FW {info.firmware_version}, S/N {info.serial_number}")
            with reader.led_override():
                reader.set_led(True)
    """

    def __init__(
        self,
        reader_name: Optional[str] = None,
        *,
        transport: Optional[TransportProtocol] = None,
        escape_ioctl: Optional[int] = None,
        auto_connect: bool = False,
        direct: bool = True,
    ) -> None:
        self._transport: TransportProtocol = (
            transport if transport is not None else PCSCTransport(escape_ioctl=escape_ioctl)
        )
        self._requested_name = reader_name
        if auto_connect:
            self.connect(direct=direct)

    # ------------------------------------------------------------------
    # Discovery & connection management
    # ------------------------------------------------------------------

    @classmethod
    def discover_readers(
        cls,
        *,
        transport: Optional[TransportProtocol] = None,
        include_all: bool = False,
    ) -> List[str]:
        """List connected SCR3310 V2 PC/SC reader names.

        Set include_all=True to return all PC/SC readers visible on the system.
        """
        own_transport = transport is None
        t = transport if transport is not None else PCSCTransport()
        try:
            all_readers = t.list_readers()
        finally:
            if own_transport:
                t.close()

        if include_all:
            return all_readers

        lowered_prefixes = tuple(p.lower() for p in DEFAULT_READER_PREFIXES)
        return [
            name
            for name in all_readers
            if any(prefix in name.lower() for prefix in lowered_prefixes)
        ]

    @property
    def is_connected(self) -> bool:
        return self._transport.is_connected

    @property
    def reader_name(self) -> Optional[str]:
        return self._transport.reader_name

    @property
    def active_protocol(self) -> int:
        return self._transport.active_protocol

    def connect(
        self,
        reader_name: Optional[str] = None,
        *,
        direct: bool = True,
    ) -> str:
        """Connect to the SCR3310 V2 reader.

        Args:
            reader_name: Explicit PC/SC reader name. If omitted, auto-discovers
                the first matching SCR3310 V2 reader.
            direct: If True (default), connects with SCARD_SHARE_DIRECT so escape
                commands work even without a card inserted. Set False to power up
                an inserted card for standard APDU transmission.
        """
        target = reader_name or self._requested_name
        if target is None:
            matches = self.discover_readers(transport=self._transport)
            if not matches:
                available = self._transport.list_readers()
                raise ReaderNotFoundError(
                    "No Identiv SCR3310 V2 reader found. "
                    f"Available PC/SC readers: {available or 'none'}"
                )
            target = matches[0]
        self._transport.connect(target, direct=direct)
        return target

    def reconnect(self, *, direct: bool = False) -> int:
        """Reconnect to switch between direct (escape-only) and card (T=0/T=1) mode."""
        return self._transport.reconnect(direct=direct)

    def disconnect(self, disposition: Optional[int] = None) -> None:
        self._transport.disconnect(disposition=disposition)

    def close(self) -> None:
        self._transport.close()

    def __enter__(self) -> "SCR3310V2Reader":
        if not self.is_connected:
            self.connect(direct=True)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Low-level escape helper
    # ------------------------------------------------------------------

    def raw_escape(
        self,
        command: Union[EscapeCommand, int],
        payload: Iterable[int] | bytes = b"",
    ) -> bytes:
        """Send an arbitrary escape command `[command, *payload]` via SCardControl."""
        code = _validate_uint8(int(command), "command")
        body = bytes(payload)
        return self._transport.control_escape(bytes([code]) + body, command_code=code)

    # ------------------------------------------------------------------
    # Reader Mode (0x01 / 0x02) — Section 6.1.2.1 & 6.1.2.2
    # ------------------------------------------------------------------

    def set_mode(self, mode: Union[ReaderMode, int]) -> None:
        """Set reader operating mode (ISO, EMV, or SYNCHRONOUS)."""
        if isinstance(mode, bool):
            raise ValidationError(f"Invalid reader mode {mode!r}. Expected ReaderMode or int.")
        try:
            validated = ReaderMode(mode)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid reader mode {mode!r}. Expected one of: "
                f"{[m.name for m in ReaderMode]}"
            ) from exc
        self.raw_escape(EscapeCommand.CONTACT_SETMODE, bytes([int(validated)]))

    def get_mode(self) -> ReaderMode:
        """Retrieve current active reader mode."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GETMODE),
            1,
            "CONTACT_GETMODE",
        )
        try:
            return ReaderMode(resp[0])
        except ValueError as exc:
            raise ResponseParseError(
                f"Unknown reader mode returned by firmware: 0x{resp[0]:02X}"
            ) from exc

    @contextmanager
    def mode_context(self, mode: Union[ReaderMode, int]) -> Iterator[None]:
        """Temporarily switch reader mode and restore the previous mode on exit."""
        previous = self.get_mode()
        self.set_mode(mode)
        try:
            yield
        finally:
            self.set_mode(previous)

    # ------------------------------------------------------------------
    # Power-Up Sequence & Voltage Classes (0x04) — Section 6.1.2.3
    # ------------------------------------------------------------------

    def get_power_up_settings(self) -> PowerUpSettings:
        """Retrieve power-up sequence order, retry delay (ms), and voltage mask."""
        resp = self.raw_escape(
            EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE,
            bytes([int(PowerUpSubCommand.GET_ALL)]),
        )
        return PowerUpSettings.from_bytes(resp)

    def get_power_up_sequence(self) -> PowerUpSequence:
        """Retrieve current voltage activation sequence only (0x04 0xFF)."""
        resp = _require_len(
            self.raw_escape(
                EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE,
                bytes([int(PowerUpSubCommand.GET_SEQUENCE)]),
            ),
            1,
            "CONTACT_GET_SET_POWERUPSEQUENCE(GET_SEQUENCE)",
        )
        try:
            return PowerUpSequence(resp[0])
        except ValueError as exc:
            raise ResponseParseError(
                f"Invalid power-up sequence returned: 0x{resp[0]:02X}"
            ) from exc

    def set_power_up_sequence(self, sequence: Union[PowerUpSequence, int]) -> None:
        """Set voltage activation order (CLASS_A_FIRST: 5V->3V->1.8V, or CLASS_C_FIRST)."""
        if isinstance(sequence, bool):
            raise ValidationError(f"Invalid power-up sequence {sequence!r}.")
        try:
            seq = PowerUpSequence(sequence)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid power-up sequence {sequence!r}. Expected CLASS_A_FIRST or CLASS_C_FIRST."
            ) from exc
        self.raw_escape(
            EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE,
            bytes([int(seq)]),
        )

    def set_power_up_retry_delay_ms(self, delay_ms: int) -> None:
        """Set delay between successive voltage activation retries (0..255 ms)."""
        d = _validate_uint8(delay_ms, "delay_ms")
        self.raw_escape(
            EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE,
            bytes([int(PowerUpSubCommand.SET_RETRY_DELAY), d]),
        )

    def set_voltage_classes(self, classes: Union[VoltageClass, int]) -> None:
        """Enable/disable ISO/IEC 7816 voltage classes (bitmask of A=0x01, B=0x02, C=0x04)."""
        if isinstance(classes, bool):
            raise ValidationError(f"Invalid voltage classes {classes!r}.")
        mask = int(classes) & 0xFF
        if mask & ~0x07:
            raise ValidationError(
                f"Invalid voltage class bitmask 0x{mask:02X}. Only bits 0..2 (0x00..0x07) are valid."
            )
        if mask == 0:
            raise ValidationError("At least one voltage class (A, B, or C) should be enabled.")
        self.raw_escape(
            EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE,
            bytes([int(PowerUpSubCommand.SET_VOLTAGE_MASK), mask]),
        )

    # ------------------------------------------------------------------
    # EMV Loopback Commands (0x05 / 0x06) — Section 6.1.2.4 & 6.1.2.5
    # ------------------------------------------------------------------

    def emv_loopback(self) -> None:
        """Trigger continuous EMV loopback test mode on the reader."""
        self.raw_escape(EscapeCommand.CONTACT_EMV_LOOPBACK)

    def emv_single_mode(self) -> None:
        """Trigger one-shot EMV Level 1 loopback test mode."""
        self.raw_escape(EscapeCommand.CONTACT_EMV_SINGLEMODE)

    # ------------------------------------------------------------------
    # Card APDU / Raw Transfer via Escape (0x08 / 0x10) — Section 6.1.2.6 & 6.1.2.8
    # ------------------------------------------------------------------

    def escape_apdu_transfer(
        self,
        short_apdu: Iterable[int] | bytes,
        *,
        check_status: bool = False,
    ) -> APDUResponse:
        """Exchange a short APDU via CONTACT_APDU_TRANSFER (0x08).

        Used primarily in Synchronous mode (MCard API) or when bypassing standard
        SCardTransmit. Card must already be inserted and powered.
        """
        cmd = bytes(short_apdu)
        if len(cmd) < 4:
            raise ValidationError("APDU must be at least 4 bytes (CLA INS P1 P2).")
        if len(cmd) > 261:
            raise ValidationError(
                f"CONTACT_APDU_TRANSFER supports short APDUs only (max 261 bytes), got {len(cmd)}."
            )
        raw_resp = self.raw_escape(EscapeCommand.CONTACT_APDU_TRANSFER, cmd)
        resp = APDUResponse.from_bytes(raw_resp)
        if check_status:
            resp.raise_for_status()
        return resp

    def exchange_raw(
        self,
        raw_data: Iterable[int] | bytes,
        expected_length: int = 0,
    ) -> bytes:
        """Perform raw card exchange via CONTACT_EXCHANGE_RAW (0x10).

        Note: Per manual Section 6.1.2.8, the card is deactivated by firmware
        upon any reception error.
        """
        payload = bytes(raw_data)
        if not payload:
            raise ValidationError("raw_data must not be empty.")
        send_len = _validate_uint16(len(payload), "len(raw_data)")
        exp_len = _validate_uint16(expected_length, "expected_length")
        header = struct.pack("<HH", send_len, exp_len)
        return self.raw_escape(EscapeCommand.CONTACT_EXCHANGE_RAW, header + payload)

    # ------------------------------------------------------------------
    # Standard PC/SC APDU Transfer & Card Status
    # ------------------------------------------------------------------

    def transmit_apdu(
        self,
        apdu: Iterable[int] | bytes,
        *,
        check_status: bool = False,
    ) -> APDUResponse:
        """Transmit an APDU using standard pyscard SCardTransmit (T=0 / T=1)."""
        cmd = bytes(apdu)
        if len(cmd) < 4:
            raise ValidationError("APDU must be at least 4 bytes (CLA INS P1 P2).")
        raw_resp = self._transport.transmit(cmd)
        resp = APDUResponse.from_bytes(raw_resp)
        if check_status:
            resp.raise_for_status()
        return resp

    def get_card_status(self) -> Tuple[str, int, int, bytes]:
        """Return `(reader_name, state, active_protocol, atr_bytes)` from SCardStatus."""
        return self._transport.get_status()

    def get_atr(self) -> bytes:
        """Return the inserted card's ATR bytes (requires non-direct card connection)."""
        _, _, _, atr = self.get_card_status()
        return atr

    # ------------------------------------------------------------------
    # PPS Control (0x0F) — Section 6.1.2.7
    # ------------------------------------------------------------------

    def set_pps_enabled(self, enabled: bool) -> None:
        """Enable or disable firmware PPS negotiation.

        Note: Takes effect on the next card connect.
        Warning: Escape byte value is inverted in hardware: 0 = ENABLE, 1 = DISABLE.
        """
        control_byte = 0x00 if enabled else 0x01
        self.raw_escape(EscapeCommand.CONTACT_CONTROL_PPS, bytes([control_byte]))

    # ------------------------------------------------------------------
    # Reader Identification & Extended Info (0x12 / 0x1E) — Section 6.1.2.9 & 6.1.2.12
    # ------------------------------------------------------------------

    def get_ifd_type(self) -> int:
        """Return USB PID reported by firmware (expected 0x5116 for SCR3310 V2)."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.READER_GET_IFDTYPE),
            2,
            "READER_GET_IFDTYPE",
        )
        # Returned LSB first: 0x16 0x51 -> 0x5116
        return struct.unpack("<H", resp[:2])[0]

    def get_info_extended(self) -> ReaderInfoExtended:
        """Retrieve firmware version, capabilities, and Unicode serial number (0x1E)."""
        resp = self.raw_escape(EscapeCommand.READER_GET_INFO_EXTENDED)
        return ReaderInfoExtended.from_bytes(resp)

    # ------------------------------------------------------------------
    # LED Control (0x19 / 0xB2) — Section 6.1.2.10 & 6.1.2.11
    # ------------------------------------------------------------------

    def get_led_fw_control(self) -> bool:
        """Return True if LED is currently controlled by firmware (default), False if manual."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.READER_LED_CONTROL_BY_FW, b"\xFF"),
            1,
            "READER_LED_CONTROL_BY_FW(GET)",
        )
        # Hardware encoding: 0 = FW control enabled, 1 = FW control disabled
        if resp[0] not in (0x00, 0x01):
            raise ResponseParseError(
                f"Unexpected LED FW control state byte: 0x{resp[0]:02X}"
            )
        return resp[0] == 0x00

    def set_led_fw_control(self, enabled: bool) -> None:
        """Enable (True) or disable (False) automatic firmware LED control."""
        val = 0x00 if enabled else 0x01
        self.raw_escape(EscapeCommand.READER_LED_CONTROL_BY_FW, bytes([val]))

    def set_led(self, on: bool, *, led_index: int = 0) -> None:
        """Set green LED state (OFF=False, ON=True).

        Disable firmware LED control first via `set_led_fw_control(False)` or use
        the `led_override()` context manager; otherwise firmware overwrites it.
        """
        idx = _validate_uint8(led_index, "led_index")
        state = 0x01 if on else 0x00
        self.raw_escape(EscapeCommand.READER_LED_CONTROL, bytes([idx, state]))

    @contextmanager
    def led_override(self) -> Iterator[None]:
        """Context manager that disables FW LED control and restores it on exit."""
        was_fw_controlled = self.get_led_fw_control()
        if was_fw_controlled:
            self.set_led_fw_control(False)
        try:
            yield
        finally:
            if was_fw_controlled:
                self.set_led_fw_control(True)

    # ------------------------------------------------------------------
    # Smart Card Clock Frequency (0x1F) — Section 6.1.2.13
    # ------------------------------------------------------------------

    def get_clock_divisor(self) -> ClockDivisor | int:
        """Get current smart card SCCLK divisor (default 10 = 4.8 MHz)."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GET_SET_CLK_FREQUENCY, b"\xFF"),
            1,
            "CONTACT_GET_SET_CLK_FREQUENCY(GET)",
        )
        try:
            return ClockDivisor(resp[0])
        except ValueError:
            return resp[0]

    def get_clock_frequency_mhz(self) -> float:
        """Get current nominal smart card clock frequency in MHz."""
        div = self.get_clock_divisor()
        if isinstance(div, ClockDivisor):
            return div.frequency_mhz
        if div == 0:
            raise ResponseParseError("Reader returned invalid clock divisor 0.")
        return round(48.0 / div, 2)

    def set_clock_divisor(self, divisor: Union[ClockDivisor, int]) -> None:
        """Set smart card clock divisor (takes effect immediately).

        Valid values per manual: 12 (4MHz), 10 (4.8MHz), 8 (6MHz), 7 (6.8MHz),
        6 (8MHz), 5 (9.6MHz), 4 (12MHz), 3 (16MHz).
        """
        if isinstance(divisor, bool):
            raise ValidationError(f"Invalid clock divisor {divisor!r}.")
        try:
            div = ClockDivisor(divisor)
        except ValueError as exc:
            valid = [d.value for d in ClockDivisor]
            raise ValidationError(
                f"Invalid clock divisor {divisor!r}. Valid divisors: {valid}"
            ) from exc
        self.raw_escape(EscapeCommand.CONTACT_GET_SET_CLK_FREQUENCY, bytes([int(div)]))

    # ------------------------------------------------------------------
    # ETU (0x80) — Section 6.1.2.14
    # ------------------------------------------------------------------

    def get_etu(self) -> int:
        """Get current smart card ETU value (32-bit big-endian integer)."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GET_SET_ETU, b"\x00"),
            4,
            "CONTACT_GET_SET_ETU(GET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    def set_etu(self, etu: int) -> int:
        """Set current smart card ETU value (takes effect immediately).

        Returns the active ETU echoed back by the firmware.
        """
        val = _validate_uint32(etu, "etu")
        resp = _require_len(
            self.raw_escape(
                EscapeCommand.CONTACT_GET_SET_ETU,
                b"\x01" + struct.pack(">I", val),
            ),
            4,
            "CONTACT_GET_SET_ETU(SET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    # ------------------------------------------------------------------
    # Wait Time: CWT / BWT (0x81) — Section 6.1.2.15
    # ------------------------------------------------------------------

    def get_wait_time(self, wait_type: Union[WaitTimeType, int]) -> int:
        """Get CWT (in ETU) or BWT (in units of 1.25 ms)."""
        if isinstance(wait_type, bool):
            raise ValidationError(f"Invalid wait time type {wait_type!r}.")
        try:
            wt = WaitTimeType(wait_type)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid wait time type {wait_type!r}. Expected CWT (0) or BWT (1)."
            ) from exc
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GET_SET_WAITTIME, bytes([0x00, int(wt)])),
            4,
            "CONTACT_GET_SET_WAITTIME(GET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    def set_wait_time(self, wait_type: Union[WaitTimeType, int], value: int) -> int:
        """Set CWT (units: ETU) or BWT (units: 1.25 ms). Takes effect on next card exchange."""
        if isinstance(wait_type, bool):
            raise ValidationError(f"Invalid wait time type {wait_type!r}.")
        try:
            wt = WaitTimeType(wait_type)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid wait time type {wait_type!r}. Expected CWT (0) or BWT (1)."
            ) from exc
        val = _validate_uint32(value, "value")
        resp = _require_len(
            self.raw_escape(
                EscapeCommand.CONTACT_GET_SET_WAITTIME,
                bytes([0x01, int(wt)]) + struct.pack(">I", val),
            ),
            4,
            "CONTACT_GET_SET_WAITTIME(SET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    # ------------------------------------------------------------------
    # Guard Time: CGT / BGT (0x82) — Section 6.1.2.16
    # ------------------------------------------------------------------

    def get_guard_time(self, guard_type: Union[GuardTimeType, int]) -> int:
        """Get Character Guard Time (CGT) or Block Guard Time (BGT) in ETU."""
        if isinstance(guard_type, bool):
            raise ValidationError(f"Invalid guard time type {guard_type!r}.")
        try:
            gt = GuardTimeType(guard_type)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid guard time type {guard_type!r}. Expected CGT (0) or BGT (1)."
            ) from exc
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GET_SET_GUARDTIME, bytes([0x00, int(gt)])),
            4,
            "CONTACT_GET_SET_GUARDTIME(GET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    def set_guard_time(self, guard_type: Union[GuardTimeType, int], value: int) -> int:
        """Set Character Guard Time (CGT) or Block Guard Time (BGT) in ETU."""
        if isinstance(guard_type, bool):
            raise ValidationError(f"Invalid guard time type {guard_type!r}.")
        try:
            gt = GuardTimeType(guard_type)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid guard time type {guard_type!r}. Expected CGT (0) or BGT (1)."
            ) from exc
        val = _validate_uint32(value, "value")
        resp = _require_len(
            self.raw_escape(
                EscapeCommand.CONTACT_GET_SET_GUARDTIME,
                bytes([0x01, int(gt)]) + struct.pack(">I", val),
            ),
            4,
            "CONTACT_GET_SET_GUARDTIME(SET)",
        )
        return struct.unpack(">I", resp[:4])[0]

    # ------------------------------------------------------------------
    # Memory Card Write Timeout (0x85) — Section 6.1.2.17
    # ------------------------------------------------------------------

    def get_mcard_write_timeout_ms(self) -> int:
        """Get post-write delay applied to synchronous memory cards (in ms)."""
        resp = _require_len(
            self.raw_escape(EscapeCommand.CONTACT_GET_SET_MCARD_TIMEOUT, b"\x00"),
            1,
            "CONTACT_GET_SET_MCARD_TIMEOUT(GET)",
        )
        return resp[0]

    def set_mcard_write_timeout_ms(self, delay_ms: int) -> None:
        """Set post-write delay applied to synchronous memory cards (0..255 ms).

        Note: Manual page 34 briefly says "in seconds" in one line while the
        description, parameter table, and return spec all state milliseconds.
        """
        val = _validate_uint8(delay_ms, "delay_ms")
        self.raw_escape(EscapeCommand.CONTACT_GET_SET_MCARD_TIMEOUT, bytes([0x01, val]))

    # ------------------------------------------------------------------
    # ATR Validation (0x88) — Section 6.1.2.18
    # ------------------------------------------------------------------

    def set_atr_validation_enabled(self, enabled: bool) -> None:
        """Enable (default) or disable ISO/IEC 7816 ATR validation in firmware.

        Disabling allows powering up non-compliant cards.
        """
        val = 0x00 if enabled else 0x01
        self.raw_escape(EscapeCommand.CONTACT_CONTROL_ATR_VALIDATION, bytes([val]))

    # ------------------------------------------------------------------
    # Transfer Mode Escape (0x70) — listed in Section 6.1.2 table only
    # ------------------------------------------------------------------

    def control_xfer_mode_raw(self, payload: Iterable[int] | bytes = b"") -> bytes:
        """Send undocumented READER_CONTROL_XFER_MODE (0x70) escape command.

        This command code is listed in Section 6.1.2 (page 21) without payload
        documentation in the reference manual. Provided as a raw pass-through.
        """
        return self.raw_escape(EscapeCommand.READER_CONTROL_XFER_MODE, payload)

    # ------------------------------------------------------------------
    # Diagnostics helper
    # ------------------------------------------------------------------

    def get_diagnostics(self) -> Dict[str, object]:
        """Collect a complete read-only snapshot of reader identity and timing config."""
        info = self.get_info_extended()
        ifd_type = self.get_ifd_type()
        power_up = self.get_power_up_settings()
        return {
            "reader_name": self.reader_name,
            "ifd_pid_hex": f"0x{ifd_type:04X}",
            "pid_matches_scr3310v2": ifd_type == USB_PID,
            "firmware_version": info.firmware_version,
            "serial_number": info.serial_number,
            "supported_modes": info.supported_modes,
            "supports_t0": info.supports_t0,
            "supports_t1": info.supports_t1,
            "max_slots": info.max_slots,
            "active_mode": self.get_mode().name,
            "power_up_sequence": power_up.sequence.name,
            "power_up_retry_delay_ms": power_up.retry_delay_ms,
            "voltage_classes": power_up.voltage_classes.name,
            "led_fw_controlled": self.get_led_fw_control(),
            "clock_divisor": int(self.get_clock_divisor()),
            "clock_frequency_mhz": self.get_clock_frequency_mhz(),
            "etu": self.get_etu(),
            "cwt_etu": self.get_wait_time(WaitTimeType.CWT),
            "bwt_1_25ms": self.get_wait_time(WaitTimeType.BWT),
            "cgt_etu": self.get_guard_time(GuardTimeType.CGT),
            "bgt_etu": self.get_guard_time(GuardTimeType.BGT),
            "mcard_write_timeout_ms": self.get_mcard_write_timeout_ms(),
        }
