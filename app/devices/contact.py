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
        self._set_status(STATUS_WAITING, f"Opening {reader_name} …")
        threading.Thread(
            target=self._run_connect, args=(reader_name,), daemon=True
        ).start()

    def _run_connect(self, reader_name: str) -> None:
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
            self._set_status(STATUS_ERROR, str(exc))
            self._log("ERROR", f"Could not open {reader_name}: {exc}")
            return

        with self._lock:
            self._reader_name = reader_name
            self._connection = connection
        self._set_status(STATUS_CONNECTED, detail)
        self._log(level, message)

    def disconnect(self) -> None:
        self.set_desired(False)
        with self._lock:
            connection, self._connection = self._connection, None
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
        if connection is not None:
            try:
                connection.disconnect()
            except Exception:
                pass
        self._set_status(STATUS_DISCONNECTED)

    # ── Card access used by the testing page ─────────────────────────────
    def get_atr(self) -> str | None:
        """The seated card's ATR as hex, or None when no card is connected."""
        with self._lock:
            connection = self._connection
        if connection is None:
            return None
        try:
            return " ".join(f"{byte:02X}" for byte in connection.getATR())
        except Exception:
            return None
