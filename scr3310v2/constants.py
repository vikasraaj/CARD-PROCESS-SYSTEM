"""Constants, enums, and hardware definitions for Identiv SCR3310 V2.

Grounded in:
  Reference Manual for SCR3310 V2 Contact Desktop Reader
  Document Version 1.1 (Last Revised: 2018-07-19), Part #: 905331
  Hardware 3.1 / Firmware 6.01
"""

from __future__ import annotations

from enum import IntEnum, IntFlag
from typing import Dict, Final, Tuple

# USB Device Identification (Section 4.2.3.2 & Section 6.1.2.9)
# NOTE: Manual page 20 contains a typo ("PID_5816") in the Windows registry path.
# The actual USB PID reported by the hardware and Section 4.2.3.2 / 6.1.2.9 is 0x5116.
USB_VID: Final[int] = 0x04E6
USB_PID: Final[int] = 0x5116
PART_NUMBER: Final[str] = "905331"
DEFAULT_READER_PREFIXES: Final[Tuple[str, ...]] = (
    "Identiv SCR3310 V2",
    "Identiv SCR3310v2",
    "SCM Microsystems Inc. SCR3310",
    "SCR3310",
)

# PC/SC Escape IOCTL control function numbers (before SCARD_CTL_CODE wrapping)
IOCTL_CCID_ESCAPE_CODE_WINDOWS: Final[int] = 3500  # 0x0DAC (Microsoft CCID inbox driver)
IOCTL_CCID_ESCAPE_CODE_PCSC_LITE: Final[int] = 1   # libccid on Linux / macOS

# Expected length of READER_GET_INFO_EXTENDED response (Section 6.1.2.12)
READER_INFO_EXTENDED_SIZE: Final[int] = 38


class EscapeCommand(IntEnum):
    """SCR3310 V2 Escape command codes (Section 6.1.2)."""

    CONTACT_SETMODE = 0x01
    CONTACT_GETMODE = 0x02
    CONTACT_GET_SET_POWERUPSEQUENCE = 0x04
    CONTACT_EMV_LOOPBACK = 0x05
    CONTACT_EMV_SINGLEMODE = 0x06
    CONTACT_APDU_TRANSFER = 0x08
    CONTACT_CONTROL_PPS = 0x0F
    CONTACT_EXCHANGE_RAW = 0x10
    READER_GET_IFDTYPE = 0x12
    READER_LED_CONTROL = 0x19
    READER_GET_INFO_EXTENDED = 0x1E
    CONTACT_GET_SET_CLK_FREQUENCY = 0x1F
    READER_CONTROL_XFER_MODE = 0x70  # Listed in table p.21; payload undocumented in manual
    CONTACT_GET_SET_ETU = 0x80
    CONTACT_GET_SET_WAITTIME = 0x81
    CONTACT_GET_SET_GUARDTIME = 0x82
    CONTACT_GET_SET_MCARD_TIMEOUT = 0x85
    CONTACT_CONTROL_ATR_VALIDATION = 0x88
    READER_LED_CONTROL_BY_FW = 0xB2


class ReaderMode(IntEnum):
    """Operating modes for CONTACT_SETMODE / CONTACT_GETMODE (Section 6.1.2.1-2)."""

    ISO = 0x00          # ISO/IEC 7816 mode (default on power-up)
    EMV = 0x01          # EMV 4.2 test mode
    SYNCHRONOUS = 0x02  # Synchronous memory card mode (MCard)


class PowerUpSubCommand(IntEnum):
    """Sub-commands for CONTACT_GET_SET_POWERUPSEQUENCE (Section 6.1.2.3)."""

    START_CLASS_C = 0x00   # 1.8V -> 3V -> 5V
    START_CLASS_A = 0x01   # 5V -> 3V -> 1.8V
    SET_RETRY_DELAY = 0x08
    SET_VOLTAGE_MASK = 0x09
    GET_ALL = 0xFE
    GET_SEQUENCE = 0xFF


class PowerUpSequence(IntEnum):
    """Voltage activation order (Section 6.1.2.3)."""

    CLASS_C_FIRST = 0x00  # 1.8V -> 3V -> 5V
    CLASS_A_FIRST = 0x01  # 5V -> 3V -> 1.8V (default)


class VoltageClass(IntFlag):
    """Bitmask flags for enabling/disabling ISO/IEC 7816 voltage classes."""

    NONE = 0x00
    CLASS_A_5V = 0x01   # Bit 0: 5V
    CLASS_B_3V = 0x02   # Bit 1: 3V
    CLASS_C_1V8 = 0x04  # Bit 2: 1.8V
    ALL = CLASS_A_5V | CLASS_B_3V | CLASS_C_1V8


class ClockDivisor(IntEnum):
    """Smart card SCCLK divisor values (Section 6.1.2.13).

    Reader controller clock is 48 MHz.
    Default divisor is DIV_10 (4.8 MHz).
    """

    DIV_12 = 12  # 4.0 MHz
    DIV_10 = 10  # 4.8 MHz (default)
    DIV_8 = 8    # 6.0 MHz
    DIV_7 = 7    # 6.8 MHz (~6.86 MHz nominal 48/7)
    DIV_6 = 6    # 8.0 MHz
    DIV_5 = 5    # 9.6 MHz
    DIV_4 = 4    # 12.0 MHz
    DIV_3 = 3    # 16.0 MHz

    @property
    def frequency_mhz(self) -> float:
        """Return the nominal smart card clock frequency in MHz per manual table."""
        return CLOCK_DIVISOR_TO_MHZ[self]


CLOCK_DIVISOR_TO_MHZ: Final[Dict[ClockDivisor, float]] = {
    ClockDivisor.DIV_12: 4.0,
    ClockDivisor.DIV_10: 4.8,
    ClockDivisor.DIV_8: 6.0,
    ClockDivisor.DIV_7: 6.8,
    ClockDivisor.DIV_6: 8.0,
    ClockDivisor.DIV_5: 9.6,
    ClockDivisor.DIV_4: 12.0,
    ClockDivisor.DIV_3: 16.0,
}


class WaitTimeType(IntEnum):
    """Identifier for CONTACT_GET_SET_WAITTIME (Section 6.1.2.15)."""

    CWT = 0x00  # Character Waiting Time (units: ETU)
    BWT = 0x01  # Block Waiting Time (units: 1.25 ms)


class GuardTimeType(IntEnum):
    """Identifier for CONTACT_GET_SET_GUARDTIME (Section 6.1.2.16)."""

    CGT = 0x00  # Character Guard Time (units: ETU)
    BGT = 0x01  # Block Guard Time (units: ETU)


class SupportedProtocol(IntFlag):
    """Bit flags for wSupportedProtocols in READER_GET_INFO_EXTENDED."""

    NONE = 0x0000
    T0 = 0x0001
    T1 = 0x0002


class InputDeviceType(IntEnum):
    """Values for winputDevice in READER_GET_INFO_EXTENDED."""

    NONE = 0x00
    KEYPAD = 0x01
    BIOMETRIC = 0x02


class CCIDErrorCode(IntEnum):
    """CCID error codes documented in Section 5.6.1.3 (standard CCID Rev 1.10 values)."""

    CMD_ABORTED = 0xFF
    ICC_MUTE = 0xFE
    XFR_PARITY_ERROR = 0xFD
    BAD_ATR_TS = 0xF8
    BAD_ATR_TCK = 0xF7
    ICC_PROTOCOL_NOT_SUPPORTED = 0xF6
    HW_ERROR = 0xFB
    CMD_NOT_SUPPORTED = 0x00  # Reported via bError depending on CCID message context


# Annex A Status Words table (Page 36)
STATUS_WORDS: Final[Dict[Tuple[int, int], str]] = {
    (0x90, 0x00): "NO ERROR",
    (0x67, 0x00): "LENGTH INCORRECT",
    (0x6D, 0x00): "INVALID INSTRUCTION BYTE",
    (0x6E, 0x00): "CLASS NOT SUPPORTED",
    (0x6F, 0x00): "UNKNOWN COMMAND",
    (0x63, 0x00): "NO INFORMATION GIVEN",
    (0x65, 0x81): "MEMORY FAILURE",
    (0x68, 0x00): "CLASS BYTE INCORRECT",
    (0x6A, 0x81): "FUNCTION NOT SUPPORTED",
    (0x6B, 0x00): "WRONG PARAMETER P1-P2",
}

# Synchronous memory cards supported via Identiv MCard API / Synchronous mode (Section 5.5)
SUPPORTED_MEMORY_CARDS: Final[Tuple[str, ...]] = (
    "SLE4404",
    "SLE4428",
    "SLE4432",
    "SLE4436",
    "SLE6636",
    "SLE4442",
    "SLE5532",
    "SLE5536",
    "SLE5542",
    "AT24C01ASC",
    "AT24C02SC",
    "AT24C04SC",
    "AT24C08SC",
    "AT24C16SC",
    "AT24C32SC",
    "AT24C64SC",
    "AT24C128SC",
    "AT24C256SC",
    "AT24C512SC",
    "AT88SC153",
    "AT88SC1608",
    "ST14C02",
)
