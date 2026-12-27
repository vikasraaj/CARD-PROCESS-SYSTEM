"""ATR parameters via the vendored SCR3310 V2 library (extended ATR).

Used by the PARAMETER button on the CONTACT READER card.  Everything
here runs on a worker thread (the caller owns threading): the reader is
opened, queried/changed and closed inside these functions, and each
field degrades independently instead of raising, so one failed query
(e.g. no card inserted, or CCID escape commands disabled in the
registry) never blanks the whole popup.

Settings that can be *changed* on the reader: operating mode
(ISO/EMV/SYNCHRONOUS), enabled voltage classes, clock divisor
(frequency) and ETU — baud speed is derived as ``clock / ETU``.  The
card's ATR bytes and negotiated protocol (T0/T1) are read-only facts
about the inserted card.

Reliability: applying settings writes only the fields the caller says
changed; if a write fails midway, fields already changed are rolled
back to the supplied snapshot (best effort) and the caller re-reads the
reader to verify actual values.  The software also keeps the current
settings and the factory defaults (``DEFAULT_SETTINGS``) persistently
(see :func:`load_kept_settings` / :func:`save_kept_settings`) so they
survive restarts.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .devices.contact import ContactReader


class _ExistingConnectionReader:
    """SCR3310V2Reader-shaped adapter over an already-open pyscard connection.

    The app's main contact connection often already holds the reader;
    opening a second (direct) connection then fails.  Escapes via
    ``connection.control()`` on that existing handle avoid the collision
    entirely, and ATR/protocol come from the same connection.  The
    adapter never closes the caller's connection.
    """

    def __init__(self, connection) -> None:
        self._connection = connection

    def _escape(self, payload: bytes) -> bytes:
        import platform

        import smartcard.scard as scard

        from .extended_atr.constants import (
            IOCTL_CCID_ESCAPE_CODE_PCSC_LITE,
            IOCTL_CCID_ESCAPE_CODE_WINDOWS,
        )

        code = (
            IOCTL_CCID_ESCAPE_CODE_WINDOWS
            if platform.system().lower() == "windows"
            else IOCTL_CCID_ESCAPE_CODE_PCSC_LITE
        )
        ioctl = int(scard.SCARD_CTL_CODE(code))
        return bytes(self._connection.control(ioctl, list(payload)))

    # Card facts ------------------------------------------------------------
    def get_card_status(self):
        atr = bytes(self._connection.getATR() or b"")
        return ("", 0, int(self._connection.getProtocol() or 0), atr)

    # Escapes (mirroring app.extended_atr.SCR3310V2Reader) -------------------
    def get_mode(self):
        from .extended_atr.constants import EscapeCommand, ReaderMode

        resp = self._escape(bytes([int(EscapeCommand.CONTACT_GETMODE)]))
        return ReaderMode(resp[0])

    def set_mode(self, mode) -> None:
        from .extended_atr.constants import EscapeCommand

        self._escape(bytes([int(EscapeCommand.CONTACT_SETMODE), int(mode)]))

    def get_power_up_settings(self):
        from .extended_atr.constants import EscapeCommand, PowerUpSubCommand
        from .extended_atr.models import PowerUpSettings

        resp = self._escape(
            bytes([int(EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE), int(PowerUpSubCommand.GET_ALL)])
        )
        return PowerUpSettings.from_bytes(resp)

    def set_voltage_classes(self, classes) -> None:
        from .extended_atr.constants import EscapeCommand, PowerUpSubCommand

        mask = int(classes)
        if mask == 0:
            raise ValueError("At least one voltage class (A, B, or C) should be enabled.")
        self._escape(
            bytes([int(EscapeCommand.CONTACT_GET_SET_POWERUPSEQUENCE),
                   int(PowerUpSubCommand.SET_VOLTAGE_MASK), mask])
        )

    def get_clock_divisor(self):
        from .extended_atr.constants import ClockDivisor, EscapeCommand

        resp = self._escape(bytes([int(EscapeCommand.CONTACT_GET_SET_CLK_FREQUENCY), 0xFF]))
        try:
            return ClockDivisor(resp[0])
        except ValueError:
            return resp[0]

    def get_clock_frequency_mhz(self) -> float:
        div = self.get_clock_divisor()
        value = int(div)
        if value == 0:
            raise ValueError("Reader returned invalid clock divisor 0.")
        return round(48.0 / value, 2) if not hasattr(div, "frequency_mhz") else float(div.frequency_mhz)

    def set_clock_divisor(self, divisor) -> None:
        from .extended_atr.constants import ClockDivisor, EscapeCommand

        self._escape(bytes([int(EscapeCommand.CONTACT_GET_SET_CLK_FREQUENCY), int(ClockDivisor(int(divisor)))]))

    def get_etu(self) -> int:
        import struct

        from .extended_atr.constants import EscapeCommand

        resp = self._escape(bytes([int(EscapeCommand.CONTACT_GET_SET_ETU), 0x00]))
        return struct.unpack(">I", bytes(resp[:4]))[0]

    def set_etu(self, etu) -> int:
        import struct

        from .extended_atr.constants import EscapeCommand

        resp = self._escape(
            bytes([int(EscapeCommand.CONTACT_GET_SET_ETU), 0x01]) + struct.pack(">I", int(etu))
        )
        return struct.unpack(">I", bytes(resp[:4]))[0]

_PROTOCOLS = {0: "None (no card)", 1: "T0", 2: "T1", 3: "T0 / T1", 4: "RAW", 8: "T15"}

#: Factory-default editable settings (ISO mode, all voltage classes,
#: 4.8 MHz clock (÷10), ETU 372).  Always kept by the software.
DEFAULT_SETTINGS: dict = {
    "reader_mode_value": 0,
    "voltage_mask": 0x07,
    "clock_divisor": 10,
    "etu": 372,
}

_STORE_FILENAME = "atr_parameters_store.json"


def _store_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    try:
        from PyQt6.QtCore import QStandardPaths

        base = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
    except Exception:
        base = ""
    if base:
        return Path(base) / _STORE_FILENAME
    return Path.home() / ".card-process-system" / _STORE_FILENAME


def load_kept_settings(path=None) -> dict:
    """Return {"current": settings|None, "defaults": DEFAULT_SETTINGS}."""
    store = _store_path(path)
    current = None
    try:
        data = json.loads(store.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("current"), dict):
            current = data["current"]
    except Exception:
        current = None
    return {"current": current, "defaults": dict(DEFAULT_SETTINGS)}


def save_kept_settings(current: dict, path=None) -> Path:
    """Persist the current settings (defaults are always the factory set)."""
    store = _store_path(path)
    store.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "current": current,
        "defaults": dict(DEFAULT_SETTINGS),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    store.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return store


def _unavailable(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return f"Unavailable ({text})"


def _is_no_card(exc: Exception) -> bool:
    text = str(exc).lower()
    return (
        "no smart card" in text
        or "requires a smart card" in text
        or "has been removed" in text
        or "card not present" in text
        or "no card" in text
    )


def _short_error(exc: Exception) -> str:
    """Short, readable field text for card-connection failures."""
    text = str(exc)
    low = text.lower()
    if _is_no_card(exc):
        return "No ATR (no card inserted)"
    if "escape" in low:
        return "Unavailable (escape commands disabled)"
    if "scardconnect" in low or "scardreconnect" in low or "busy" in low:
        return "Unavailable (reader connection failed - card may be in use or absent)"
    if "failed to get status" in low or "get status" in low:
        return "Unavailable (could not read card status - card may be absent)"
    return _unavailable(exc) if len(text) <= 90 else f"Unavailable ({text[:87]}...)"


def parse_supported_protocols(atr: bytes) -> str:
    """Protocols offered by the card, parsed from the ATR interface bytes.

    Each TD byte's low nibble is a protocol number (0=T0, 1=T1, 2=T15);
    if the ATR carries no TD byte the card implicitly offers T0.
    Returns e.g. ``"T0"``, ``"T1"`` or ``"T0, T1"`` ("Unknown" if the
    ATR is missing/truncated).
    """
    if not atr or len(atr) < 2:
        return "Unknown"
    names = {0: "T0", 1: "T1", 2: "T15"}
    protocols: list[str] = []
    y = atr[1] >> 4  # Y1: TA/TB/TC/TD presence flags of the first group
    index = 2
    seen_td = False
    while True:
        if y & 0x08:  # TAi
            index += 1
        if y & 0x04:  # TBi
            index += 1
        if y & 0x02:  # TCi
            index += 1
        if not (y & 0x01):  # no TDi -> no further interface bytes
            break
        if index >= len(atr):
            return "Unknown"
        td = atr[index]
        seen_td = True
        name = names.get(td & 0x0F, f"T{td & 0x0F}")
        if name not in protocols:
            protocols.append(name)
        index += 1
        y = td >> 4  # next group's presence flags
        if y == 0:
            break
    return ", ".join(protocols) if seen_td else "T0"


def voltage_text(mask: int) -> str:
    parts = []
    if mask & 0x01:
        parts.append("5V (Class A)")
    if mask & 0x02:
        parts.append("3V (Class B)")
    if mask & 0x04:
        parts.append("1.8V (Class C)")
    return ", ".join(parts) if parts else "None enabled"


def _make_reader(reader_factory):
    if reader_factory is None:
        from .extended_atr import SCR3310V2Reader as reader_factory  # lazy: PC/SC only when used

    return reader_factory()


def _read_atr_settings_impl(reader_name: str | None = None, reader_factory=None, card_atr: bytes | None = None, card_protocol: int | None = None, connection=None) -> dict:
    """Read current ATR/card info + reader settings. Never raises.

    Returns a dict with display strings (``atr_info``, ``protocol``,
    ``reader_mode``, ``voltage``, ``frequency``, ``baud``) plus the raw
    editable values (``reader_mode_value``, ``voltage_mask``,
    ``clock_divisor``, ``frequency_mhz``, ``etu``, ``baud_bps``);
    unavailable pieces are ``None`` with an explanatory display string.
    """
    result: dict = {
        "atr_info": "Unavailable",
        "supported_protocol": "Unavailable",
        "protocol": "Unavailable",
        "reader_mode": "Unavailable",
        "reader_mode_value": None,
        "voltage": "Unavailable",
        "voltage_mask": None,
        "frequency": "Unavailable",
        "frequency_mhz": None,
        "clock_divisor": None,
        "etu": None,
        "baud": "Unavailable",
        "baud_bps": None,
    }
    reader = None
    try:
        if connection is not None:
            # Reuse the app's already-open connection (no second connect).
            reader = _ExistingConnectionReader(connection)
        else:
            reader = _make_reader(reader_factory)
            try:
                reader.connect(reader_name or None, direct=True)
            except Exception as exc:
                for key in ("reader_mode", "voltage", "frequency", "baud"):
                    result[key] = _unavailable(exc)
                if card_atr:
                    result["atr_info"] = bytes(card_atr).hex(" ").upper()
                    result["supported_protocol"] = parse_supported_protocols(bytes(card_atr))
                    result["protocol"] = (
                        _PROTOCOLS.get(int(card_protocol), f"Unknown ({card_protocol})")
                        if card_protocol is not None
                        else "Unavailable"
                    )
                else:
                    result["atr_info"] = _short_error(exc)
                    result["supported_protocol"] = result["atr_info"]
                    result["protocol"] = _short_error(exc)
                return result

        # Operating mode (escape, direct connection).
        try:
            mode = reader.get_mode()
            result["reader_mode"] = mode.name
            result["reader_mode_value"] = int(mode)
        except Exception as exc:
            result["reader_mode"] = _unavailable(exc)

        # Voltage classes (escape, direct connection).
        try:
            mask = int(reader.get_power_up_settings().voltage_classes)
            result["voltage_mask"] = mask
            result["voltage"] = voltage_text(mask)
        except Exception as exc:
            result["voltage"] = _unavailable(exc)

        # Clock frequency/divisor + ETU -> baud (escapes, direct).
        frequency_mhz = None
        try:
            divisor = reader.get_clock_divisor()
            result["clock_divisor"] = int(divisor)
            frequency_mhz = float(reader.get_clock_frequency_mhz())
            result["frequency_mhz"] = frequency_mhz
            result["frequency"] = f"{frequency_mhz:g} MHz"
        except Exception as exc:
            result["frequency"] = _unavailable(exc)
        try:
            etu = int(reader.get_etu())
            result["etu"] = etu
            if frequency_mhz is not None and etu > 0:
                baud = int(round(frequency_mhz * 1_000_000 / etu))
                result["baud_bps"] = baud
                result["baud"] = f"{baud} bps"
            else:
                result["baud"] = _unavailable(ValueError("clock/ETU unavailable"))
        except Exception as exc:
            result["baud"] = _unavailable(exc)

        # ATR + negotiated protocol.  Prefer the already-open main
        # connection's ATR/protocol when the caller supplies them: a
        # second SCardConnect/reconnect fails while the app's own
        # contact connection holds the reader.  Otherwise query card
        # status on the direct connection first, and only power the
        # card up (reconnect) when that succeeded but returned no ATR.
        if card_atr:
            result["atr_info"] = bytes(card_atr).hex(" ").upper()
            result["supported_protocol"] = parse_supported_protocols(bytes(card_atr))
            if card_protocol is not None:
                result["protocol"] = _PROTOCOLS.get(
                    int(card_protocol), f"Unknown ({card_protocol})"
                )
            else:
                result["protocol"] = "Unavailable"
            return result
        atr, protocol, status_error = b"", 0, None
        try:
            _name, _state, protocol, atr = reader.get_card_status()
        except Exception as exc:
            status_error = exc
        if not atr and status_error is None and connection is None:
            try:
                reader.reconnect(direct=False)
                _name, _state, protocol, atr = reader.get_card_status()
            except Exception as exc:
                status_error = exc
        if atr:
            result["atr_info"] = atr.hex(" ").upper()
            result["supported_protocol"] = parse_supported_protocols(atr)
            result["protocol"] = _PROTOCOLS.get(int(protocol), f"Unknown ({protocol})")
        elif status_error is not None and not _is_no_card(status_error):
            result["atr_info"] = _short_error(status_error)
            result["supported_protocol"] = result["atr_info"]
            result["protocol"] = _short_error(status_error)
        else:
            result["atr_info"] = "No ATR (no card inserted)"
            result["supported_protocol"] = result["atr_info"]
            result["protocol"] = _PROTOCOLS.get(int(protocol), "None (no card)")
        return result
    except Exception as exc:  # reader construction itself failed
        for key in ("atr_info", "supported_protocol", "protocol", "reader_mode", "voltage", "frequency", "baud"):
            result[key] = _unavailable(exc)
        return result
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass


def _apply_atr_settings_impl(settings: dict, reader_name: str | None = None, reader_factory=None, snapshot: dict | None = None, connection=None, protocol_reconnect=None) -> dict:
    """Write editable settings to the reader. Returns {field: error} ({} = OK).

    Recognised keys: ``reader_mode_value`` (int), ``voltage_mask``
    (int, at least one class), ``clock_divisor`` (int), ``etu`` (int).
    Missing/None keys are left unchanged.  Writes run in a fixed order
    and stop at the first failure; fields already changed are then
    rolled back to ``snapshot`` values (best effort, reported under
    ``rollback_<field>``).  Never raises.
    """
    errors: dict[str, str] = {}
    steps = (
        ("reader_mode", "reader_mode_value", lambda r, v: r.set_mode(v)),
        ("voltage", "voltage_mask", lambda r, v: r.set_voltage_classes(v)),
        ("frequency", "clock_divisor", lambda r, v: r.set_clock_divisor(v)),
        ("etu", "etu", lambda r, v: r.set_etu(v)),
    )
    reader = None
    try:
        if connection is not None:
            reader = _ExistingConnectionReader(connection)
        else:
            reader = _make_reader(reader_factory)
            reader.connect(reader_name or None, direct=True)
    except Exception as exc:
        return {"connect": str(exc)}
    def _set_protocol(reader, proto: str) -> int:
        """Renegotiate the card connection to T0/T1; return active mask."""
        mask = 1 if proto == "T0" else 2
        if protocol_reconnect is not None:
            return int(protocol_reconnect(mask))
        if connection is not None:
            connection.reconnect(protocol=mask)
            return int(connection.getProtocol())
        # Extended-library connection: reconnect preferring this protocol.
        return int(reader._transport.reconnect(direct=False, preferred_protocols=mask))

    applied: list[tuple[str, str, object]] = []  # (error key, settings key, new value)
    try:
        for error_key, settings_key, setter in steps:
            value = settings.get(settings_key)
            if value is None:
                continue
            try:
                setter(reader, int(value))
                applied.append((error_key, settings_key, int(value)))
            except Exception as exc:
                errors[error_key] = str(exc)
                break  # stop: do not pile further changes onto a failed write
        if not errors and settings.get("protocol") in ("T0", "T1"):
            try:
                active = _set_protocol(reader, settings["protocol"])
                applied.append(("protocol", "protocol", settings["protocol"]))
                if active not in (0, 1 if settings["protocol"] == "T0" else 2):
                    errors["protocol"] = (
                        f"reader negotiated {active} instead of {settings['protocol']}"
                    )
            except Exception as exc:
                errors["protocol"] = str(exc)
        if errors and snapshot:
            setters = {key: fn for _ek, key, fn in steps}
            for error_key, settings_key, _new in reversed(applied):
                old = snapshot.get(settings_key)
                if old is None:
                    continue
                try:
                    if settings_key == "protocol":
                        _set_protocol(reader, str(old))
                    else:
                        setters[settings_key](reader, int(old))
                except Exception as exc:
                    errors[f"rollback_{error_key}"] = str(exc)
    finally:
        if connection is None:
            try:
                reader.close()
            except Exception:
                pass
    return errors



def read_atr_settings(reader_name: str | None = None, reader_factory=None, card_atr: bytes | None = None, card_protocol: int | None = None, connection=None) -> dict:
    """Serialized wrapper: PC/SC native calls must not race other threads."""
    with ContactReader._list_lock:
        return _read_atr_settings_impl(
            reader_name, reader_factory=reader_factory,
            card_atr=card_atr, card_protocol=card_protocol, connection=connection,
        )


def apply_atr_settings(settings: dict, reader_name: str | None = None, reader_factory=None, snapshot: dict | None = None, connection=None, protocol_reconnect=None) -> dict:
    """Serialized wrapper: PC/SC native calls must not race other threads."""
    with ContactReader._list_lock:
        return _apply_atr_settings_impl(settings, reader_name, reader_factory=reader_factory, snapshot=snapshot, connection=connection, protocol_reconnect=protocol_reconnect)

# Backwards-compatible simple reader used by earlier callers/tests.
def read_atr_parameters(reader_name: str | None = None, reader_factory=None, **kwargs) -> dict[str, str]:
    """Display-string-only view of :func:`read_atr_settings`."""
    full = read_atr_settings(reader_name, reader_factory=reader_factory, **kwargs)
    return {key: full[key] for key in ("atr_info", "supported_protocol", "protocol", "voltage", "frequency", "baud")}
