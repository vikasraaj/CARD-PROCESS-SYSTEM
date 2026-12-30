"""Device connection layer.

Every device implements the :class:`Device` abstraction (status + log
signals), so the UI depends only on that interface and never on a concrete
driver.  New hardware is added by writing another subclass and registering
it in ``app/ui/devices_modes.py``.
"""

from .base import (
    STATUS_CONNECTED,
    STATUS_DISCONNECTED,
    STATUS_ERROR,
    STATUS_WAITING,
    Device,
)
from .contact import ContactReader
from .laser import LASER_DEFAULT_PORT, LaserController
from .nfc import NFC_DEFAULT_IP, NFC_DEFAULT_PORT, NfcReader
from .plc import (
    PLC_BRIDGE_DEFAULT_IP,
    PLC_BRIDGE_DEFAULT_PORT,
    PLC_DEFAULT_IP,
    PLC_DEFAULT_PORT,
    PlcController,
)

__all__ = [
    "Device",
    "STATUS_CONNECTED",
    "STATUS_DISCONNECTED",
    "STATUS_ERROR",
    "STATUS_WAITING",
    "PlcController",
    "PLC_DEFAULT_IP",
    "PLC_DEFAULT_PORT",
    "PLC_BRIDGE_DEFAULT_IP",
    "PLC_BRIDGE_DEFAULT_PORT",
    "LaserController",
    "LASER_DEFAULT_PORT",
    "NfcReader",
    "NFC_DEFAULT_IP",
    "NFC_DEFAULT_PORT",
    "ContactReader",
]
