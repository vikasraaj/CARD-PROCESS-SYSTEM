"""LASER CONTROLLER: TCP server the laser software connects to.

As in the existing Card Perso System, the laser software dials in to this
PC.  The IP field on the card is reference-only (this PC's address); the
port is what matters.
"""

from __future__ import annotations

import socket
import threading

from PyQt6.QtCore import QObject

from .base import (
    STATUS_CONNECTED,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    Device,
)

LASER_DEFAULT_PORT = 1000


class LaserController(Device):
    """Listens on a port and tracks the laser client connection."""

    NAME = "LASER CONTROLLER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server: socket.socket | None = None
        self._clients: list[socket.socket] = []
        self._running = False
        self._port = LASER_DEFAULT_PORT
        self._lock = threading.Lock()
        self._last_error = ""

    def start(self, port: int) -> None:
        self.stop(quiet=True)
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("", int(port)))
            server.listen(4)
            server.settimeout(0.5)
        except OSError as exc:
            self._set_status(STATUS_ERROR, str(exc))
            # Auto-retries must not flood the log: report a message once.
            if str(exc) != self._last_error:
                self._last_error = str(exc)
                self._log("ERROR", f"Could not listen on port {port}: {exc}")
            return

        with self._lock:
            self._server = server
            self._running = True
            self._port = int(port)
            self._last_error = ""
        self.set_desired(True)
        threading.Thread(target=self._accept_loop, args=(server,), daemon=True).start()
        self._set_status(STATUS_WAITING, f"Listening on port {port}")
        self._log("INFO", f"Listening on port {port} — waiting for the laser to connect.")

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._server is not None

    @property
    def port(self) -> int:
        return self._port

    def _accept_loop(self, server: socket.socket) -> None:
        # Bound to the server socket this thread was started for: after a
        # restart a stale loop must exit instead of accepting on the new
        # server alongside the new loop.
        while True:
            with self._lock:
                if not self._running or self._server is not server:
                    break
            try:
                client, addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            client.settimeout(0.5)
            with self._lock:
                self._clients.append(client)
                port = self._port
            self._set_status(STATUS_CONNECTED, f"Laser connected from {addr[0]}:{addr[1]}")
            self._log("OK", f"Laser connected from {addr[0]}:{addr[1]} (port {port}).")
            threading.Thread(
                target=self._watch_client, args=(client, addr), daemon=True
            ).start()

    def _watch_client(self, client: socket.socket, addr: tuple) -> None:
        try:
            while True:
                with self._lock:
                    if not self._running:
                        break
                try:
                    data = client.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break
        finally:
            with self._lock:
                try:
                    self._clients.remove(client)
                except ValueError:
                    pass
                remaining = len(self._clients)
                running = self._running
                port = self._port
            try:
                client.close()
            except OSError:
                pass
            # Only report a disconnect the laser caused itself; a stop() /
            # restart closing clients on purpose already logs its own line.
            if running:
                self._log("INFO", f"Laser disconnected ({addr[0]}:{addr[1]}).")
                if remaining == 0:
                    self._set_status(STATUS_WAITING, f"Listening on port {port}")

    def stop(self, quiet: bool = False) -> None:
        with self._lock:
            self._running = False
            server, self._server = self._server, None
            clients, self._clients = self._clients, []
        for sock in ([server] if server else []) + clients:
            try:
                sock.close()
            except OSError:
                pass
        if not quiet:
            self.set_desired(False)
            self._log("INFO", "Laser server stopped.")
            self._set_status(STATUS_DISCONNECTED)

    def disconnect(self) -> None:
        self.stop()

    def send(self, text: str) -> tuple[bool, str]:
        """Send raw text to the (most recently connected) laser client.

        Returns (ok, detail).  Used by the testing page's print test.
        Only the newest connection is addressed: broadcasting a print
        job to every accepted socket could mark twice if a stale
        second connection is lingering.
        """
        with self._lock:
            client = self._clients[-1] if self._clients else None
        if client is None:
            return False, "laser is not connected"
        payload = text.encode("utf-8")
        try:
            client.sendall(payload)
        except OSError as exc:
            with self._lock:
                try:
                    self._clients.remove(client)
                except ValueError:
                    pass
            try:
                client.close()
            except OSError:
                pass
            return False, str(exc) or "send failed"
        return True, "sent to laser"
