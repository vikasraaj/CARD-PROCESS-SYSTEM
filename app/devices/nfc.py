"""NFC READER: RapidRadio RRHFOEM04 over TCP.

Frame format (TCP mode):
    [LENGTH, CMD1, CMD2, ..., DATA..., CRC_HIGH, CRC_LOW]
    - LENGTH = number of bytes that follow before the CRC
    - CRC-CCITT over bytes [0..LENGTH-1] (init 0xFFFF, poly 0x1021, final NOT)

Response format:
    [LENGTH, CMD1, CMD2, STATUS_HIGH, STATUS_LOW, DATA...]
    - STATUS 0x00 0x00 means success

Ported from the existing Card Perso System driver.
"""

from __future__ import annotations

import select
import socket
import threading

from PyQt6.QtCore import QObject

from .base import (
    SOCKET_TIMEOUT,
    STATUS_CONNECTED,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    Device,
)

NFC_DEFAULT_IP = "192.168.1.200"
NFC_DEFAULT_PORT = 9090

#: Get Reader Information command (0xF0 0x00).
_CMD_READER_INFO = (0xF0, 0x00)


def crc_ccitt(data) -> int:
    """CRC-CCITT matching the RapidRadio firmware (see module docstring)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte & 0xFF
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return (~crc) & 0xFFFF


def build_frame(*cmd_bytes: int) -> bytes:
    """Build a TCP frame: [LENGTH, CMD…, CRC_HIGH, CRC_LOW]."""
    payload = [len(cmd_bytes) + 1, *cmd_bytes]
    crc = crc_ccitt(payload)
    return bytes(payload + [(crc >> 8) & 0xFF, crc & 0xFF])


class NfcReader(Device):
    """Connects OUT to the NFC reader and verifies it with the info command."""

    NAME = "NFC READER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._generation = 0
        self._address: tuple[str, int] | None = None
        self._last_error = ""

    @property
    def socket(self):
        with self._lock:
            return self._sock

    def connect(self, ip: str, port: int) -> None:  # noqa: A003
        ip = ip.strip()
        if not ip:
            self._set_status(STATUS_ERROR, "IP address is empty")
            self._log("ERROR", "Enter the NFC reader IP address first.")
            return
        self._address = (ip, port)
        self.set_desired(True)
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._set_status(STATUS_WAITING, f"Connecting to {ip}:{port} …")
        self._log("INFO", f"Connecting to {ip}:{port} …")
        threading.Thread(
            target=self._run_connect, args=(generation, ip, port), daemon=True
        ).start()

    def reconnect(self) -> None:
        """Retry the last address after a lost connection."""
        if self._address is not None:
            self.connect(*self._address)

    def _run_connect(self, generation: int, ip: str, port: int) -> None:
        try:
            sock = socket.create_connection((ip, int(port)), timeout=SOCKET_TIMEOUT)
            sock.settimeout(SOCKET_TIMEOUT)
            sock.sendall(build_frame(*_CMD_READER_INFO))
            response = sock.recv(64)
        except Exception as exc:
            with self._lock:
                cancelled = generation != self._generation
            if cancelled:
                return
            self._set_status(STATUS_ERROR, str(exc))
            # Auto-retries must not flood the log: report a message once.
            if str(exc) != self._last_error:
                self._last_error = str(exc)
                self._log("ERROR", f"Connection to {ip}:{port} failed: {exc}")
            return

        with self._lock:
            if generation != self._generation:
                sock.close()
                return
            self._sock = sock
        self._last_error = ""

        if len(response) >= 6 and response[3] == 0x00 and response[4] == 0x00:
            detail = "RRHFOEM04 reader"
            if len(response) >= 22:
                serial = (response[19] << 16) | (response[20] << 8) | response[21]
                detail = f"RRHFOEM04 · S/N {serial:05d}"
            self._set_status(STATUS_CONNECTED, f"{detail} · {ip}:{port}")
            self._log("OK", f"Connected to {detail} at {ip}:{port}.")
        else:
            # TCP is up but the reader did not answer the info command; keep
            # the socket (it may still serve card commands) and say so.
            self._set_status(STATUS_CONNECTED, f"TCP connected · no reader info · {ip}:{port}")
            self._log(
                "WARN",
                f"TCP connected to {ip}:{port}, but the reader did not answer "
                f"the info command ({response.hex(' ').upper() if response else 'no data'}).",
            )

    def disconnect(self) -> None:
        self.set_desired(False)
        with self._lock:
            self._generation += 1
            sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            self._log("INFO", "Disconnected.")
        self._set_status(STATUS_DISCONNECTED)

    def handle_connection_lost(self) -> None:
        """Drop a dead socket but keep the operator's wish to be connected."""
        with self._lock:
            self._generation += 1
            sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self.desired:
            self._set_status(STATUS_WAITING, "Connection lost — reconnecting…")
            self._log("WARN", "Connection lost — reconnecting…")
        else:
            self._set_status(STATUS_DISCONNECTED)

    def is_alive(self) -> bool:
        """Check the socket without sending anything: readable + empty = dead."""
        with self._lock:
            sock = self._sock
        if sock is None:
            return False
        try:
            readable, _, _ = select.select([sock], [], [], 0)
            if not readable:
                return True  # quiet socket is a healthy idle socket
            return bool(sock.recv(1, socket.MSG_PEEK))
        except (OSError, ValueError):
            return False

    # ── Command access used by the testing page ──────────────────────────
    def send_command(self, *cmd_bytes: int, buf_size: int = 64) -> bytes | None:
        """Send one framed command and return the raw response (None on failure)."""
        with self._io_lock:
            with self._lock:
                sock = self._sock
            if sock is None:
                return None
            try:
                sock.sendall(build_frame(*cmd_bytes))
                return sock.recv(buf_size)
            except OSError:
                return None

    def inventory(self) -> str | None:
        """Scan for a card and return its UID as hex, or None if no card."""
        response = self.send_command(0x2F, 0x01)  # ISO 14443A inventory
        if not response or len(response) < 6:
            return None
        if response[3] != 0x00 or response[4] != 0x00:
            return None
        uid_len = max(0, response[0] - 6)
        uid = response[6:6 + uid_len]
        return uid.hex().upper() if uid else None

    def beep(self) -> bool:
        """Trigger the reader buzzer (0xF0 0x01). True on success."""
        response = self.send_command(0xF0, 0x01)
        return bool(response) and len(response) >= 5 and response[3] == 0x00 and response[4] == 0x00

    def reader_info(self) -> str | None:
        """Reader information string (0xF0 0x00), or None on failure."""
        response = self.send_command(0xF0, 0x00)
        if not response or len(response) < 6 or response[3] != 0x00 or response[4] != 0x00:
            return None
        if len(response) >= 22:
            serial = (response[19] << 16) | (response[20] << 8) | response[21]
            return f"RRHFOEM04 · S/N {serial:05d}"
        return "RRHFOEM04"
