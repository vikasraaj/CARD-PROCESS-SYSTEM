"""Reliable full-feature Python client for the Keyence KV Host Link protocol.

Example::

    from keyence_kv import KVClient

    with KVClient("192.168.0.10") as plc:
        print(plc.get_model(), plc.get_mode())
        plc.write("DM100.S", -250)
        print(plc.read("DM100.S"))
"""

from __future__ import annotations

from .client import (
    CPUError,
    DEFAULT_PORT,
    Diagnostics,
    KVClient,
    MODEL_NAMES,
    TimerCounterState,
)
from .devices import (
    DEVICE_TYPES,
    FORMATS,
    Device,
    DeviceType,
    encode_numeric,
    parse_device,
)
from .errors import (
    CPU_ERROR_CODES,
    KVCommandError,
    KVConnectionError,
    KVDeviceError,
    KVError,
    KVExpansionError,
    KVNoCommentError,
    KVPLCError,
    KVProgramError,
    KVProtocolError,
    KVTimeoutError,
    KVUnitError,
    KVValidationError,
    KVWriteDisabledError,
    PLC_ERRORS,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "KVClient",
    "DEFAULT_PORT",
    "MODEL_NAMES",
    "CPUError",
    "TimerCounterState",
    "Diagnostics",
    "Device",
    "DeviceType",
    "DEVICE_TYPES",
    "FORMATS",
    "parse_device",
    "encode_numeric",
    "KVError",
    "KVConnectionError",
    "KVTimeoutError",
    "KVProtocolError",
    "KVValidationError",
    "KVPLCError",
    "KVDeviceError",
    "KVCommandError",
    "KVProgramError",
    "KVWriteDisabledError",
    "KVUnitError",
    "KVNoCommentError",
    "KVExpansionError",
    "PLC_ERRORS",
    "CPU_ERROR_CODES",
]
