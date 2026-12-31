"""scr3310v2 — Full Python library for the Identiv SCR3310 V2 smart card reader."""

from .extended_atr_constants import (
    PART_NUMBER,
    STATUS_WORDS,
    SUPPORTED_MEMORY_CARDS,
    USB_PID,
    USB_VID,
    CCIDErrorCode,
    ClockDivisor,
    EscapeCommand,
    GuardTimeType,
    InputDeviceType,
    PowerUpSequence,
    ReaderMode,
    SupportedProtocol,
    VoltageClass,
    WaitTimeType,
)
from .extended_atr_exceptions import (
    CardStatusError,
    DependencyError,
    EscapeCommandError,
    EscapeDisabledError,
    ProtocolError,
    ReaderConnectionError,
    ReaderNotFoundError,
    ResponseParseError,
    SCR3310Error,
    ValidationError,
)
from .extended_atr_models import APDUResponse, PowerUpSettings, ReaderInfoExtended
from .extended_atr_reader import SCR3310V2Reader
from .extended_atr_transport import PCSCTransport, get_escape_disabled_hint

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "SCR3310V2Reader",
    "PCSCTransport",
    "get_escape_disabled_hint",
    # Models
    "ReaderInfoExtended",
    "PowerUpSettings",
    "APDUResponse",
    # Constants & Enums
    "USB_VID",
    "USB_PID",
    "PART_NUMBER",
    "EscapeCommand",
    "ReaderMode",
    "PowerUpSequence",
    "VoltageClass",
    "ClockDivisor",
    "WaitTimeType",
    "GuardTimeType",
    "SupportedProtocol",
    "InputDeviceType",
    "CCIDErrorCode",
    "STATUS_WORDS",
    "SUPPORTED_MEMORY_CARDS",
    # Exceptions
    "SCR3310Error",
    "DependencyError",
    "ReaderNotFoundError",
    "ReaderConnectionError",
    "EscapeCommandError",
    "EscapeDisabledError",
    "ProtocolError",
    "ResponseParseError",
    "ValidationError",
    "CardStatusError",
]
