"""Exception types and PLC error code tables for the Keyence KV Host Link protocol."""

from __future__ import annotations

from typing import Union


class KVError(Exception):
    """Base class for every error raised by this library."""


class KVConnectionError(KVError):
    """The network connection failed, was closed by the PLC, or could not be opened."""


class KVTimeoutError(KVConnectionError, TimeoutError):
    """The PLC did not answer before the timeout expired."""


class KVProtocolError(KVError):
    """The PLC reply did not follow the Host Link protocol (bad framing or bad data)."""


class KVValidationError(KVError, ValueError):
    """The caller supplied an invalid device, format, value, count or argument."""


class KVPLCError(KVError):
    """The PLC rejected the command with a protocol error response (E0-E7)."""

    code = "E?"
    description = "PLC error"

    def __init__(self) -> None:
        super().__init__(f"[{self.code}] {self.description}")


class KVDeviceError(KVPLCError):
    code = "E0"
    description = (
        "Abnormal device number (out of range, or timer/counter not used in the PLC program)"
    )


class KVCommandError(KVPLCError):
    code = "E1"
    description = (
        "Abnormal command (syntax error, invalid command name or format, "
        "or monitor table not registered)"
    )


class KVProgramError(KVPLCError):
    code = "E2"
    description = "Program not registered, or the CPU RUN/PROG switch is in PROG"


class KVWriteDisabledError(KVPLCError):
    code = "E4"
    description = "Write disabled (write-protected device, or read-only set value)"


class KVUnitError(KVPLCError):
    code = "E5"
    description = "Unit error active (clear it with ER first)"


class KVNoCommentError(KVPLCError):
    code = "E6"
    description = "No comment registered, PLC busy, or online edit in progress"


class KVExpansionError(KVPLCError):
    code = "E7"
    description = "Expansion device error or unclassified Host Link error"


PLC_ERRORS = {
    "E0": KVDeviceError,
    "E1": KVCommandError,
    "E2": KVProgramError,
    "E4": KVWriteDisabledError,
    "E5": KVUnitError,
    "E6": KVNoCommentError,
    "E7": KVExpansionError,
}


# CPU system error codes returned by the `?E` command (3-digit code, 000 = no error).
CPU_ERROR_CODES = {
    0: "Normal (No error)",
    10: "SBN Exceeds Nesting Limit",
    11: "FOR-NEXT Exceeds Nesting Limit",
    15: "Failed To Convert",
    27: "Object Invalid",
    29: "Ladder Stack Error",
    30: "Scan Time Over",
    31: "Ladder Stack Overflow",
    40: "No Ladder Program",
    50: "Unit Info Checksum Error",
    51: "No Unit Info Set",
    52: "No Unit Connected",
    53: "Unit Timeout",
    54: "Number of Units Mismatch",
    55: "Unit Type Mismatch",
    56: "Expansion Bus Comm Error",
    57: "No End Unit",
    59: "Unit Version Error",
    63: "Power Restoring Needed",
    80: "Flash ROM Failure",
    83: "Battery Voltage Degradation",
    85: "Clock Data Lost",
    86: "RTC Failure",
    87: "Memory Card Failure",
    88: "Memory Card Removed",
    89: "Power OFF During Storage Access",
    90: "Waiting Storage Access",
    92: "Access Window Failure",
    95: "File Access Busy",
    102: "POWER OFF Error",
    103: "Shutdown Timeout",
    106: "Abnormal Reset",
    107: "System Error",
    108: "Convert Warning",
    109: "Power OFF During Backup",
    118: "Invalid Data",
    120: "Watchdog Timer",
    122: "System Error",
    125: "Error Buffer Overflow",
    127: "Auto Loading Failed",
    128: "Ladder Calc Error",
    129: "Unit Error",
    131: "FLASH ROM Format",
    132: "Invalid Ladder File",
    135: "Memory Card Cover Open",
    136: "Memory Card Locked",
    137: "Unsupported Memory Card Type",
    141: "CPU Memory Write Frequency Over",
    142: "CPU Memory Write Cycle Warning",
    143: "CPU Memory Write Cycle Over",
    144: "Output Overcurrent",
    250: "Startup Error",
    251: "Access Window Timeout Error",
}


def cpu_error_description(code: Union[int, str]) -> str:
    """Return the description for a CPU error code from `?E`."""
    try:
        number = int(code)
    except (TypeError, ValueError):
        return f"Unknown CPU error ({code})"
    return CPU_ERROR_CODES.get(number, f"Unknown CPU error ({number:03d})")
