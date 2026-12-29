"""Reliable, zero-dependency Python TCP client for RapidRadio RRHFOEM04-ETH readers.

Implements the RRHFOEM04 Communication Protocol v2.2 over TCP/IP with:
- Exact CRC-16 calculation verified against RapidRadio's C# and Java SDKs
- Strict length-prefixed framing (handles fragmented TCP reads)
- Thread-safe I/O with monotonic deadlines, stale-byte flushing, and retries
- Full coverage of ISO 15693, ISO 14443A / Mifare, System, Relay, and TCP config commands

Note on hardware limitations (RRHFOEM04 v2.2):
- Operating frequency is fixed at 13.56 MHz (only RF power: 100 mW / 200 mW is configurable).
- The reader firmware does NOT support APDU / ISO 14443-4 (T=CL / DESFire) or raw pass-through.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag
import ipaddress
import logging
import select
import socket
import struct
import threading
import time
from typing import List, Optional, Sequence, Tuple, Union

logger = logging.getLogger(__name__)

DEFAULT_PORT = 9090
DEFAULT_TIMEOUT = 3.0
MAX_FRAME_LENGTH = 255
CRC_INIT = 0xFFFF
CRC_POLY = 0x1021
OK_ERROR_CODE = 0x0000
GENERIC_ERROR_CODE = 0xFFFF


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class RRHFOEM04Error(Exception):
    """Base exception for all RRHFOEM04 errors."""


class ConnectionLostError(RRHFOEM04Error):
    """Raised when the TCP connection cannot be established or is lost."""


class TimeoutError(RRHFOEM04Error):  # pylint: disable=redefined-builtin
    """Raised when a complete response frame is not received before the deadline."""


class ProtocolError(RRHFOEM04Error):
    """Raised on malformed frames, length errors, CRC mismatches, or command echo mismatches."""


class CRCMismatchError(ProtocolError):
    """Raised when the response CRC-16 does not match the computed value."""


class ReaderCommandError(RRHFOEM04Error):
    """Raised when the reader responds with a non-zero error code (typically 0xFFFF)."""

    def __init__(self, cmd: int, error_code: int, message: str = "") -> None:
        self.cmd = cmd
        self.error_code = error_code
        detail = message or f"Reader returned error 0x{error_code:04X} for command 0x{cmd:04X}"
        super().__init__(detail)


# ---------------------------------------------------------------------------
# Protocol Constants & Enums (Protocol v2.2 Tables 1–6)
# ---------------------------------------------------------------------------


class CommandCode(IntEnum):
    # Table 1: ISO 15693 Commands
    ISO15693_SINGLE_SLOT_INVENTORY = 0x1001
    ISO15693_16_SLOT_INVENTORY = 0x1002
    ISO15693_SELECT = 0x1003
    ISO15693_QUIET = 0x1004
    ISO15693_RESET = 0x1005
    ISO15693_READ_SINGLE_BLOCK = 0x1006
    ISO15693_WRITE_SINGLE_BLOCK = 0x1007
    ISO15693_LOCK_BLOCK = 0x1008
    ISO15693_READ_MULTIPLE_BLOCKS = 0x1009
    ISO15693_WRITE_AFI = 0x100A
    ISO15693_LOCK_AFI = 0x100B
    ISO15693_WRITE_DSFID = 0x100C
    ISO15693_LOCK_DSFID = 0x100D
    ISO15693_GET_SYSTEM_INFO = 0x100E
    ISO15693_GET_MULTI_BLOCK_SECURITY = 0x100F
    ISO15693_READ_EAS = 0x1101
    ISO15693_SET_EAS = 0x1102
    ISO15693_RESET_EAS = 0x1103
    ISO15693_LOCK_EAS = 0x1104
    ISO15693_GET_RANDOM_NUMBER = 0x1105
    ISO15693_SET_PASSWORD = 0x1106
    ISO15693_WRITE_PASSWORD = 0x1107
    ISO15693_LOCK_PASSWORD = 0x1108
    ISO15693_64BIT_PASSWORD_PROTECT = 0x1109
    ISO15693_PAGE_PROTECT = 0x110A
    ISO15693_LOCK_PAGE_PROTECT = 0x110B
    ISO15693_DESTROY = 0x110C
    ISO15693_ENABLE_PRIVACY = 0x110D
    ISO15693_EAS_AFI_PASSWORD_PROTECT = 0x1110
    ISO15693_WRITE_EAS_ID = 0x1111
    ISO15693_GET_NXP_SYSTEM_INFO = 0x1112
    ISO15693_STAY_QUIET_PERSISTENT = 0x1113
    ISO15693_READ_SIGNATURE = 0x1114
    ISO15693_WRITE_TWO_BLOCKS_TAGIT = 0x1201
    ISO15693_LOCK_TWO_BLOCKS_TAGIT = 0x1202
    ISO15693_WRITE_MULTIPLE_BLOCKS = 0x1F02

    # Table 2: ISO 14443A Commands
    ISO14443A_REQUEST = 0x2001
    ISO14443A_WAKEUP = 0x2002
    ISO14443A_SELECT = 0x2004
    ISO14443A_HALT = 0x2005
    ISO14443A_ANTICOLLISION = 0x2006
    MIFARE_AUTHENTICATE = 0x2101
    MIFARE_READ = 0x2102
    MIFARE_WRITE = 0x2103
    MIFARE_UL_READ = 0x2201
    MIFARE_UL_WRITE = 0x2202
    ISO14443A_INVENTORY = 0x2F01
    ISO14443A_SELECT_CARD = 0x2F02
    ISO14443A_SELECT_ANY_CARD = 0x2F03

    # Table 3: RFID System Level Commands
    LOW_POWER_MODE = 0x0001
    NORMAL_POWER_MODE = 0x0002
    SET_RF_POWER = 0x0003
    RF_ON = 0x0004
    RF_OFF = 0x0005

    # Table 4: RR System Level Commands
    GET_READER_INFO = 0xF000
    BUZZER_BEEP = 0xF001
    ADDITIONAL_FRAME = 0xF002  # USB + ISO15693 only
    RESTART_DEVICE = 0xFF03

    # Table 5: Ethernet Additional Commands
    ENABLE_15693_AUTO_INVENTORY = 0xF007
    ENABLE_14443_AUTO_INVENTORY = 0xF008
    DISABLE_ALL_AUTO_INVENTORY = 0xF009
    CHANGE_DEVICE_IP = 0xF00A
    CHANGE_SERVER_PORT = 0xF00B
    CHANGE_HOST_IP = 0xF00C
    CHANGE_CLIENT_PORT = 0xF00D
    CHANGE_DEFAULT_GATEWAY = 0xF00E
    CHANGE_PRIMARY_DNS = 0xF00F
    CHANGE_SECONDARY_DNS = 0xF010
    CHANGE_MAC_ADDRESS = 0xF011
    CHANGE_SUBNET_MASK = 0xF012
    CHANGE_NETBIOS_NAME = 0xF013
    GET_TCP_INFO = 0xF014
    BUZZER_OFF = 0xF015
    BUZZER_ON = 0xF016
    RELAY_ON_OFF = 0xF019
    SET_AUTO_INVENTORY_STATUS = 0xF021
    RELAY_SET_AUTO_OFF = 0xF022
    GET_AUTO_INVENTORY_STATUS = 0xF023
    GET_RF_POWER = 0xF024
    REGISTER_MIFARE_FILTER = 0xF025
    GET_DEFAULT_TCP_INFO = 0xF026
    SET_DEFAULT_TCP_INFO = 0xF027
    RESET_TO_DEFAULT_TCP_CONFIG = 0xF028


class ISO15693Flags(IntFlag):
    DATA_RATE = 0x02
    INVENTORY = 0x04
    SELECT = 0x10
    ADDRESS = 0x20
    OPTION = 0x40


class RFPower(IntEnum):
    POWER_100MW = 0x01
    POWER_200MW = 0x02


class KeyType(IntEnum):
    KEY_A = 0x60
    KEY_B = 0x61


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReaderResponse:
    cmd: int
    error_code: int
    data: bytes
    raw_frame: bytes

    @property
    def ok(self) -> bool:
        return self.error_code == OK_ERROR_CODE


@dataclass(frozen=True)
class TCPConfig:
    ip: str
    subnet_mask: str
    gateway: str
    primary_dns: str
    secondary_dns: str
    server_ip: str
    mac_address: str
    client_port: int
    server_port: int
    netbios_name: str

    @classmethod
    def from_bytes(cls, data: bytes) -> "TCPConfig":
        # Some firmware revisions return only the 34-byte core config
        # (addresses + MAC + ports) without the 16-byte NetBIOS name
        # field (35-byte replies seen in the field) - accept those too.
        if len(data) < 34:
            raise ProtocolError(f"Expected >= 34 bytes for TCPConfig, got {len(data)}")
        ip = _bytes_to_ip(data[0:4])
        mask = _bytes_to_ip(data[4:8])
        gw = _bytes_to_ip(data[8:12])
        dns1 = _bytes_to_ip(data[12:16])
        dns2 = _bytes_to_ip(data[16:20])
        srv_ip = _bytes_to_ip(data[20:24])
        mac = ":".join(f"{b:02X}" for b in data[24:30])
        client_port = int.from_bytes(data[30:32], "big")
        server_port = int.from_bytes(data[32:34], "big")
        nbios = data[34:50].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip() if len(data) > 34 else ""
        return cls(
            ip=ip,
            subnet_mask=mask,
            gateway=gw,
            primary_dns=dns1,
            secondary_dns=dns2,
            server_ip=srv_ip,
            mac_address=mac,
            client_port=client_port,
            server_port=server_port,
            netbios_name=nbios,
        )

    def to_bytes(self) -> bytes:
        mac_bytes = _parse_mac(self.mac_address)
        nbios_bytes = self.netbios_name.encode("ascii", errors="ignore")[:16].ljust(16, b"\x00")
        return b"".join(
            [
                _ip_to_bytes(self.ip),
                _ip_to_bytes(self.subnet_mask),
                _ip_to_bytes(self.gateway),
                _ip_to_bytes(self.primary_dns),
                _ip_to_bytes(self.secondary_dns),
                _ip_to_bytes(self.server_ip),
                mac_bytes,
                struct.pack(">HH", self.client_port, self.server_port),
                nbios_bytes,
            ]
        )


# ---------------------------------------------------------------------------
# Framing & CRC Helpers
# ---------------------------------------------------------------------------


def calc_crc16(data: bytes) -> int:
    """Compute RapidRadio's inverted CRC-16 (poly 0x1021, init 0xFFFF).

    Matches `AddCRC()` in both RapidRadio's C# (`RRHFOEM04 CS v1.4/frmMain.cs`)
    and Java (`Connection.java`) sample implementations: each byte is XORed into
    the **low** byte of the 16-bit register before 8 left shifts.
    """
    crc = CRC_INIT
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ CRC_POLY) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return (~crc) & 0xFFFF


def build_frame(cmd: int, payload: bytes = b"", crc_byte_order: str = "big") -> bytes:
    """Build a complete RRHFOEM04 TCP wire frame.

    Wire format:
        [LEN (1B)] [CMD (2B BE)] [PAYLOAD (N B)] [CRC-16 (2B)]
    where LEN = 1 + 2 + len(payload) (total wire length = LEN + 2).

    Both the C# and Java vendor SDKs send CRC **MSB first (`"big"`)**, even though
    Table-7 of Protocol v2.2 PDF lists LSB first. Pass `crc_byte_order="little"`
    only if your firmware revision expects LSB first.
    """
    if not (0 <= cmd <= 0xFFFF):
        raise ValueError(f"Command code out of range: 0x{cmd:X}")
    body_len = 1 + 2 + len(payload)
    if body_len > MAX_FRAME_LENGTH:
        raise ValueError(f"Frame payload too large: body_len={body_len} > {MAX_FRAME_LENGTH}")
    body = bytes([body_len]) + cmd.to_bytes(2, "big") + payload
    crc = calc_crc16(body)
    return body + crc.to_bytes(2, crc_byte_order)  # type: ignore[arg-type]


def parse_frame(
    raw: bytes,
    *,
    expected_cmd: Optional[int] = None,
    verify_crc: bool = True,
    crc_byte_order: str = "big",
) -> ReaderResponse:
    """Validate and parse a complete RRHFOEM04 response frame."""
    if len(raw) < 7:
        raise ProtocolError(f"Response frame too short ({len(raw)} bytes): {raw.hex(' ').upper()}")
    body_len = raw[0]
    expected_total = body_len + 2
    if len(raw) != expected_total:
        raise ProtocolError(
            f"Frame length mismatch: header declares {body_len} (total {expected_total}), got {len(raw)}"
        )
    if body_len < 5:
        raise ProtocolError(f"Invalid response body length {body_len} (minimum 5)")

    body = raw[:body_len]
    rx_crc = int.from_bytes(raw[body_len : body_len + 2], crc_byte_order)  # type: ignore[arg-type]
    if verify_crc:
        calc_crc = calc_crc16(body)
        if rx_crc != calc_crc:
            raise CRCMismatchError(
                f"CRC mismatch: expected 0x{calc_crc:04X}, got 0x{rx_crc:04X} "
                f"(frame={raw.hex(' ').upper()})"
            )

    cmd = int.from_bytes(body[1:3], "big")
    error_code = int.from_bytes(body[3:5], "big")
    data = body[5:]

    if expected_cmd is not None and cmd != expected_cmd:
        raise ProtocolError(
            f"Command echo mismatch: expected 0x{expected_cmd:04X}, got 0x{cmd:04X}"
        )

    return ReaderResponse(cmd=cmd, error_code=error_code, data=data, raw_frame=raw)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ip_to_bytes(ip: str) -> bytes:
    return ipaddress.IPv4Address(ip).packed


def _bytes_to_ip(raw: bytes) -> str:
    return str(ipaddress.IPv4Address(raw))


def _parse_mac(mac: str) -> bytes:
    cleaned = mac.replace(":", "").replace("-", "").replace(" ", "")
    raw = bytes.fromhex(cleaned)
    if len(raw) != 6:
        raise ValueError(f"MAC address must be 6 bytes, got {len(raw)}: {mac!r}")
    return raw


def _ensure_bytes(value: Union[bytes, bytearray, str], *, expected_len: Optional[int] = None, name: str = "data") -> bytes:
    if isinstance(value, str):
        raw = bytes.fromhex(value.replace(" ", "").replace(":", "").replace("-", ""))
    else:
        raw = bytes(value)
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(f"{name} must be exactly {expected_len} bytes, got {len(raw)}")
    return raw


def _check_u8(val: int, name: str) -> int:
    if not (0 <= val <= 0xFF):
        raise ValueError(f"{name} must be 0..255, got {val}")
    return val


def _check_u16(val: int, name: str) -> int:
    if not (0 <= val <= 0xFFFF):
        raise ValueError(f"{name} must be 0..65535, got {val}")
    return val


# ---------------------------------------------------------------------------
# Main TCP Client
# ---------------------------------------------------------------------------


class RRHFOEM04Client:
    """Thread-safe, auto-reconnecting TCP client for RRHFOEM04-ETH RFID readers."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: Optional[float] = None,
        retries: int = 2,
        retry_backoff: float = 0.15,
        auto_reconnect: bool = True,
        verify_crc: bool = True,
        crc_byte_order: str = "big",
        tcp_keepalive: bool = True,
        flush_before_send: bool = True,
    ) -> None:
        if crc_byte_order not in ("big", "little"):
            raise ValueError("crc_byte_order must be 'big' or 'little'")
        self.host = host
        self.port = port
        self.timeout = timeout
        self.connect_timeout = connect_timeout if connect_timeout is not None else timeout
        self.retries = max(0, retries)
        self.retry_backoff = max(0.0, retry_backoff)
        self.auto_reconnect = auto_reconnect
        self.verify_crc = verify_crc
        self.crc_byte_order = crc_byte_order
        self.tcp_keepalive = tcp_keepalive
        self.flush_before_send = flush_before_send

        self._sock: Optional[socket.socket] = None
        self._lock = threading.RLock()

    # -- Context manager / lifecycle -----------------------------------------

    def __enter__(self) -> "RRHFOEM04Client":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._sock is not None

    def connect(self) -> None:
        with self._lock:
            if self._sock is not None:
                return
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if self.tcp_keepalive:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                sock.settimeout(self.timeout)
                self._sock = sock
                logger.info("Connected to RRHFOEM04 reader at %s:%d", self.host, self.port)
            except OSError as exc:
                raise ConnectionLostError(
                    f"Failed to connect to {self.host}:{self.port}: {exc}"
                ) from exc

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    self._sock.close()
                finally:
                    self._sock = None
                logger.info("Disconnected from RRHFOEM04 reader at %s:%d", self.host, self.port)

    def _reset_socket(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _flush_stale_input(self, sock: socket.socket) -> None:
        """Drain any unexpected leftover bytes without blocking."""
        if not self.flush_before_send:
            return
        try:
            while True:
                readable, _, _ = select.select([sock], [], [], 0.0)
                if not readable:
                    break
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionLostError("Peer closed connection while flushing input")
                logger.warning("Discarded %d stale byte(s): %s", len(chunk), chunk.hex(" ").upper())
        except OSError as exc:
            raise ConnectionLostError(f"Socket error while flushing input: {exc}") from exc

    def _recv_exact(self, sock: socket.socket, n: int, deadline: float) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Timed out waiting for {n} byte(s) (received {len(buf)} so far)"
                )
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(n - len(buf))
            except socket.timeout as exc:
                raise TimeoutError(
                    f"Socket timed out waiting for {n} byte(s) (received {len(buf)} so far)"
                ) from exc
            except OSError as exc:
                raise ConnectionLostError(f"Socket receive failed: {exc}") from exc
            if not chunk:
                raise ConnectionLostError(
                    f"Reader closed TCP connection (received {len(buf)}/{n} bytes)"
                )
            buf.extend(chunk)
        return bytes(buf)

    # -- Core command transport ----------------------------------------------

    def send_command(
        self,
        cmd: Union[int, CommandCode],
        payload: bytes = b"",
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
        check_error: bool = True,
        verify_crc: Optional[bool] = None,
    ) -> ReaderResponse:
        """Send a framed command and return the validated response.

        Set `retries=0` for non-idempotent operations (writes, destroy, restart).
        """
        cmd_val = int(cmd)
        frame = build_frame(cmd_val, payload, crc_byte_order=self.crc_byte_order)
        eff_timeout = self.timeout if timeout is None else timeout
        eff_retries = self.retries if retries is None else max(0, retries)
        eff_verify_crc = self.verify_crc if verify_crc is None else verify_crc

        last_exc: Optional[Exception] = None

        with self._lock:
            for attempt in range(eff_retries + 1):
                try:
                    if self._sock is None:
                        if attempt == 0 or self.auto_reconnect:
                            self.connect()
                        else:
                            raise ConnectionLostError("Not connected to reader")

                    assert self._sock is not None
                    sock = self._sock
                    self._flush_stale_input(sock)

                    deadline = time.monotonic() + eff_timeout
                    sock.settimeout(max(0.05, deadline - time.monotonic()))
                    logger.debug("TX [cmd=0x%04X]: %s", cmd_val, frame.hex(" ").upper())
                    try:
                        sock.sendall(frame)
                    except OSError as exc:
                        raise ConnectionLostError(f"Socket send failed: {exc}") from exc

                    len_byte = self._recv_exact(sock, 1, deadline)
                    body_len = len_byte[0]
                    if body_len < 5:
                        raise ProtocolError(f"Invalid response length byte: {body_len}")
                    rest = self._recv_exact(sock, body_len + 1, deadline)
                    raw_rx = len_byte + rest
                    logger.debug("RX [cmd=0x%04X]: %s", cmd_val, raw_rx.hex(" ").upper())

                    resp = parse_frame(
                        raw_rx,
                        expected_cmd=cmd_val,
                        verify_crc=eff_verify_crc,
                        crc_byte_order=self.crc_byte_order,
                    )
                    if check_error and not resp.ok:
                        raise ReaderCommandError(cmd_val, resp.error_code)
                    return resp

                except ReaderCommandError:
                    # Valid framed response from reader indicating a tag/command error;
                    # do not auto-retry at transport level.
                    raise
                except (ConnectionLostError, TimeoutError, ProtocolError) as exc:
                    last_exc = exc
                    logger.warning(
                        "Command 0x%04X attempt %d/%d failed: %s",
                        cmd_val,
                        attempt + 1,
                        eff_retries + 1,
                        exc,
                    )
                    if isinstance(exc, ConnectionLostError):
                        self._reset_socket()
                    elif isinstance(exc, (TimeoutError, ProtocolError)):
                        # Reset connection on framing errors or timeout so stream stays aligned
                        self._reset_socket()
                    if attempt < eff_retries:
                        if self.retry_backoff > 0:
                            time.sleep(self.retry_backoff * (attempt + 1))
                        if self.auto_reconnect and self._sock is None:
                            try:
                                self.connect()
                            except ConnectionLostError:
                                pass
                    else:
                        break

        assert last_exc is not None
        raise last_exc

    # -----------------------------------------------------------------------
    # Table 3: RFID System Level Commands
    # -----------------------------------------------------------------------

    def low_power_mode(self) -> None:
        self.send_command(CommandCode.LOW_POWER_MODE)

    def normal_power_mode(self) -> None:
        self.send_command(CommandCode.NORMAL_POWER_MODE)

    def set_rf_power(self, level: RFPower) -> None:
        """Set RF output power (100 mW = 0x01, 200 mW = 0x02)."""
        self.send_command(CommandCode.SET_RF_POWER, bytes([int(level)]))

    def get_rf_power(self) -> RFPower:
        resp = self.send_command(CommandCode.GET_RF_POWER)
        if len(resp.data) < 1:
            raise ProtocolError("Missing RF power byte in response")
        return RFPower(resp.data[0])

    def rf_on(self) -> None:
        self.send_command(CommandCode.RF_ON)

    def rf_off(self) -> None:
        self.send_command(CommandCode.RF_OFF)

    # -----------------------------------------------------------------------
    # Table 4: RR System Level Commands
    # -----------------------------------------------------------------------

    def get_reader_info(self) -> bytes:
        """Return the 16-byte reader info / serial number buffer."""
        return self.send_command(CommandCode.GET_READER_INFO).data

    def beep(self) -> None:
        self.send_command(CommandCode.BUZZER_BEEP)

    def buzzer_off(self) -> None:
        self.send_command(CommandCode.BUZZER_OFF)

    def buzzer_on(self) -> None:
        self.send_command(CommandCode.BUZZER_ON)

    def restart(self) -> None:
        """Restart the reader (no automatic retry)."""
        self.send_command(CommandCode.RESTART_DEVICE, retries=0)
        self.close()

    # -----------------------------------------------------------------------
    # Table 2: ISO 14443A & Mifare Commands
    # -----------------------------------------------------------------------

    def iso14443a_request(self, mode: int = 0x26) -> bytes:
        """REQA (0x26 = idle, 0x52 = all). Returns ATQA bytes."""
        resp = self.send_command(CommandCode.ISO14443A_REQUEST, bytes([_check_u8(mode, "mode")]))
        return resp.data

    def iso14443a_wakeup(self, mode: int = 0x52) -> bytes:
        resp = self.send_command(CommandCode.ISO14443A_WAKEUP, bytes([_check_u8(mode, "mode")]))
        return resp.data

    def iso14443a_anticollision(self) -> bytes:
        return self.send_command(CommandCode.ISO14443A_ANTICOLLISION).data

    def iso14443a_select(self, uid: Union[bytes, str]) -> bytes:
        raw_uid = _ensure_bytes(uid, name="uid")
        return self.send_command(CommandCode.ISO14443A_SELECT, raw_uid).data

    def iso14443a_halt(self) -> None:
        self.send_command(CommandCode.ISO14443A_HALT)

    def iso14443a_inventory(
        self,
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
    ) -> Optional[bytes]:
        """Return UID bytes of a present ISO 14443A card, or None if no card is present."""
        resp = self.send_command(
            CommandCode.ISO14443A_INVENTORY,
            check_error=False,
            timeout=timeout,
            retries=retries,
        )
        if not resp.ok:
            return None
        if len(resp.data) < 1:
            return None
        uid_len = resp.data[0]
        if len(resp.data) < 1 + uid_len:
            raise ProtocolError(f"Truncated UID in 14443A inventory: declared {uid_len}, got {len(resp.data)-1}")
        return resp.data[1 : 1 + uid_len]

    def select_card(self, uid: Union[bytes, str]) -> None:
        raw_uid = _ensure_bytes(uid, name="uid")
        payload = bytes([len(raw_uid)]) + raw_uid
        self.send_command(CommandCode.ISO14443A_SELECT_CARD, payload)

    def select_any_card(self) -> None:
        self.send_command(CommandCode.ISO14443A_SELECT_ANY_CARD)

    def mifare_authenticate(
        self,
        uid: Union[bytes, str],
        block: int,
        key_type: KeyType = KeyType.KEY_A,
        key: Union[bytes, str] = b"\xFF" * 6,
    ) -> None:
        raw_uid = _ensure_bytes(uid, expected_len=4, name="uid")
        raw_key = _ensure_bytes(key, expected_len=6, name="key")
        payload = raw_uid + bytes([_check_u8(block, "block"), int(key_type)]) + raw_key
        self.send_command(CommandCode.MIFARE_AUTHENTICATE, payload)

    def mifare_read(self, block: int) -> bytes:
        resp = self.send_command(CommandCode.MIFARE_READ, bytes([_check_u8(block, "block")]))
        if len(resp.data) != 16:
            raise ProtocolError(f"Expected 16 bytes from Mifare read, got {len(resp.data)}")
        return resp.data

    def mifare_write(self, block: int, data: Union[bytes, str]) -> None:
        raw = _ensure_bytes(data, expected_len=16, name="data")
        payload = bytes([_check_u8(block, "block")]) + raw
        self.send_command(CommandCode.MIFARE_WRITE, payload, retries=0)

    def mifare_ul_read(self, block: int) -> bytes:
        return self.send_command(CommandCode.MIFARE_UL_READ, bytes([_check_u8(block, "block")])).data

    def mifare_ul_write(self, block: int, data: Union[bytes, str]) -> None:
        raw = _ensure_bytes(data, expected_len=16, name="data")
        payload = bytes([_check_u8(block, "block")]) + raw
        self.send_command(CommandCode.MIFARE_UL_WRITE, payload, retries=0)

    def mifare_read_with_auth(
        self,
        block: int,
        key_type: KeyType = KeyType.KEY_A,
        key: Union[bytes, str] = b"\xFF" * 6,
    ) -> Tuple[bytes, bytes]:
        """High-level helper: inventory -> select -> authenticate -> read.

        Returns `(uid, block_data)`.
        """
        uid = self.iso14443a_inventory()
        if uid is None:
            raise ReaderCommandError(CommandCode.ISO14443A_INVENTORY, GENERIC_ERROR_CODE, "No card in field")
        self.select_card(uid)
        self.mifare_authenticate(uid[:4], block, key_type, key)
        return uid, self.mifare_read(block)

    def mifare_write_with_auth(
        self,
        block: int,
        data: Union[bytes, str],
        key_type: KeyType = KeyType.KEY_A,
        key: Union[bytes, str] = b"\xFF" * 6,
    ) -> bytes:
        """High-level helper: inventory -> select -> authenticate -> write. Returns UID."""
        uid = self.iso14443a_inventory()
        if uid is None:
            raise ReaderCommandError(CommandCode.ISO14443A_INVENTORY, GENERIC_ERROR_CODE, "No card in field")
        self.select_card(uid)
        self.mifare_authenticate(uid[:4], block, key_type, key)
        self.mifare_write(block, data)
        return uid

    # -----------------------------------------------------------------------
    # Table 1: ISO 15693 Commands
    # -----------------------------------------------------------------------

    def _parse_15693_inventory(self, resp: ReaderResponse) -> List[bytes]:
        if not resp.ok or not resp.data:
            return []
        count = resp.data[0]
        uid_bytes = resp.data[1:]
        if len(uid_bytes) < count * 8:
            raise ProtocolError(
                f"Truncated ISO 15693 inventory: declared {count} UIDs ({count*8}B), got {len(uid_bytes)}B"
            )
        return [uid_bytes[i * 8 : (i + 1) * 8] for i in range(count)]

    def iso15693_single_slot_inventory(self, afi: Optional[int] = None) -> List[bytes]:
        if afi is None:
            payload = bytes([0x26])
        else:
            payload = bytes([0x36, _check_u8(afi, "afi")])
        resp = self.send_command(CommandCode.ISO15693_SINGLE_SLOT_INVENTORY, payload, check_error=False)
        return self._parse_15693_inventory(resp)

    def iso15693_16_slot_inventory(self, afi: Optional[int] = None) -> List[bytes]:
        if afi is None:
            payload = bytes([0x06])
        else:
            payload = bytes([0x16, _check_u8(afi, "afi")])
        resp = self.send_command(CommandCode.ISO15693_16_SLOT_INVENTORY, payload, check_error=False)
        return self._parse_15693_inventory(resp)

    def iso15693_select(self, uid: Union[bytes, str], flags: int = 0x22) -> None:
        raw_uid = _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_SELECT, bytes([_check_u8(flags, "flags")]) + raw_uid)

    def iso15693_quiet(self, uid: Union[bytes, str], flags: int = 0x22) -> None:
        raw_uid = _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_QUIET, bytes([_check_u8(flags, "flags")]) + raw_uid)

    def iso15693_reset(self, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_RESET, payload)

    def iso15693_read_single_block(
        self,
        block_number: int,
        block_length: int = 4,
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> bytes:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([_check_u8(block_length, "block_length"), _check_u8(block_number, "block_number")])
        return self.send_command(CommandCode.ISO15693_READ_SINGLE_BLOCK, payload).data

    def iso15693_write_single_block(
        self,
        block_number: int,
        data: Union[bytes, str],
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> None:
        raw = _ensure_bytes(data, name="data")
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([len(raw), _check_u8(block_number, "block_number")]) + raw
        self.send_command(CommandCode.ISO15693_WRITE_SINGLE_BLOCK, payload, retries=0)

    def iso15693_lock_block(
        self,
        block_number: int,
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([_check_u8(block_number, "block_number")])
        self.send_command(CommandCode.ISO15693_LOCK_BLOCK, payload, retries=0)

    def iso15693_read_multiple_blocks(
        self,
        start_block: int,
        num_blocks: int,
        block_length: int = 4,
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> bytes:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes(
            [
                _check_u8(block_length, "block_length"),
                _check_u8(start_block, "start_block"),
                _check_u8(num_blocks, "num_blocks"),
            ]
        )
        return self.send_command(CommandCode.ISO15693_READ_MULTIPLE_BLOCKS, payload).data

    def iso15693_write_multiple_blocks(
        self,
        start_block: int,
        num_blocks: int,
        data: Union[bytes, str],
        block_length: int = 4,
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> None:
        raw = _ensure_bytes(data, name="data")
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes(
            [
                _check_u8(block_length, "block_length"),
                _check_u8(start_block, "start_block"),
                _check_u8(num_blocks, "num_blocks"),
            ]
        ) + raw
        self.send_command(CommandCode.ISO15693_WRITE_MULTIPLE_BLOCKS, payload, retries=0)

    def iso15693_write_afi(self, afi: int, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([_check_u8(afi, "afi")])
        self.send_command(CommandCode.ISO15693_WRITE_AFI, payload, retries=0)

    def iso15693_lock_afi(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_LOCK_AFI, payload, retries=0)

    def iso15693_write_dsfid(self, dsfid: int, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([_check_u8(dsfid, "dsfid")])
        self.send_command(CommandCode.ISO15693_WRITE_DSFID, payload, retries=0)

    def iso15693_lock_dsfid(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_LOCK_DSFID, payload, retries=0)

    def iso15693_get_system_info(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> bytes:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        return self.send_command(CommandCode.ISO15693_GET_SYSTEM_INFO, payload).data

    def iso15693_get_block_security_status(
        self,
        start_block: int,
        num_blocks: int,
        *,
        flags: int = 0x02,
        uid: Optional[Union[bytes, str]] = None,
    ) -> bytes:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        payload += bytes([_check_u8(start_block, "start_block"), _check_u8(num_blocks, "num_blocks")])
        return self.send_command(CommandCode.ISO15693_GET_MULTI_BLOCK_SECURITY, payload).data

    def iso15693_read_eas(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> bool:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        resp = self.send_command(CommandCode.ISO15693_READ_EAS, payload)
        return bool(resp.data and resp.data[0] == 0x01)

    def iso15693_set_eas(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_SET_EAS, payload, retries=0)

    def iso15693_reset_eas(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_RESET_EAS, payload, retries=0)

    def iso15693_lock_eas(self, *, flags: int = 0x02, uid: Optional[Union[bytes, str]] = None) -> None:
        payload = bytes([_check_u8(flags, "flags")])
        if uid is not None:
            payload += _ensure_bytes(uid, expected_len=8, name="uid")
        self.send_command(CommandCode.ISO15693_LOCK_EAS, payload, retries=0)

    def iso15693_read_signature(self, uid: Union[bytes, str], *, flags: int = 0x22) -> bytes:
        raw_uid = _ensure_bytes(uid, expected_len=8, name="uid")
        return self.send_command(
            CommandCode.ISO15693_READ_SIGNATURE, bytes([_check_u8(flags, "flags")]) + raw_uid
        ).data

    def iso15693_get_nxp_system_info(self, uid: Union[bytes, str], *, flags: int = 0x22) -> bytes:
        raw_uid = _ensure_bytes(uid, expected_len=8, name="uid")
        return self.send_command(
            CommandCode.ISO15693_GET_NXP_SYSTEM_INFO, bytes([_check_u8(flags, "flags")]) + raw_uid
        ).data

    # -----------------------------------------------------------------------
    # Table 5: Ethernet / TCP Config, Auto-Inventory & Relay Commands
    # -----------------------------------------------------------------------

    def enable_15693_auto_inventory(self) -> None:
        self.send_command(CommandCode.ENABLE_15693_AUTO_INVENTORY)

    def enable_14443_auto_inventory(self) -> None:
        self.send_command(CommandCode.ENABLE_14443_AUTO_INVENTORY)

    def disable_auto_inventory(self) -> None:
        self.send_command(CommandCode.DISABLE_ALL_AUTO_INVENTORY)

    def get_tcp_info(self) -> TCPConfig:
        resp = self.send_command(CommandCode.GET_TCP_INFO)
        return TCPConfig.from_bytes(resp.data)

    def get_default_tcp_info(self) -> TCPConfig:
        resp = self.send_command(CommandCode.GET_DEFAULT_TCP_INFO)
        return TCPConfig.from_bytes(resp.data)

    def set_default_tcp_info(self, config: TCPConfig) -> None:
        self.send_command(CommandCode.SET_DEFAULT_TCP_INFO, config.to_bytes(), retries=0)

    def reset_to_default_tcp_config(self) -> None:
        self.send_command(CommandCode.RESET_TO_DEFAULT_TCP_CONFIG, retries=0)

    def set_device_ip(self, ip: str) -> None:
        self.send_command(CommandCode.CHANGE_DEVICE_IP, _ip_to_bytes(ip), retries=0)

    def set_subnet_mask(self, mask: str) -> None:
        self.send_command(CommandCode.CHANGE_SUBNET_MASK, _ip_to_bytes(mask), retries=0)

    def set_default_gateway(self, gateway: str) -> None:
        self.send_command(CommandCode.CHANGE_DEFAULT_GATEWAY, _ip_to_bytes(gateway), retries=0)

    def set_primary_dns(self, dns: str) -> None:
        self.send_command(CommandCode.CHANGE_PRIMARY_DNS, _ip_to_bytes(dns), retries=0)

    def set_secondary_dns(self, dns: str) -> None:
        self.send_command(CommandCode.CHANGE_SECONDARY_DNS, _ip_to_bytes(dns), retries=0)

    def set_host_ip(self, ip: str) -> None:
        self.send_command(CommandCode.CHANGE_HOST_IP, _ip_to_bytes(ip), retries=0)

    def set_server_port(self, port: int) -> None:
        self.send_command(CommandCode.CHANGE_SERVER_PORT, struct.pack(">H", _check_u16(port, "port")), retries=0)

    def set_client_port(self, port: int) -> None:
        self.send_command(CommandCode.CHANGE_CLIENT_PORT, struct.pack(">H", _check_u16(port, "port")), retries=0)

    def set_mac_address(self, mac: str) -> None:
        self.send_command(CommandCode.CHANGE_MAC_ADDRESS, _parse_mac(mac), retries=0)

    def set_netbios_name(self, name: str) -> None:
        encoded = name.encode("ascii")[:16].ljust(16, b"\x00")
        self.send_command(CommandCode.CHANGE_NETBIOS_NAME, encoded, retries=0)

    def set_relay(self, relay_no: int, on: bool) -> None:
        """Control relay 1 or 2 (`on=True` energizes, `on=False` turns off)."""
        if relay_no not in (1, 2):
            raise ValueError(f"relay_no must be 1 or 2, got {relay_no}")
        self.send_command(CommandCode.RELAY_ON_OFF, bytes([relay_no, 0x01 if on else 0x00]), retries=0)

    def set_relay_auto_off(self, relay_no: int, time_units: int) -> None:
        """Set relay auto-off timer (relay 1 or 2)."""
        if relay_no not in (1, 2):
            raise ValueError(f"relay_no must be 1 or 2, got {relay_no}")
        self.send_command(
            CommandCode.RELAY_SET_AUTO_OFF,
            bytes([relay_no, _check_u8(time_units, "time_units")]),
            retries=0,
        )

    def get_auto_inventory_status(self) -> bytes:
        return self.send_command(CommandCode.GET_AUTO_INVENTORY_STATUS).data

    def set_auto_inventory_status(self, raw_status: bytes) -> None:
        self.send_command(CommandCode.SET_AUTO_INVENTORY_STATUS, raw_status, retries=0)


__all__ = [
    "RRHFOEM04Client",
    "RRHFOEM04Error",
    "ConnectionLostError",
    "TimeoutError",
    "ProtocolError",
    "CRCMismatchError",
    "ReaderCommandError",
    "CommandCode",
    "ISO15693Flags",
    "RFPower",
    "KeyType",
    "ReaderResponse",
    "TCPConfig",
    "calc_crc16",
    "build_frame",
    "parse_frame",
]