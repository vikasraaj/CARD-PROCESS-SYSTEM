"""Comprehensive unit tests for scr3310v2 using exact byte captures from the manual."""

from __future__ import annotations

import platform
import unittest
from typing import Dict, Iterable, List, Optional, Tuple
from unittest.mock import patch

from scr3310v2 import (
    USB_PID,
    CardStatusError,
    ClockDivisor,
    EscapeCommand,
    EscapeDisabledError,
    GuardTimeType,
    InputDeviceType,
    PCSCTransport,
    PowerUpSequence,
    ProtocolError,
    ReaderInfoExtended,
    ReaderMode,
    ReaderNotFoundError,
    ResponseParseError,
    SCR3310V2Reader,
    SupportedProtocol,
    ValidationError,
    VoltageClass,
    WaitTimeType,
)


# Exact 38-byte sample from Manual Section 6.1.2.12 (Page 29)
MANUAL_INFO_EXTENDED_SAMPLE = bytes.fromhex(
    "01 00 03 03 00 00 00 00 01 1C "
    "35 00 33 00 36 00 39 00 31 00 33 00 30 00 "
    "31 00 32 00 30 00 30 00 30 00 36 00 32 00"
)


class MockTransport:
    """In-memory mock transport implementing TransportProtocol."""

    def __init__(self, readers: Optional[List[str]] = None) -> None:
        self.readers = readers if readers is not None else ["Identiv SCR3310 V2 Smart Card Reader 0"]
        self._connected = False
        self._reader_name: Optional[str] = None
        self._active_protocol = 0
        self.sent_escapes: List[bytes] = []
        self.escape_responses: Dict[bytes, bytes] = {}
        self.default_escape_response = b""
        self.sent_apdus: List[bytes] = []
        self.apdu_response = bytes([0xDE, 0xAD, 0x90, 0x00])
        self.atr = bytes([0x3B, 0x6F, 0x00, 0x00])

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def reader_name(self) -> Optional[str]:
        return self._reader_name

    @property
    def active_protocol(self) -> int:
        return self._active_protocol

    def list_readers(self) -> List[str]:
        return list(self.readers)

    def connect(
        self,
        reader_name: str,
        *,
        direct: bool = True,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
    ) -> int:
        self._connected = True
        self._reader_name = reader_name
        self._active_protocol = 0 if direct else 1
        return self._active_protocol

    def reconnect(
        self,
        *,
        direct: bool = False,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
        initialization: Optional[int] = None,
    ) -> int:
        self._active_protocol = 0 if direct else 2
        return self._active_protocol

    def disconnect(self, disposition: Optional[int] = None) -> None:
        self._connected = False
        self._active_protocol = 0

    def control_escape(
        self,
        payload: Iterable[int] | bytes,
        *,
        command_code: Optional[int] = None,
    ) -> bytes:
        data = bytes(payload)
        self.sent_escapes.append(data)
        if data in self.escape_responses:
            return self.escape_responses[data]
        return self.default_escape_response

    def transmit(self, apdu: Iterable[int] | bytes) -> bytes:
        self.sent_apdus.append(bytes(apdu))
        return self.apdu_response

    def get_attrib(self, attr_id: int) -> bytes:
        return b""

    def get_status(self) -> Tuple[str, int, int, bytes]:
        return (self._reader_name or "", 0x06, self._active_protocol, self.atr)

    def close(self) -> None:
        self._connected = False


class FakeScard:
    """Minimal mock of smartcard.scard for testing PCSCTransport cross-platform logic."""

    SCARD_S_SUCCESS = 0
    SCARD_SCOPE_USER = 0
    SCARD_SHARE_DIRECT = 3
    SCARD_SHARE_SHARED = 2
    SCARD_PROTOCOL_UNDEFINED = 0
    SCARD_PROTOCOL_T0 = 1
    SCARD_PROTOCOL_T1 = 2
    SCARD_PCI_T0 = ("PCI", 0)
    SCARD_PCI_T1 = ("PCI", 1)
    SCARD_LEAVE_CARD = 0
    SCARD_RESET_CARD = 1
    SCARD_E_NO_READERS_AVAILABLE = -2146435026

    def __init__(self) -> None:
        self.last_ioctl: Optional[int] = None
        self.control_hresult = 0
        self.control_response = [0x16, 0x51]

    @staticmethod
    def SCARD_CTL_CODE(code: int) -> int:
        return 0x42000000 + code

    @staticmethod
    def SCardGetErrorMessage(hresult: int) -> str:
        return f"MOCK_ERR_{hresult & 0xFFFFFFFF:08X}"

    def SCardEstablishContext(self, scope: int):
        return (0, "HCTX")

    def SCardListReaders(self, hctx, groups):
        return (0, ["Identiv SCR3310 V2 00 00"])

    def SCardConnect(self, hctx, name, share, proto):
        return (0, "HCARD", 0 if share == self.SCARD_SHARE_DIRECT else 1)

    def SCardControl(self, hcard, ioctl, inbuf):
        self.last_ioctl = ioctl
        return (self.control_hresult, self.control_response)

    def SCardTransmit(self, hcard, pci, cmd):
        return (0, [0x90, 0x00])

    def SCardDisconnect(self, hcard, disp):
        return 0

    def SCardReleaseContext(self, hctx):
        return 0


class TestSCR3310V2Models(unittest.TestCase):
    def test_parse_reader_info_extended_manual_sample(self) -> None:
        info = ReaderInfoExtended.from_bytes(MANUAL_INFO_EXTENDED_SAMPLE)
        self.assertEqual(info.major_version, 1)
        self.assertEqual(info.minor_version, 0)
        self.assertEqual(info.firmware_version, "1.00")
        self.assertEqual(info.supported_modes, 3)
        self.assertEqual(info.supported_protocols, SupportedProtocol.T0 | SupportedProtocol.T1)
        self.assertTrue(info.supports_t0)
        self.assertTrue(info.supports_t1)
        self.assertEqual(info.input_device, InputDeviceType.NONE)
        self.assertEqual(info.personality, 0)
        self.assertEqual(info.max_slots, 1)
        self.assertEqual(info.serial_length, 0x1C)
        self.assertEqual(info.serial_number, "53691301200062")

    def test_parse_reader_info_extended_short_buffer(self) -> None:
        with self.assertRaises(ResponseParseError):
            ReaderInfoExtended.from_bytes(b"\x01\x02\x03")


class TestSCR3310V2Commands(unittest.TestCase):
    def setUp(self) -> None:
        self.transport = MockTransport()
        self.reader = SCR3310V2Reader(transport=self.transport)
        self.reader.connect(direct=True)

    def test_discover_and_not_found(self) -> None:
        self.assertEqual(
            SCR3310V2Reader.discover_readers(transport=self.transport),
            ["Identiv SCR3310 V2 Smart Card Reader 0"],
        )
        empty = MockTransport(readers=["Other Reader 0"])
        r = SCR3310V2Reader(transport=empty)
        with self.assertRaises(ReaderNotFoundError):
            r.connect()

    def test_mode_get_set_and_context(self) -> None:
        self.transport.escape_responses[b"\x02"] = b"\x00"
        self.assertEqual(self.reader.get_mode(), ReaderMode.ISO)
        with self.reader.mode_context(ReaderMode.SYNCHRONOUS):
            pass
        self.assertEqual(
            self.transport.sent_escapes,
            [b"\x02", b"\x02", b"\x01\x02", b"\x01\x00"],
        )
        with self.assertRaises(ValidationError):
            self.reader.set_mode(0x09)

    def test_power_up_settings_manual_example(self) -> None:
        # Manual page 24: DataIn=04 FE, DataOut=01 0A 07
        self.transport.escape_responses[b"\x04\xFE"] = b"\x01\x0A\x07"
        settings = self.reader.get_power_up_settings()
        self.assertEqual(settings.sequence, PowerUpSequence.CLASS_A_FIRST)
        self.assertEqual(settings.retry_delay_ms, 10)
        self.assertEqual(settings.voltage_classes, VoltageClass.ALL)
        self.assertTrue(settings.class_a_enabled and settings.class_b_enabled and settings.class_c_enabled)

        self.reader.set_power_up_sequence(PowerUpSequence.CLASS_C_FIRST)
        self.reader.set_power_up_retry_delay_ms(25)
        self.reader.set_voltage_classes(VoltageClass.CLASS_A_5V | VoltageClass.CLASS_B_3V)
        self.assertEqual(
            self.transport.sent_escapes[-3:],
            [b"\x04\x00", b"\x04\x08\x19", b"\x04\x09\x03"],
        )
        with self.assertRaises(ValidationError):
            self.reader.set_voltage_classes(VoltageClass.NONE)

    def test_emv_commands(self) -> None:
        self.reader.emv_loopback()
        self.reader.emv_single_mode()
        self.assertEqual(self.transport.sent_escapes, [b"\x05", b"\x06"])

    def test_escape_apdu_and_raw_exchange(self) -> None:
        self.transport.escape_responses[b"\x08\x00\xA4\x04\x00\x00"] = b"\x6F\x02\x90\x00"
        resp = self.reader.escape_apdu_transfer(b"\x00\xA4\x04\x00\x00", check_status=True)
        self.assertEqual(resp.data, b"\x6F\x02")
        self.assertTrue(resp.is_success)

        self.transport.escape_responses[b"\x10\x03\x00\x04\x00\xAA\xBB\xCC"] = b"\x11\x22\x33\x44"
        raw = self.reader.exchange_raw(b"\xAA\xBB\xCC", expected_length=4)
        self.assertEqual(raw, b"\x11\x22\x33\x44")

        with self.assertRaises(ValidationError):
            self.reader.escape_apdu_transfer(b"\x00\xA4")

    def test_pps_and_atr_validation_inverted_bytes(self) -> None:
        self.reader.set_pps_enabled(True)
        self.reader.set_pps_enabled(False)
        self.reader.set_atr_validation_enabled(True)
        self.reader.set_atr_validation_enabled(False)
        self.assertEqual(
            self.transport.sent_escapes,
            [b"\x0F\x00", b"\x0F\x01", b"\x88\x00", b"\x88\x01"],
        )

    def test_ifd_type_and_info(self) -> None:
        self.transport.escape_responses[b"\x12"] = b"\x16\x51"
        self.assertEqual(self.reader.get_ifd_type(), USB_PID)
        self.transport.escape_responses[b"\x1E"] = MANUAL_INFO_EXTENDED_SAMPLE
        info = self.reader.get_info_extended()
        self.assertEqual(info.serial_number, "53691301200062")

    def test_led_override_restores_fw_control(self) -> None:
        self.transport.escape_responses[b"\xB2\xFF"] = b"\x00"  # FW control enabled
        with self.reader.led_override():
            self.reader.set_led(True)
            self.reader.set_led(False)
        self.assertEqual(
            self.transport.sent_escapes,
            [b"\xB2\xFF", b"\xB2\x01", b"\x19\x00\x01", b"\x19\x00\x00", b"\xB2\x00"],
        )

    def test_clock_etu_wait_guard_and_mcard_timeout(self) -> None:
        # Manual examples pages 30-34
        self.transport.escape_responses[b"\x1F\xFF"] = b"\x0A"
        self.transport.escape_responses[b"\x80\x00"] = b"\x00\x00\x01\x40"
        self.transport.escape_responses[b"\x80\x01\x00\x00\x01\x74"] = b"\x00\x00\x01\x74"
        self.transport.escape_responses[b"\x81\x00\x01"] = b"\x00\x00\x03\x5D"
        self.transport.escape_responses[b"\x81\x01\x00\x00\x00\x00\x20"] = b"\x00\x00\x00\x20"
        self.transport.escape_responses[b"\x82\x00\x01"] = b"\x00\x00\x00\x18"
        self.transport.escape_responses[b"\x82\x01\x00\x00\x00\x00\x0C"] = b"\x00\x00\x00\x0C"
        self.transport.escape_responses[b"\x85\x00"] = b"\x00"

        self.assertEqual(self.reader.get_clock_divisor(), ClockDivisor.DIV_10)
        self.assertEqual(self.reader.get_clock_frequency_mhz(), 4.8)
        self.reader.set_clock_divisor(ClockDivisor.DIV_6)

        self.assertEqual(self.reader.get_etu(), 0x0140)
        self.assertEqual(self.reader.set_etu(372), 372)

        self.assertEqual(self.reader.get_wait_time(WaitTimeType.BWT), 0x035D)
        self.assertEqual(self.reader.set_wait_time(WaitTimeType.CWT, 32), 32)

        self.assertEqual(self.reader.get_guard_time(GuardTimeType.BGT), 0x18)
        self.assertEqual(self.reader.set_guard_time(GuardTimeType.CGT, 12), 12)

        self.assertEqual(self.reader.get_mcard_write_timeout_ms(), 0)
        self.reader.set_mcard_write_timeout_ms(15)

        with self.assertRaises(ValidationError):
            self.reader.set_clock_divisor(9)  # Not in valid table

    def test_standard_apdu_and_card_status_error(self) -> None:
        self.reader.reconnect(direct=False)
        resp = self.reader.transmit_apdu(b"\x00\xB0\x00\x00\x02", check_status=True)
        self.assertEqual(resp.data, b"\xDE\xAD")
        self.transport.apdu_response = bytes([0x6A, 0x81])
        with self.assertRaises(CardStatusError):
            self.reader.transmit_apdu(b"\x00\xB0\x00\x00\x02", check_status=True)

    def test_get_diagnostics(self) -> None:
        self.transport.escape_responses[b"\x1E"] = MANUAL_INFO_EXTENDED_SAMPLE
        self.transport.escape_responses[b"\x12"] = b"\x16\x51"
        self.transport.escape_responses[b"\x04\xFE"] = b"\x01\x0A\x07"
        self.transport.escape_responses[b"\x02"] = b"\x00"
        self.transport.escape_responses[b"\xB2\xFF"] = b"\x00"
        self.transport.escape_responses[b"\x1F\xFF"] = b"\x0A"
        self.transport.escape_responses[b"\x80\x00"] = b"\x00\x00\x01\x40"
        self.transport.escape_responses[b"\x81\x00\x00"] = b"\x00\x00\x00\x0D"
        self.transport.escape_responses[b"\x81\x00\x01"] = b"\x00\x00\x03\x5D"
        self.transport.escape_responses[b"\x82\x00\x00"] = b"\x00\x00\x00\x0C"
        self.transport.escape_responses[b"\x82\x00\x01"] = b"\x00\x00\x00\x18"
        self.transport.escape_responses[b"\x85\x00"] = b"\x00"
        diag = self.reader.get_diagnostics()
        self.assertTrue(diag["pid_matches_scr3310v2"])
        self.assertEqual(diag["serial_number"], "53691301200062")
        self.assertEqual(diag["clock_frequency_mhz"], 4.8)



    def test_bool_and_invalid_wait_guard_validation(self) -> None:
        with self.assertRaises(ValidationError):
            self.reader.set_mode(True)
        with self.assertRaises(ValidationError):
            self.reader.set_power_up_sequence(False)
        with self.assertRaises(ValidationError):
            self.reader.set_voltage_classes(True)
        with self.assertRaises(ValidationError):
            self.reader.get_wait_time(99)
        with self.assertRaises(ValidationError):
            self.reader.set_wait_time(True, 10)
        with self.assertRaises(ValidationError):
            self.reader.get_guard_time(99)
        with self.assertRaises(ValidationError):
            self.reader.set_guard_time(False, 10)


class TestPCSCTransportPlatformLogic(unittest.TestCase):
    def test_windows_vs_linux_ioctl(self) -> None:
        fake = FakeScard()
        t = PCSCTransport(scard_module=fake)
        t.connect("Identiv SCR3310 V2 00 00", direct=True)

        with patch.object(platform, "system", return_value="Windows"):
            t.control_escape(b"\x12", command_code=EscapeCommand.READER_GET_IFDTYPE)
            self.assertEqual(fake.last_ioctl, 0x42000000 + 3500)

        with patch.object(platform, "system", return_value="Linux"):
            t.control_escape(b"\x12", command_code=EscapeCommand.READER_GET_IFDTYPE)
            self.assertEqual(fake.last_ioctl, 0x42000000 + 1)

    def test_escape_disabled_error_hint(self) -> None:
        fake = FakeScard()
        fake.control_hresult = 0x80100022  # SCARD_E_UNSUPPORTED_FEATURE
        t = PCSCTransport(scard_module=fake)
        t.connect("Identiv SCR3310 V2 00 00", direct=True)
        with self.assertRaises(EscapeDisabledError) as ctx:
            t.control_escape(b"\x12", command_code=0x12)
        self.assertIn("Escape", str(ctx.exception))

    def test_transmit_requires_card_protocol(self) -> None:
        fake = FakeScard()
        t = PCSCTransport(scard_module=fake)
        t.connect("Identiv SCR3310 V2 00 00", direct=True)
        with self.assertRaises(ProtocolError):
            t.transmit(b"\x00\xA4\x04\x00\x00")



    def test_none_control_response_and_disconnect_clears_name(self) -> None:
        fake = FakeScard()
        fake.control_response = None  # type: ignore
        t = PCSCTransport(scard_module=fake)
        t.connect("Identiv SCR3310 V2 00 00", direct=True)
        self.assertEqual(t.control_escape(b"\x01\x00", command_code=0x01), b"")
        t.disconnect()
        self.assertIsNone(t.reader_name)


if __name__ == "__main__":
    unittest.main()
