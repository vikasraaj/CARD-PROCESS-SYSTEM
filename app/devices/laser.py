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
            self._log("ERROR", f"Could not listen on port {port}: {exc}")
            return

        with self._lock:
            self._server = server
            self._running = True
            self._port = int(port)
        self.set_desired(True)
        threading.Thread(target=self._accept_loop, daemon=True).start()
        self._set_status(STATUS_WAITING, f"Listening on port {port}")
        self._log("INFO", f"Listening on port {port} — waiting for the laser to connect.")

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._server is not None

    @property
    def port(self) -> int:
        return self._port

    def _accept_loop(self) -> None:
        while True:
            with self._lock:
                if not self._running or self._server is None:
                    break
                server = self._server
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
            self._log("INFO", f"Laser disconnected ({addr[0]}:{addr[1]}).")
            if remaining == 0 and running:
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
        """Send raw text to the connected laser client(s).

        Returns (ok, detail).  Used by the testing page's print test.
        """
        with self._lock:
            clients = list(self._clients)
        if not clients:
            return False, "laser is not connected"
        payload = text.encode("utf-8")
        sent = 0
        last_error = ""
        for client in clients:
            try:
                client.sendall(payload)
                sent += 1
            except OSError as exc:
                last_error = str(exc)
        if sent == 0:
            return False, last_error or "send failed"
        return True, f"sent to {sent} laser connection(s)"
