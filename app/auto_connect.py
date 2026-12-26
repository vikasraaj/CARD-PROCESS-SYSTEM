"""Automatic device connection supervisor.

Keeps the hardware connected without operator clicks:

- LASER CONTROLLER: the listener is started at launch and kept waiting for
  the laser.  An explicit DISCONNECT stops it (manual intent wins).
- CONTACT READER: connects itself as soon as a PC/SC reader is detected.
- PLC CONTROLLER: connects at launch using the default address (so the
  working mode is always read from the PLC when the software opens), and
  reconnects after a lost link, as long as the operator did not disconnect
  it.
- NFC READER: reconnects after a lost link, as long as the operator did not
  disconnect it.

Checks run on worker threads, one at a time per device, so a slow or
missing device can never freeze the window or pile up overlapping attempts.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer

from .devices import (
    PLC_DEFAULT_IP,
    STATUS_CONNECTED,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    ContactReader,
    Device,
    LaserController,
    NfcReader,
    PlcController,
)

TICK_MS = 2500


class AutoConnector(QObject):
    """Supervises device connections (see the module docstring)."""

    def __init__(
        self,
        plc: PlcController,
        laser: LaserController,
        nfc: NfcReader,
        contact: ContactReader,
        contact_picker=None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plc = plc
        self._laser = laser
        self._nfc = nfc
        self._contact = contact
        self._contact_picker = contact_picker or (lambda readers: readers[0])
        self._busy: set[str] = set()
        self._busy_lock = threading.Lock()
        self._failures: dict[str, int] = {}

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ── Lifecycle ───────────────────────────────────────────────────────
    def start(self) -> None:
        # The laser listener should always be waiting, and the contact
        # reader should attach itself as soon as it is detected.
        if not self._laser.listening:
            self._laser.start(self._laser.port)
        self._contact.set_desired(True)
        # Connect the PLC at launch so the working mode can always be read
        # from the PLC when the software opens.  A manual DISCONNECT still
        # clears `desired` and disarms the automatic retry.
        if not self._plc.desired and self._plc.status == STATUS_DISCONNECTED:
            self._plc.connect(PLC_DEFAULT_IP)
        if not self._nfc.desired and self._nfc.status == STATUS_DISCONNECTED:
            self._nfc.connect("192.168.1.200", 9090)
        self._tick()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    # ── Cycle ───────────────────────────────────────────────────────────
    def _tick(self) -> None:
        self._check_laser()
        self._check_contact()
        self._check_client(self._plc)
        self._check_client(self._nfc)

    def _check_laser(self) -> None:
        if self._laser.desired and not self._laser.listening:
            # Includes ERROR (e.g. port was busy): start() dedupes its
            # error log, so retrying each tick is quiet and recovers as
            # soon as the port frees up.
            self._laser.start(self._laser.port)

    def _check_contact(self) -> None:
        if not self._contact.desired:
            return

        def worker() -> None:
            readers = ContactReader.list_readers()
            status = self._contact.status

            if not readers:
                if status == STATUS_CONNECTED:
                    self._contact.handle_connection_lost()
                return

            current = self._contact.reader_name
            target = current if current in readers else self._contact_picker(readers)
            if not target:
                return
            if status == STATUS_CONNECTED and target == current:
                return
            if status == STATUS_WAITING:
                return
            if status == STATUS_CONNECTED:
                self._contact.handle_connection_lost()
            self._contact.connect(target)

        self._run("CONTACT READER", worker)

    def _check_client(self, device: Device) -> None:
        if not device.desired or device.status == STATUS_WAITING:
            return
        if device.status in (STATUS_DISCONNECTED, STATUS_ERROR):
            self._run(device.NAME, device.reconnect)
        elif device.status == STATUS_CONNECTED:
            self._run(device.NAME, lambda: self._verify(device))

    def _verify(self, device: Device) -> None:
        """Liveness check; two failures in a row count as a lost link."""
        if device.is_alive():
            self._failures[device.NAME] = 0
            return
        count = self._failures.get(device.NAME, 0) + 1
        self._failures[device.NAME] = count
        if count >= 2:
            self._failures[device.NAME] = 0
            device.handle_connection_lost()

    # ── Worker helper ───────────────────────────────────────────────────
    def _run(self, key: str, fn) -> None:
        with self._busy_lock:
            if key in self._busy:
                return
            self._busy.add(key)

        def worker() -> None:
            try:
                fn()
            finally:
                with self._busy_lock:
                    self._busy.discard(key)

        threading.Thread(target=worker, daemon=True).start()
