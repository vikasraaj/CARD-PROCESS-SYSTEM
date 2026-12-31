"""Thread-safe, auto-reconnecting client for the Keyence KV Host Link protocol.

Supports TCP/IP and UDP/IP, all commands in the KV-X500/X300 Host Link
specification, strict ASCII framing, automatic retries for transient network
faults, and typed exceptions for protocol errors E0-E7 and CPU errors.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, List, Optional, Sequence, Union

from .kv_devices import (
    INTEGER_FORMATS,
    WIDE_FORMATS,
    Device,
    Value,
    decode_tokens,
    decode_value,
    encode_numeric,
    encode_tokens,
    encode_value,
    format_mac,
    parse_device,
    parse_number,
    validate_count,
)
from .kv_errors import (
    KVConnectionError,
    KVPLCError,
    KVProtocolError,
    KVValidationError,
    PLC_ERRORS,
    cpu_error_description,
)
from .kv_transport import SocketTransport

__all__ = [
    "KVClient",
    "DEFAULT_PORT",
    "MODEL_NAMES",
    "CPUError",
    "TimerCounterState",
    "Diagnostics",
]

DEFAULT_PORT = 8501

MODEL_NAMES = {
    63: "KV-X550",
    62: "KV-X500",
    61: "KV-X530",
    60: "KV-X520",
    59: "KV-X310",
}

FORCE_SINGLE_DEVICES = frozenset({"R", "B", "MR", "LR", "CR", "T", "C"})
FORCE_MULTI_DEVICES = frozenset({"R", "B", "MR", "LR", "CR"})
BIT_MONITOR_DEVICES = frozenset({"R", "B", "MR", "LR", "CR", "T", "C"})
WORD_MONITOR_DEVICES = frozenset(
    {
        "R", "B", "MR", "LR", "CR", "DM", "EM", "FM", "ZF", "W", "TM", "Z",
        "TC", "TS", "CC", "CS", "CM",
    }
)
COMMENT_DEVICES = frozenset(
    {"R", "B", "MR", "LR", "CR", "DM", "EM", "FM", "ZF", "W", "TM", "Z", "T", "C", "CM"}
)
MONITOR_MAX_DEVICES = 120
MAX_UNIT_NUMBER = 48
MAX_FORCE_COUNT = 16


def _split_tc(response: str) -> List[str]:
    """Split a timer/counter reply.  Real KV PLCs use commas ("0,00005,00005");
    the specification shows spaces.  Accept both."""
    return response.replace(",", " ").split()


def _expect_count(tokens: List[str], expected: int, label: str, response: str) -> List[str]:
    if len(tokens) != expected:
        noun = "field" if expected == 1 else "fields"
        raise KVProtocolError(
            f"Expected {expected} {noun} for {label}, got {len(tokens)}: {response!r}"
        )
    return tokens


def _as_values(values: Iterable[Value]) -> List[Value]:
    if isinstance(values, (str, bytes, bytearray)):
        raise KVValidationError("values must be a sequence of numbers or booleans")
    items = list(values)
    if not items:
        raise KVValidationError("values must not be empty")
    return items


@dataclass(frozen=True)
class CPUError:
    """Result of the `?E` command."""

    code: int
    description: str

    @property
    def code_text(self) -> str:
        return f"{self.code:03d}"

    @property
    def is_error(self) -> bool:
        return self.code != 0


@dataclass(frozen=True)
class TimerCounterState:
    """Three-field state returned when reading T or C devices."""

    contact: bool
    current: int
    set_value: int


@dataclass(frozen=True)
class Diagnostics:
    """EtherNet/IP unit diagnostics read from the leading DM area."""

    send_count: int
    receive_count: int
    unit_error_code: int
    mac_port1: str
    mac_port2: str
    system_error: int


class KVClient:
    """Client for a Keyence KV series PLC using the Host Link protocol.

    The client is safe to share between threads: each request/response pair is
    serialized by a lock.  Connections are opened on demand and reopened
    automatically after a network failure.
    """

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        protocol: str = "tcp",
        timeout: float = 5.0,
        connect_timeout: Optional[float] = None,
        retries: int = 2,
        retry_delay: float = 0.1,
        retry_writes: bool = True,
        keepalive: bool = True,
        keepalive_idle: int = 60,
        keepalive_interval: int = 10,
        keepalive_count: int = 3,
        max_response_bytes: int = 65536,
        encoding: str = "ascii",
    ) -> None:
        if not isinstance(host, str) or not host.strip():
            raise KVValidationError("host must be a non-empty string")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise KVValidationError("port must be an integer in 1..65535")
        protocol = protocol.lower() if isinstance(protocol, str) else protocol
        if protocol not in ("tcp", "udp"):
            raise KVValidationError("protocol must be 'tcp' or 'udp'")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise KVValidationError("timeout must be a positive number of seconds")
        if connect_timeout is not None and (
            isinstance(connect_timeout, bool)
            or not isinstance(connect_timeout, (int, float))
            or connect_timeout <= 0
        ):
            raise KVValidationError("connect_timeout must be a positive number of seconds")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise KVValidationError("retries must be a non-negative integer")
        if isinstance(retry_delay, bool) or not isinstance(retry_delay, (int, float)) or retry_delay < 0:
            raise KVValidationError("retry_delay must be a non-negative number of seconds")
        if isinstance(max_response_bytes, bool) or not isinstance(max_response_bytes, int) or max_response_bytes < 16:
            raise KVValidationError("max_response_bytes must be an integer >= 16")

        self.host = host.strip()
        self.port = port
        self.protocol = protocol
        self.timeout = float(timeout)
        self.retries = retries
        self.retry_delay = float(retry_delay)
        self.retry_writes = bool(retry_writes)
        self._transport = SocketTransport(
            self.host,
            self.port,
            protocol=protocol,
            timeout=self.timeout,
            connect_timeout=connect_timeout,
            keepalive=keepalive,
            keepalive_idle=keepalive_idle,
            keepalive_interval=keepalive_interval,
            keepalive_count=keepalive_count,
            max_response_bytes=max_response_bytes,
            encoding=encoding,
        )
        self._lock = threading.RLock()
        self._bit_monitor: Optional[List[Device]] = None
        self._word_monitor: Optional[List[Device]] = None
        self._word_monitor_entries: List[tuple[Device, int, int]] = []

    # ------------------------------------------------------------------ lifecycle
    @property
    def connected(self) -> bool:
        return self._transport.connected

    def __repr__(self) -> str:
        state = "connected" if self.connected else "disconnected"
        return f"<KVClient {self.protocol}://{self.host}:{self.port} {state}>"

    def connect(self) -> None:
        """Open the connection now (commands also open it on demand)."""
        with self._lock:
            self._transport.connect()

    def close(self) -> None:
        """Close the connection.  Safe to call more than once."""
        with self._lock:
            self._transport.close()

    def __enter__(self) -> "KVClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # ------------------------------------------------------------------ low level
    def execute(
        self,
        command: str,
        *,
        retry_safe: bool = True,
        errors: str = "strict",
    ) -> str:
        """Send a raw Host Link command and return the reply line without CRLF.

        Protocol error replies (E0-E7) raise a KVPLCError subclass.
        """
        return self._run(command, retry_safe=retry_safe, errors=errors)

    def _run(self, command: str, *, retry_safe: bool = True, errors: str = "strict") -> str:
        if not isinstance(command, str) or not command.strip():
            raise KVValidationError("Command must be a non-empty string")
        cmd = command.strip()
        try:
            payload = (cmd + "\r").encode("ascii")
        except UnicodeEncodeError:
            raise KVValidationError(
                "Host Link commands must contain ASCII characters only"
            ) from None

        can_retry = retry_safe or self.retry_writes
        attempts = 1 + (self.retries if can_retry else 0)
        for attempt in range(attempts):
            try:
                with self._lock:
                    self._transport.connect()
                    line = self._transport.exchange(payload, errors=errors)
                break
            except KVConnectionError:
                if attempt + 1 >= attempts:
                    raise
                if self.retry_delay > 0:
                    time.sleep(self.retry_delay * (2 ** attempt))

        if line in PLC_ERRORS:
            raise PLC_ERRORS[line]()
        return line

    def _ok(self, command: str, *, retry_safe: bool = False) -> None:
        response = self._run(command, retry_safe=retry_safe)
        if response.strip() != "OK":
            raise KVProtocolError(f"Expected 'OK' reply to {command!r}, got {response!r}")

    # ------------------------------------------------------------------ CPU control
    def set_mode(self, mode: Union[int, str]) -> None:
        """Switch the CPU mode: 0 / 'PROGRAM' / 'PROG' or 1 / 'RUN'."""
        original = mode
        if isinstance(mode, str):
            modes = {"0": 0, "PROG": 0, "PROGRAM": 0, "1": 1, "RUN": 1}
            mode = modes.get(mode.strip().upper(), -1)
        if isinstance(mode, bool) or not isinstance(mode, int) or mode not in (0, 1):
            raise KVValidationError(f"Invalid mode {original!r}; use 0/'PROGRAM' or 1/'RUN'")
        self._ok(f"M{mode}", retry_safe=True)

    def set_run(self) -> None:
        """Switch the CPU to RUN mode (`M1`)."""
        self.set_mode(1)

    def set_program(self) -> None:
        """Switch the CPU to PROGRAM mode (`M0`)."""
        self.set_mode(0)

    def clear_cpu_error(self) -> None:
        """Clear recoverable CPU errors (`ER`)."""
        self._ok("ER", retry_safe=True)

    def get_cpu_error(self) -> CPUError:
        """Read the active CPU error code (`?E`)."""
        response = self._run("?E", retry_safe=True)
        if len(response) != 3 or not response.isdigit():
            raise KVProtocolError(f"Invalid CPU error reply from '?E': {response!r}")
        code = int(response)
        return CPUError(code=code, description=cpu_error_description(code))

    def get_cpu_error_code(self) -> int:
        """Read the active CPU error number only (`?E`), 0 when there is no error."""
        return self.get_cpu_error().code

    def get_model(self) -> str:
        """Read the PLC model name (`?K`), e.g. 'KV-X500'."""
        response = self._run("?K", retry_safe=True)
        if not response.isdigit():
            raise KVProtocolError(f"Invalid model reply from '?K': {response!r}")
        code = int(response)
        return MODEL_NAMES.get(code, f"Unknown ({code})")

    def get_mode(self) -> str:
        """Read the CPU mode (`?M`): 'RUN' or 'PROGRAM'."""
        response = self._run("?M", retry_safe=True)
        if response == "1":
            return "RUN"
        if response == "0":
            return "PROGRAM"
        raise KVProtocolError(f"Invalid mode reply from '?M': {response!r}")

    def set_clock(self, dt: Optional[datetime] = None) -> None:
        """Set the PLC real-time clock (`WRT`).  Defaults to the PC's local time."""
        when = datetime.now() if dt is None else dt
        if not isinstance(when, datetime):
            raise KVValidationError("dt must be a datetime instance or None")
        if not 2000 <= when.year <= 2099:
            raise KVValidationError("The PLC clock accepts years 2000..2099 only")
        weekday = (when.weekday() + 1) % 7  # protocol: 0 = Sunday, 1 = Monday, ... 6 = Saturday
        command = (
            f"WRT {when.year - 2000:02d} {when.month:02d} {when.day:02d} "
            f"{when.hour:02d} {when.minute:02d} {when.second:02d} {weekday}"
        )
        self._ok(command, retry_safe=True)

    # ------------------------------------------------------------------ bit force
    def set_bit(self, device: str, state: bool) -> None:
        """Force one bit device ON (`ST`) or OFF (`RS`)."""
        dev = parse_device(device)
        if dev.fmt is not None:
            raise KVValidationError("ST/RS does not accept a format suffix")
        if dev.dtype.name not in FORCE_SINGLE_DEVICES:
            raise KVValidationError(
                f"{dev.dtype.name} cannot be used with ST/RS; allowed: "
                + ", ".join(sorted(FORCE_SINGLE_DEVICES))
            )
        command = "ST" if state else "RS"
        self._ok(f"{command} {dev.name}")

    def set_bits(self, device: str, count: int, state: bool) -> None:
        """Force 1..16 consecutive bit devices ON (`STS`) or OFF (`RSS`)."""
        dev = parse_device(device)
        if dev.fmt is not None:
            raise KVValidationError("STS/RSS does not accept a format suffix")
        if dev.dtype.name not in FORCE_MULTI_DEVICES:
            raise KVValidationError(
                f"{dev.dtype.name} cannot be used with STS/RSS; allowed: "
                + ", ".join(sorted(FORCE_MULTI_DEVICES))
            )
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_FORCE_COUNT:
            raise KVValidationError(f"count must be an integer in 1..{MAX_FORCE_COUNT}")
        command = "STS" if state else "RSS"
        self._ok(f"{command} {dev.name} {count}")

    # ------------------------------------------------------------------ data read/write
    def read(self, device: str) -> Union[bool, int, float, TimerCounterState]:
        """Read one device (`RD`, or `RDS` for a 64-bit float).

        Returns a bool for bit devices, an int for integer word devices, a
        float for ``.F``/``.DF`` float devices, and a TimerCounterState for
        T/C devices.  Float formats travel over Host Link as raw signed
        32-bit ``.L`` bit patterns: one field for ``.F``, two consecutive
        fields for ``.DF``.
        """
        dev = parse_device(device)
        if dev.is_float:
            count = dev.wire_longs
            wire = dev.wire_command_text()
            if count == 1:
                response = self._run(f"RD {wire}", retry_safe=True)
            else:
                response = self._run(f"RDS {wire} {count}", retry_safe=True)
            tokens = _expect_count(response.split(), count, dev.name, response)
            return decode_tokens(dev, tokens)
        response = self._run(f"RD {dev.command_text()}", retry_safe=True)
        if dev.dtype.tc_struct:
            tokens = _expect_count(_split_tc(response), 3, dev.name, response)
            return self._parse_tc(dev, tokens[0], tokens[1], tokens[2])
        tokens = _expect_count(response.split(), 1, dev.name, response)
        return decode_value(dev, tokens[0])

    def read_many(self, device: str, count: int) -> List[Union[bool, int, float, TimerCounterState]]:
        """Read ``count`` consecutive devices (`RDS`).

        Consecutive ``.F`` devices consume one 32-bit field each; consecutive
        ``.DF`` devices consume two fields each (low 32 bits, high 32 bits).
        """
        dev = parse_device(device)
        validate_count(dev, count)
        if dev.is_float:
            fields = count * dev.wire_longs
            response = self._run(
                f"RDS {dev.wire_command_text()} {fields}", retry_safe=True
            )
            tokens = _expect_count(response.split(), fields, dev.name, response)
            step = dev.wire_longs
            return [
                decode_tokens(dev, tokens[i : i + step])
                for i in range(0, len(tokens), step)
            ]
        response = self._run(f"RDS {dev.command_text()} {count}", retry_safe=True)
        if dev.dtype.tc_struct:
            tokens = _expect_count(_split_tc(response), count * 3, f"{count} x {dev.name}", response)
            return [
                self._parse_tc(dev, tokens[i], tokens[i + 1], tokens[i + 2])
                for i in range(0, len(tokens), 3)
            ]
        tokens = _expect_count(response.split(), count, dev.name, response)
        return [decode_value(dev, token) for token in tokens]

    def write(self, device: str, value: Value) -> None:
        """Write one value to a device (`WR`, or `WRS` for a 64-bit float).

        ``.F`` is written as one signed 32-bit ``.L`` value; ``.DF`` is
        written as two consecutive signed 32-bit ``.L`` values (low bits
        first) through a single ``WRS`` request.
        """
        dev = parse_device(device)
        if dev.is_float:
            tokens = encode_tokens(dev, value)
            wire = dev.wire_command_text()
            if len(tokens) == 1:
                self._ok(f"WR {wire} {tokens[0]}")
            else:
                self._ok(f"WRS {wire} {len(tokens)} " + " ".join(tokens))
            return
        encoded = encode_value(dev, value)
        self._ok(f"WR {dev.command_text()} {encoded}")

    def write_many(self, device: str, values: Iterable[Value]) -> None:
        """Write consecutive values to consecutive devices (`WRS`).

        Float values are packed as raw signed 32-bit ``.L`` fields (one per
        ``.F``, two per ``.DF``) in a single request.
        """
        dev = parse_device(device)
        items = _as_values(values)
        validate_count(dev, len(items))
        if dev.is_float:
            tokens: List[str] = []
            for item in items:
                tokens.extend(encode_tokens(dev, item))
            self._ok(
                f"WRS {dev.wire_command_text()} {len(tokens)} " + " ".join(tokens)
            )
            return
        encoded = [encode_value(dev, item) for item in items]
        self._ok(f"WRS {dev.command_text()} {len(items)} " + " ".join(encoded))

    def _parse_tc(self, dev: Device, contact: str, current: str, set_value: str) -> TimerCounterState:
        if contact == "1":
            contact_on = True
        elif contact == "0":
            contact_on = False
        else:
            raise KVProtocolError(f"Invalid contact value {contact!r} for {dev.name}")
        return TimerCounterState(
            contact=contact_on,
            current=parse_number(current, dev.effective_fmt),
            set_value=parse_number(set_value, dev.effective_fmt),
        )

    # ------------------------------------------------------------------ monitor tables
    def register_bit_monitor(self, devices: Sequence[str]) -> None:
        """Register up to 120 bit devices for batch monitoring (`MBS`)."""
        devs = self._parse_monitor_devices(devices, BIT_MONITOR_DEVICES, "bit", allow_format=False)
        self._ok("MBS " + " ".join(dev.name for dev in devs))
        self._bit_monitor = devs

    def read_bit_monitor(self) -> List[bool]:
        """Read all devices registered with :meth:`register_bit_monitor` (`MBR`)."""
        devs = self._bit_monitor
        if not devs:
            raise KVValidationError(
                "No bit monitor table is registered; call register_bit_monitor() first"
            )
        response = self._run("MBR", retry_safe=True)
        tokens = _expect_count(response.split(), len(devs), "monitored bits", response)
        result = []
        for token in tokens:
            if token == "1":
                result.append(True)
            elif token == "0":
                result.append(False)
            else:
                raise KVProtocolError(f"Invalid monitored bit value {token!r} in PLC response")
        return result

    def register_word_monitor(self, devices: Sequence[str]) -> None:
        """Register up to 120 word devices for batch monitoring (`MWS`).

        Float devices are registered through the raw ``.L`` wire format
        (``.F`` uses one slot, ``.DF`` uses two consecutive slots) and are
        decoded back into floats by :meth:`read_word_monitor`.
        """
        devs = self._parse_monitor_devices(devices, WORD_MONITOR_DEVICES, "word", allow_format=True)
        for dev in devs:
            if dev.is_bit:
                offset = dev.bit_offset
                if offset not in (0, None):
                    raise KVValidationError(
                        f"Bit device {dev.name} in a word monitor must start at bit 0 of a channel"
                    )
        wire_devs: List[Device] = []
        entries: List[tuple[Device, int, int]] = []
        for dev in devs:
            start = len(wire_devs)
            if dev.is_float:
                for index in range(dev.wire_longs):
                    base = dev.address + index * 2
                    text = format(base, "X") if dev.dtype.addr_base == 16 else str(base)
                    wire_devs.append(parse_device(f"{dev.dtype.name}{text}.L"))
            else:
                wire_devs.append(dev)
            entries.append((dev, start, len(wire_devs) - start))
        if len(wire_devs) > MONITOR_MAX_DEVICES:
            raise KVValidationError(
                f"The word monitor list expands to {len(wire_devs)} 32-bit slots; "
                f"at most {MONITOR_MAX_DEVICES} are allowed"
            )
        self._ok("MWS " + " ".join(dev.wire_command_text() for dev in wire_devs))
        self._word_monitor = wire_devs
        self._word_monitor_entries = entries

    def read_word_monitor(self) -> List[Union[int, float]]:
        """Read all devices registered with :meth:`register_word_monitor` (`MWR`)."""
        wire_devs = self._word_monitor
        if not wire_devs:
            raise KVValidationError(
                "No word monitor table is registered; call register_word_monitor() first"
            )
        response = self._run("MWR", retry_safe=True)
        tokens = _expect_count(response.split(), len(wire_devs), "monitored values", response)
        result: List[Union[int, float]] = []
        for source, start, length in self._word_monitor_entries:
            if source.is_float:
                result.append(decode_tokens(source, tokens[start : start + length]))
            elif source.is_bit and source.fmt is None:
                # Bit devices without a suffix are read by 16-bit channel in MWS.
                result.append(parse_number(tokens[start], None))
            else:
                result.append(int(decode_value(source, tokens[start])))
        return result

    @staticmethod
    def _parse_monitor_devices(
        devices: Sequence[str],
        allowed: frozenset,
        label: str,
        *,
        allow_format: bool,
    ) -> List[Device]:
        if isinstance(devices, str):
            raise KVValidationError("devices must be a sequence of device strings, not one string")
        items = list(devices)
        if not items:
            raise KVValidationError(f"The {label} monitor list must not be empty")
        if len(items) > MONITOR_MAX_DEVICES:
            raise KVValidationError(
                f"The {label} monitor list supports at most {MONITOR_MAX_DEVICES} devices"
            )
        parsed: List[Device] = []
        for item in items:
            dev = parse_device(item)
            if dev.dtype.name not in allowed:
                raise KVValidationError(
                    f"{dev.dtype.name} is not allowed in the {label} monitor table"
                )
            if dev.fmt is not None and not allow_format:
                raise KVValidationError(
                    f"Format suffix '.{dev.fmt}' is not allowed in the {label} monitor table"
                )
            parsed.append(dev)
        return parsed

    # ------------------------------------------------------------------ metadata / expansion
    def read_comment(self, device: str, *, strip: bool = True) -> str:
        """Read a device comment (`RDC`).

        Trailing pad spaces are removed when ``strip`` is True (the default).
        """
        dev = parse_device(device)
        if dev.fmt is not None:
            raise KVValidationError("RDC does not accept a format suffix")
        if dev.dtype.name not in COMMENT_DEVICES:
            raise KVValidationError(f"{dev.dtype.name} is not allowed with RDC")
        response = self._run(f"RDC {dev.name}", retry_safe=True, errors="replace")
        return response.rstrip(" ") if strip else response

    def read_unit_buffer(
        self,
        unit: int,
        address: int,
        count: int = 1,
        fmt: Optional[str] = None,
    ) -> List[int]:
        """Read consecutive unit buffer memory addresses (`URD`).

        Real KV PLCs return zeros (no error) for buffer addresses outside the
        unit's range.
        """
        command = self._unit_command("URD", unit, address, count, fmt, None)
        response = self._run(command, retry_safe=True)
        tokens = _expect_count(response.split(), count, command, response)
        return [parse_number(token, fmt) for token in tokens]

    def write_unit_buffer(
        self,
        unit: int,
        address: int,
        values: Iterable[Value],
        fmt: Optional[str] = None,
    ) -> None:
        """Write consecutive unit buffer memory addresses (`UWR`).

        Real KV PLCs answer OK and ignore writes to buffer addresses outside the
        unit's range; read the address back to confirm the write.
        """
        items = _as_values(values)
        command = self._unit_command("UWR", unit, address, len(items), fmt, items)
        self._ok(command, retry_safe=False)

    @staticmethod
    def _unit_command(
        verb: str,
        unit: int,
        address: int,
        count: int,
        fmt: Optional[str],
        values: Optional[List[Value]],
    ) -> str:
        if isinstance(unit, bool) or not isinstance(unit, int) or not 0 <= unit <= MAX_UNIT_NUMBER:
            raise KVValidationError(f"unit must be an integer in 0..{MAX_UNIT_NUMBER}")
        if isinstance(address, bool) or not isinstance(address, int) or not 0 <= address <= 0xFFFF:
            raise KVValidationError("address must be an integer in 0..65535")
        if fmt is not None and fmt not in INTEGER_FORMATS:
            raise KVValidationError(
                f"Invalid format {fmt!r} for unit buffer access; "
                "expected one of .U .S .D .L .H"
            )
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise KVValidationError("count must be at least 1")
        limit = 500 if fmt in WIDE_FORMATS else 1000
        if count > limit:
            raise KVValidationError(
                f"Count {count} exceeds the limit of {limit} for format "
                f"'{'.' + fmt if fmt else 'default'}'"
            )
        suffix = f".{fmt}" if fmt else ""
        if values is None:
            return f"{verb} {unit:02d} {address:04d}{suffix} {count}"
        encode_fmt = fmt or "U"
        encoded = [encode_numeric(value, encode_fmt) for value in values]
        return f"{verb} {unit:02d} {address:04d}{suffix} {count} " + " ".join(encoded)

    # ------------------------------------------------------------------ diagnostics
    def read_diagnostics(self, base_dm: int = 0) -> Diagnostics:
        """Read the EtherNet/IP unit diagnostic words starting at ``base_dm``."""
        if isinstance(base_dm, bool) or not isinstance(base_dm, int) or base_dm < 0 or base_dm + 20 > 65534:
            raise KVValidationError("base_dm must be an integer in 0..65514")
        words = self.read_many(f"DM{base_dm}.U", 21)
        values = [int(word) for word in words]
        return Diagnostics(
            send_count=values[0] | (values[1] << 16),
            receive_count=values[2] | (values[3] << 16),
            unit_error_code=values[12],
            mac_port1=format_mac(values[13:16]),
            mac_port2=format_mac(values[17:20]),
            system_error=values[20],
        )
