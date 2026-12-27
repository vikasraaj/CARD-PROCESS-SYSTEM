"""CONTACT READER: PC/SC smart-card reader via pyscard."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject

from .base import (
    STATUS_CONNECTED,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    Device,
)


class ContactReader(Device):
    """Wraps one PC/SC reader and its card connection (pyscard)."""

    NAME = "CONTACT READER"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._reader_name = ""
        self._connection = None
        self._lock = threading.Lock()
        # Bumped on every connect/disconnect so a slow connect thread can
        # never publish (resurrect) a connection after DISCONNECT.
        self._generation = 0
        self._last_error = ""
        self._io_error = ""

    @property
    def io_error(self) -> str:
        """Why the last card access failed ('' when it did not)."""
        return self._io_error

    # ── Enumeration ──────────────────────────────────────────────────────
    @staticmethod
    def list_readers() -> list[str]:
        """Names of the currently attached PC/SC readers ([] if none)."""
        try:
            from smartcard.System import readers

            return [str(reader) for reader in readers()]
        except Exception:
            return []

    @property
    def reader_name(self) -> str:
        return self._reader_name

    @property
    def connection(self):
        """The open pyscard CardConnection, or None."""
        with self._lock:
            return self._connection

    # ── Connection ───────────────────────────────────────────────────────
    def connect(self, reader_name: str) -> None:  # noqa: A003
        if not reader_name:
            self._set_status(STATUS_ERROR, "No reader selected")
            self._log("ERROR", "Select a contact reader first.")
            return
        self.set_desired(True)
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._set_status(STATUS_WAITING, f"Opening {reader_name} …")
        threading.Thread(
            target=self._run_connect, args=(generation, reader_name), daemon=True
        ).start()

    def _run_connect(self, generation: int, reader_name: str) -> None:
        try:
            from smartcard.Exceptions import NoCardException
            from smartcard.System import readers

            reader = next((r for r in readers() if str(r) == reader_name), None)
            if reader is None:
                raise RuntimeError("Reader is no longer attached")

            connection = reader.createConnection()
            try:
                connection.connect()
                detail = "Reader connected · card present"
                level, message = "OK", f"Connected to {reader_name} (card present)."
            except NoCardException:
                # The reader itself is fine; there is just no card in the slot.
                connection = None
                detail = "Reader ready · no card"
                level, message = "WARN", f"{reader_name} connected, but no card is inserted."
        except Exception as exc:
            with self._lock:
                cancelled = generation != self._generation
            if cancelled:
                return
            self._set_status(STATUS_ERROR, str(exc))
            # Auto-retries must not flood the log: report a message once.
            if str(exc) != self._last_error:
                self._last_error = str(exc)
                self._log("ERROR", f"Could not open {reader_name}: {exc}")
            return

        old_connection = None
        with self._lock:
            if generation != self._generation:
                cancelled = True
            else:
                cancelled = False
                old_connection, self._connection = self._connection, connection
                self._reader_name = reader_name
                self._last_error = ""
                self._io_error = ""
        if cancelled:
            if connection is not None:
                try:
                    connection.disconnect()
                except Exception:
                    pass
            return
        if old_connection is not None and old_connection is not connection:
            try:
                old_connection.disconnect()
            except Exception:
                pass
        self._set_status(STATUS_CONNECTED, detail)
        self._log(level, message)

    def disconnect(self) -> None:
        self.set_desired(False)
        with self._lock:
            self._generation += 1  # cancel any in-flight connect thread
            connection, self._connection = self._connection, None
            self._io_error = ""
        if connection is not None:
            try:
                connection.disconnect()
            except Exception:
                pass
            self._log("INFO", "Disconnected.")
        self._set_status(STATUS_DISCONNECTED)

    def handle_connection_lost(self) -> None:
        """Close a dead card connection; auto-reconnect may open it again."""
        with self._lock:
            connection, self._connection = self._connection, None
            self._io_error = ""
        if connection is not None:
            try:
                connection.disconnect()
            except Exception:
                pass
        self._set_status(STATUS_DISCONNECTED)

    # ── Card access used by the testing page ─────────────────────────────
    def get_atr(self) -> str | None:
        """The seated card's ATR as hex, or None when no card is connected.

        ``io_error`` distinguishes a failed card access (card removed /
        communication error) from the normal no-card state.
        """
        with self._lock:
            connection = self._connection
            reader_name = self._reader_name
        if connection is None and reader_name:
            try:
                from smartcard.System import readers as pcsc_readers

                for r in pcsc_readers():
                    if str(r) == reader_name:
                        connection = r.createConnection()
                        with self._lock:
                            self._connection = connection
                        break
            except Exception:
                connection = None
        if connection is None:
            self._io_error = ""
            return None
        try:
            connection.connect()
            atr = " ".join(f"{byte:02X}" for byte in connection.getATR())
        except Exception as exc:
            msg = str(exc).lower()
            if "0x80100069" in msg or "removed" in msg or "no smart card" in msg:
                self._io_error = ""
            else:
                self._io_error = f"Contact reader communication failed: {exc}"
            return None
        self._io_error = ""
        return atr
