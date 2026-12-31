"""Socket transport (TCP or UDP) that frames Keyence KV Host Link messages."""

from __future__ import annotations

import select
import socket
import sys
import time
from typing import Optional

from .kv_errors import KVConnectionError, KVProtocolError, KVTimeoutError

CRLF = b"\r\n"


class SocketTransport:
    """One PLC socket.  Not thread-safe by itself; the client serialises access."""

    def __init__(
        self,
        host: str,
        port: int = 8501,
        *,
        protocol: str = "tcp",
        timeout: float = 5.0,
        connect_timeout: Optional[float] = None,
        keepalive: bool = True,
        keepalive_idle: int = 60,
        keepalive_interval: int = 10,
        keepalive_count: int = 3,
        max_response_bytes: int = 65536,
        encoding: str = "ascii",
    ) -> None:
        self.host = host
        self.port = port
        self.protocol = protocol
        self.timeout = timeout
        self.connect_timeout = timeout if connect_timeout is None else connect_timeout
        self.keepalive = keepalive
        self.keepalive_idle = keepalive_idle
        self.keepalive_interval = keepalive_interval
        self.keepalive_count = keepalive_count
        self.max_response_bytes = max_response_bytes
        self.encoding = encoding
        self._sock: Optional[socket.socket] = None
        self._rx = bytearray()

    @property
    def connected(self) -> bool:
        return self._sock is not None

    # ------------------------------------------------------------------ lifecycle
    def connect(self) -> None:
        """Open the socket if it is not open yet."""
        if self._sock is not None:
            return
        try:
            if self.protocol == "tcp":
                sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
                try:
                    self._configure_tcp(sock)
                except OSError:
                    sock.close()
                    raise
            else:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sock.settimeout(self.timeout)
                    sock.connect((self.host, self.port))
                except OSError:
                    sock.close()
                    raise
        except socket.timeout as exc:
            raise KVTimeoutError(
                f"Timed out connecting to {self.host}:{self.port} ({self.protocol})"
            ) from exc
        except OSError as exc:
            raise KVConnectionError(
                f"Could not connect to {self.host}:{self.port} ({self.protocol}): {exc}"
            ) from exc
        self._sock = sock
        self._rx.clear()

    def close(self) -> None:
        sock, self._sock = self._sock, None
        self._rx.clear()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _configure_tcp(self, sock: socket.socket) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if not self.keepalive:
            return
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        idle = max(1, int(self.keepalive_idle))
        interval = max(1, int(self.keepalive_interval))
        count = max(1, int(self.keepalive_count))
        sio_keepalive_vals = getattr(socket, "SIO_KEEPALIVE_VALS", None)
        if sys.platform == "win32" and sio_keepalive_vals is not None:
            try:
                sock.ioctl(sio_keepalive_vals, (1, idle * 1000, interval * 1000))
            except (OSError, AttributeError, ValueError):
                pass
        for name, value in (
            ("TCP_KEEPIDLE", idle),
            ("TCP_KEEPINTVL", interval),
            ("TCP_KEEPCNT", count),
        ):
            opt = getattr(socket, name, None)
            if opt is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, opt, value)
                except OSError:
                    pass

    # ------------------------------------------------------------------ transaction
    def exchange(self, payload: bytes, *, errors: str = "strict") -> str:
        """Send one framed command and return the response line without CRLF.

        On network or framing errors the socket is closed (TCP) and a KV error is
        raised so that the caller can retry on a fresh connection.
        """
        sock = self._sock
        if sock is None:
            raise KVConnectionError("Transport is not connected")
        try:
            sock.settimeout(self.timeout)
            self._drain(sock)
            if self.protocol == "tcp":
                sock.sendall(payload)
            else:
                sent = sock.send(payload)
                if sent != len(payload):
                    raise KVConnectionError("UDP send sent only part of the command")
            return self._receive_line(sock, errors)
        except KVProtocolError:
            if self.protocol == "tcp":
                self.close()
            else:
                self._rx.clear()
            raise
        except KVConnectionError:
            self.close()
            raise
        except (socket.timeout, TimeoutError) as exc:
            if self.protocol == "tcp":
                # A stream that timed out may contain a late reply; drop the connection.
                self.close()
            else:
                # Datagrams are atomic; a late reply is discarded by the next drain.
                self._rx.clear()
            raise KVTimeoutError(
                f"Timed out after {self.timeout:g}s waiting for {self.host}:{self.port}"
            ) from exc
        except OSError as exc:
            self.close()
            raise KVConnectionError(
                f"Network error talking to {self.host}:{self.port}: {exc}"
            ) from exc

    def _drain(self, sock: socket.socket) -> None:
        """Discard unsolicited or late bytes before sending a new command."""
        while True:
            try:
                readable, _, _ = select.select([sock], [], [], 0)
            except (OSError, ValueError) as exc:
                raise KVConnectionError(f"Socket is not usable: {exc}") from exc
            if not readable:
                return
            try:
                data = sock.recv(4096)
            except (BlockingIOError, InterruptedError, socket.timeout):
                return
            if not data:
                raise KVConnectionError("Connection closed by PLC")

    def _receive_line(self, sock: socket.socket, errors: str) -> str:
        deadline = time.monotonic() + self.timeout
        while True:
            idx = self._rx.find(CRLF)
            if idx >= 0:
                raw = bytes(self._rx[:idx])
                del self._rx[: idx + 2]
                if self._rx:
                    extra = bytes(self._rx[:64])
                    self._rx.clear()
                    raise KVProtocolError(f"Unexpected extra data after response: {extra!r}")
                return self._decode(raw, errors)
            if len(self._rx) > self.max_response_bytes:
                self._rx.clear()
                raise KVProtocolError(
                    f"Response exceeded {self.max_response_bytes} bytes without CRLF"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout("timed out")
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(4096)
            except (BlockingIOError, InterruptedError):
                continue
            if not chunk:
                raise KVConnectionError("Connection closed by PLC")
            self._rx.extend(chunk)

    def _decode(self, raw: bytes, errors: str) -> str:
        try:
            return raw.decode(self.encoding, errors=errors)
        except UnicodeDecodeError as exc:
            raise KVProtocolError(
                f"Response is not valid {self.encoding}: {raw[:64]!r}"
            ) from exc
