"""NFC READER: RapidRadio RRHFOEM04 over TCP, via the vendored library.

All wire framing (length-prefixed frames read exactly, CRC-16
validation, command-echo checks, monotonic deadlines, stale-byte
flushing) lives in ``app/rrhfoem04.py``; this module only owns the
connection lifecycle and the ``Device`` interface the UI uses
(status/log signals, inventory/beep/reader-info for the testing page).
"""

from __future__ import annotations

import select
import socket
import threading

from PyQt6.QtCore import QObject

from ..rrhfoem04 import (
    ConnectionLostError,
    ProtocolError,
    ReaderCommandError,
    RRHFOEM04Client,
)
from ..rrhfoem04 import (
    TimeoutError as _LibTimeout,
)
from ..rrhfoem04 import build_frame as _lib_build_frame
from ..rrhfoem04 import calc_crc16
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


def crc_ccitt(data) -> int:
    """Backwards-compatible alias (the library's verified CRC-16)."""
    return calc_crc16(bytes(data))


def build_frame(*cmd_bytes: int) -> bytes:
    """Backwards-compatible frame builder for 2-byte command codes."""
    cmd = int.from_bytes(bytes(cmd_bytes), "big")
    return _lib_build_frame(cmd)


class NfcReader(Device):
    """Connects OUT to the NFC reader and verifies it with the info command."""

    NAME = "NFC READER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._client: RRHFOEM04Client | None = None
        self._lock = threading.Lock()
        self._generation = 0
        self._address: tuple[str, int] | None = None
        self._last_error = ""
        # Why the last reader command failed (kept distinct from "no card").
        self._io_error = ""

    @property
    def io_error(self) -> str:
        """Why the last reader command failed ('' when it did not)."""
        return self._io_error

    @property
    def socket(self):
        """Live TCP socket of the underlying client, or None (compat)."""
        with self._lock:
            client = self._client
        return getattr(client, "_sock", None) if client is not None else None

    def _make_client(self, ip: str, port: int) -> RRHFOEM04Client:
        return RRHFOEM04Client(
            ip, int(port), timeout=SOCKET_TIMEOUT, retries=0, auto_reconnect=True
        )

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
        client = None
        try:
            client = self._make_client(ip, port)
            client.connect()
            info_data = client.get_reader_info()
        except ReaderCommandError as exc:
            # TCP is up but the reader answered the info command with an
            # error; keep the connection and say so (as before).
            with self._lock:
                if generation != self._generation:
                    cancelled = True
                    old_client = None
                else:
                    cancelled = False
                    old_client, self._client = self._client, client
                    self._io_error = ""
            if cancelled:
                client.close()
                return
            if old_client is not None:
                old_client.close()
            self._last_error = ""
            self._set_status(
                STATUS_CONNECTED, f"TCP connected · no reader info · {ip}:{port}"
            )
            self._log(
                "WARN",
                f"TCP connected to {ip}:{port}, but the reader did not answer "
                f"the info command ({exc}).",
            )
            return
        except Exception as exc:
            # Never leak the half-open socket on a failed attempt.
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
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

        old_client = None
        with self._lock:
            if generation != self._generation:
                cancelled = True
            else:
                cancelled = False
                old_client, self._client = self._client, client
                self._io_error = ""
        if cancelled:
            client.close()
            return
        if old_client is not None:
            old_client.close()
        self._last_error = ""
        detail = "RRHFOEM04 reader"
        if info_data and len(info_data) >= 17:
            serial = (info_data[14] << 16) | (info_data[15] << 8) | info_data[16]
            detail = f"RRHFOEM04 · S/N {serial:05d}"
        self._set_status(STATUS_CONNECTED, f"{detail} · {ip}:{port}")
        self._log("OK", f"Connected to {detail} at {ip}:{port}.")

    def disconnect(self) -> None:
        self.set_desired(False)
        with self._lock:
            self._generation += 1
            client, self._client = self._client, None
            self._io_error = ""
        if client is not None:
            self._log("INFO", "Disconnected.")
            # Close on a worker thread: the client lock may be held by an
            # in-flight command for up to the socket timeout.
            threading.Thread(target=client.close, daemon=True).start()
        self._set_status(STATUS_DISCONNECTED)

    def handle_connection_lost(self) -> None:
        """Drop a dead client but keep the operator's wish to be connected."""
        with self._lock:
            self._generation += 1
            client, self._client = self._client, None
            self._io_error = ""
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if self.desired:
            # ERROR (not WAITING) so the auto-connector retries: WAITING
            # means "attempt running" and is skipped by the supervisor.
            self._set_status(STATUS_ERROR, "Connection lost — reconnecting…")
            self._log("WARN", "Connection lost — reconnecting…")
        else:
            self._set_status(STATUS_DISCONNECTED)

    def is_alive(self) -> bool:
        """Check the socket without sending anything: readable + empty = dead."""
        sock = self.socket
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
    def _io_fail(self, exc: Exception) -> None:
        if isinstance(exc, _LibTimeout):
            self._io_error = f"no response from NFC reader ({exc})"
        elif isinstance(exc, (ConnectionLostError, ProtocolError, ReaderCommandError)):
            self._io_error = f"NFC reader communication failed: {exc}"
        else:
            self._io_error = f"NFC reader communication failed: {exc}"

    def send_command(self, *cmd_bytes: int, buf_size: int = 64) -> bytes | None:
        """Send one raw command (legacy compat) and return the raw frame.

        The first two bytes are the command code, any remaining bytes are
        the payload.  None on failure; ``io_error`` then says why.
        """
        with self._lock:
            client = self._client
        if client is None:
            self._io_error = "NFC reader is not connected"
            return None
        if len(cmd_bytes) < 2:
            self._io_error = f"Invalid NFC command: {cmd_bytes!r}"
            return None
        cmd = (int(cmd_bytes[0]) << 8) | int(cmd_bytes[1])
        payload = bytes(int(b) & 0xFF for b in cmd_bytes[2:])
        try:
            resp = client.send_command(cmd, payload, retries=0, check_error=False)
        except Exception as exc:
            self._io_fail(exc)
            return None
        self._io_error = ""
        return resp.raw_frame[:buf_size] if buf_size else resp.raw_frame

    def buzzer(self) -> bool:
        """Trigger a short beep on the NFC reader (main-branch compat)."""
        resp = self.send_command(0x04, 0x28, 0x00, 0x00)
        return bool(resp)

    def inventory(self) -> str | None:
        """Scan for a card and return its UID as hex, or None if no card."""
        with self._lock:
            client = self._client
        if client is None:
            self._io_error = "NFC reader is not connected"
            return None
        try:
            uid = client.iso14443a_inventory()
        except Exception as exc:
            self._io_fail(exc)
            return None
        # Library returns None both for "no card in field" (clean) — a
        # communication failure raises instead and lands above.
        self._io_error = ""
        return uid.hex().upper() if uid else None

    def beep(self) -> bool:
        """Trigger the reader buzzer (0xF001). True on success."""
        with self._lock:
            client = self._client
        if client is None:
            self._io_error = "NFC reader is not connected"
            return False
        try:
            client.beep()
        except Exception as exc:
            self._io_fail(exc)
            return False
        self._io_error = ""
        return True

    def reader_info(self) -> str | None:
        """Reader information string, or None on failure."""
        with self._lock:
            client = self._client
        if client is None:
            self._io_error = "NFC reader is not connected"
            return None
        try:
            data = client.get_reader_info()
        except Exception as exc:
            self._io_fail(exc)
            return None
        self._io_error = ""
        if data and len(data) >= 17:
            serial = (data[14] << 16) | (data[15] << 8) | data[16]
            return f"RRHFOEM04 · S/N {serial:05d}"
        return "RRHFOEM04"
