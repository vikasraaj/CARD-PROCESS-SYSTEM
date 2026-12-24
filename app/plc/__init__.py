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
    FLOAT_FORMATS,
    FORMATS,
    INTEGER_FORMATS,
    Device,
    DeviceType,
    decode_tokens,
    decode_value,
    encode_numeric,
    encode_tokens,
    encode_value,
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
from .floats import (
    FLOAT32_LONGS,
    FLOAT64_LONGS,
    decode_float32,
    decode_float64,
    encode_float32,
    encode_float64,
    format_float32,
    format_float64,
)

__version__ = "1.1.0"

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
    "INTEGER_FORMATS",
    "FLOAT_FORMATS",
    "parse_device",
    "encode_numeric",
    "encode_tokens",
    "encode_value",
    "decode_tokens",
    "decode_value",
    "FLOAT32_LONGS",
    "FLOAT64_LONGS",
    "encode_float32",
    "decode_float32",
    "encode_float64",
    "decode_float64",
    "format_float32",
    "format_float64",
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
