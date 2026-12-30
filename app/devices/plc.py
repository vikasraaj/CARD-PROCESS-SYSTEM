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

# Optional HOST LINK bridge (C++ EXE, see hostlink_bridge/): when enabled
# via CPS_PLC_VIA_BRIDGE=1 / --plc-bridge, CPS connects to the bridge at
# 127.0.0.1:2000 and the bridge relays to the PLC at PLC_DEFAULT_IP:8501.
PLC_BRIDGE_DEFAULT_IP = "127.0.0.1"
PLC_BRIDGE_DEFAULT_PORT = 2000


class PlcController(Device):
    """Connects OUT to the Keyence KV PLC and keeps the client for later use."""

    NAME = "PLC CONTROLLER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._client = None
        self._lock = threading.Lock()
        self._generation = 0
        self._address: tuple[str, int] | None = None
        self._last_error = ""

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
        # Requested PLC address is kept for reconnects; the actual socket
        # target is the HOST LINK bridge when that routing is enabled.
        self._address = (ip, port)
        from ..plc.bridge import PLC_BRIDGE_NAME, plc_endpoint

        host, target_port, via_bridge = plc_endpoint(ip, port)
        self.set_desired(True)
        with self._lock:
            self._generation += 1
            generation = self._generation
        if via_bridge:
            self._set_status(STATUS_WAITING, f"Connecting via {PLC_BRIDGE_NAME} …")
            self._log("INFO", f"Connecting to PLC via {PLC_BRIDGE_NAME} …")
        else:
            self._set_status(STATUS_WAITING, f"Connecting to {host}:{target_port} …")
            self._log("INFO", f"Connecting to {host}:{target_port} …")
        threading.Thread(
            target=self._run_connect,
            args=(generation, host, target_port, via_bridge),
            daemon=True,
        ).start()

    def reconnect(self) -> None:
        """Retry the last address after a lost connection."""
        if self._address is not None:
            self.connect(*self._address)

    def _run_connect(
        self, generation: int, ip: str, port: int, via_bridge: bool = False
    ) -> None:
        client = None
        try:
            from ..plc import KVClient

            client = KVClient(ip, port, timeout=SOCKET_TIMEOUT, retries=0)
            client.connect()
            model = client.get_model()
        except Exception as exc:  # KVError, OSError, ...
            # Never leak the half-open socket: auto-retry would otherwise
            # pile up orphan TCP connections to the PLC.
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
        if cancelled:
            client.close()
            return
        if old_client is not None:
            old_client.close()
        self._last_error = ""
        if via_bridge:
            from ..plc.bridge import PLC_BRIDGE_NAME

            self._set_status(STATUS_CONNECTED, f"{model} · via {PLC_BRIDGE_NAME}")
            self._log("OK", f"Connected to {model} via {PLC_BRIDGE_NAME}.")
        else:
            self._set_status(STATUS_CONNECTED, f"{model} · {ip}:{port}")
            self._log("OK", f"Connected to {model} at {ip}:{port}.")

    def handle_connection_lost(self) -> None:
        """Drop a dead client but keep the operator's wish to be connected."""
        with self._lock:
            self._generation += 1
            client, self._client = self._client, None
        if client is not None:
            client.close()
        if self.desired:
            # ERROR (not WAITING): WAITING means "connect attempt running"
            # for the auto-connector, which would never retry from WAITING.
            # ERROR lets the supervisor reconnect on its next tick.
            self._set_status(STATUS_ERROR, "Connection lost — reconnecting…")
            self._log("WARN", "Connection lost — reconnecting…")
        else:
            self._set_status(STATUS_DISCONNECTED)

    def is_alive(self) -> bool:
        """Cheap liveness check: read one always-present device."""
        try:
            self.read_device("DM0")
            return True
        except Exception:
            return False

    def disconnect(self) -> None:
        self.set_desired(False)
        with self._lock:
            self._generation += 1
            client, self._client = self._client, None
        if client is not None:
            self._log("INFO", "Disconnected.")
            # Close on a worker thread: KVClient.close() waits for the
            # client lock, which an in-flight exchange may hold for up to
            # the socket timeout — disconnect must not freeze the GUI.
            threading.Thread(target=client.close, daemon=True).start()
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

    def read_many(self, device: str, count: int) -> list:
        """Read *count* consecutive devices (e.g. ``DM10.L``, 2)."""
        client = self.client
        if client is None:
            raise RuntimeError("PLC is not connected")
        return client.read_many(device, count)

    def write_many(self, device: str, values) -> None:
        """Write consecutive devices in one request (e.g. ``DM20.L``, 2)."""
        client = self.client
        if client is None:
            raise RuntimeError("PLC is not connected")
        client.write_many(device, values)
