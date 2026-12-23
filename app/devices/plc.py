"""PLC CONTROLLER: Keyence KV PLC over the Host Link protocol.

The protocol itself lives in the vendored ``keyence_kv`` package; this
module only owns the connection lifecycle the UI cares about.
"""

from __future__ import annotations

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

PLC_DEFAULT_IP = "192.168.1.1"
PLC_DEFAULT_PORT = 8501  # Keyence KV Host Link TCP port


class PlcController(Device):
    """Connects OUT to the Keyence KV PLC and keeps the client for later use."""

    NAME = "PLC CONTROLLER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._client = None
        self._lock = threading.Lock()
        self._generation = 0

    @property
    def client(self):
        """The live ``KVClient``, or None. Use it for read/write operations."""
        with self._lock:
            return self._client

    def connect(self, ip: str, port: int = PLC_DEFAULT_PORT) -> None:  # noqa: A003
        ip = ip.strip()
        if not ip:
            self._set_status(STATUS_ERROR, "IP address is empty")
            self._log("ERROR", "Enter the PLC IP address first.")
            return
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._set_status(STATUS_WAITING, f"Connecting to {ip}:{port} …")
        self._log("INFO", f"Connecting to {ip}:{port} …")
        threading.Thread(
            target=self._run_connect, args=(generation, ip, port), daemon=True
        ).start()

    def _run_connect(self, generation: int, ip: str, port: int) -> None:
        try:
            from ..plc import KVClient

            client = KVClient(ip, port, timeout=SOCKET_TIMEOUT, retries=0)
            client.connect()
            model = client.get_model()
        except Exception as exc:  # KVError, OSError, ...
            with self._lock:
                cancelled = generation != self._generation
            if cancelled:
                return
            self._set_status(STATUS_ERROR, str(exc))
            self._log("ERROR", f"Connection to {ip}:{port} failed: {exc}")
            return

        with self._lock:
            if generation != self._generation:
                client.close()
                return
            self._client = client
        self._set_status(STATUS_CONNECTED, f"{model} · {ip}:{port}")
        self._log("OK", f"Connected to {model} at {ip}:{port}.")

    def disconnect(self) -> None:
        with self._lock:
            self._generation += 1
            client, self._client = self._client, None
        if client is not None:
            client.close()
            self._log("INFO", "Disconnected.")
        self._set_status(STATUS_DISCONNECTED)

    # ── Device access used by the testing page ───────────────────────────
    def read_device(self, device: str):
        """Read one PLC device (e.g. ``DM100``). Raises when not connected."""
        client = self.client
        if client is None:
            raise RuntimeError("PLC is not connected")
        return client.read(device)

    def write_device(self, device: str, value) -> None:
        """Write one PLC device. Raises when not connected."""
        client = self.client
        if client is None:
            raise RuntimeError("PLC is not connected")
        client.write(device, value)

    def read_bits(self, device: str, count: int) -> list:
        """Read *count* consecutive bit devices (e.g. ``R0000``, 32)."""
        client = self.client
        if client is None:
            raise RuntimeError("PLC is not connected")
        return client.read_many(device, count)
