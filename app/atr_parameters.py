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
card's ATR bytes and negotiated protocol (T=0/T=1) are read-only facts
about the inserted card.
"""

from __future__ import annotations

from .devices.contact import ContactReader

_PROTOCOLS = {0: "None (no card)", 1: "T=0", 2: "T=1", 3: "T=0 / T=1"}


def _unavailable(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return f"Unavailable ({text})"


def _is_no_card(exc: Exception) -> bool:
    text = str(exc).lower()
    return "smart card" in text and ("no smart card" in text or "requires a smart card" in text)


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


def _read_atr_settings_impl(reader_name: str | None = None, reader_factory=None) -> dict:
    """Read current ATR/card info + reader settings. Never raises.

    Returns a dict with display strings (``atr_info``, ``protocol``,
    ``reader_mode``, ``voltage``, ``frequency``, ``baud``) plus the raw
    editable values (``reader_mode_value``, ``voltage_mask``,
    ``clock_divisor``, ``frequency_mhz``, ``etu``, ``baud_bps``);
    unavailable pieces are ``None`` with an explanatory display string.
    """
    result: dict = {
        "atr_info": "Unavailable",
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
        reader = _make_reader(reader_factory)
        try:
            reader.connect(reader_name or None, direct=True)
        except Exception as exc:
            for key in ("atr_info", "protocol", "reader_mode", "voltage", "frequency", "baud"):
                result[key] = _unavailable(exc)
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

        # ATR + negotiated protocol: SCardStatus may already report the
        # card in direct mode; otherwise power the card up (non-direct).
        # A missing card is a normal state, reported cleanly.
        atr, protocol, status_error = b"", 0, None
        try:
            _name, _state, protocol, atr = reader.get_card_status()
        except Exception as exc:
            status_error = exc
        if not atr:
            try:
                reader.reconnect(direct=False)
                _name, _state, protocol, atr = reader.get_card_status()
            except Exception as exc:
                status_error = exc
        if atr:
            result["atr_info"] = atr.hex(" ").upper()
            result["protocol"] = _PROTOCOLS.get(int(protocol), f"Unknown ({protocol})")
        elif status_error is not None and not _is_no_card(status_error):
            result["atr_info"] = _unavailable(status_error)
            result["protocol"] = _unavailable(status_error)
        else:
            result["atr_info"] = "No ATR (no card inserted)"
            result["protocol"] = _PROTOCOLS.get(int(protocol), "None (no card)")
        return result
    except Exception as exc:  # reader construction itself failed
        for key in ("atr_info", "protocol", "reader_mode", "voltage", "frequency", "baud"):
            result[key] = _unavailable(exc)
        return result
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass


def _apply_atr_settings_impl(settings: dict, reader_name: str | None = None, reader_factory=None) -> dict:
    """Write editable settings to the reader. Returns {field: error} ({} = OK).

    Recognised keys: ``reader_mode_value`` (int), ``voltage_mask``
    (int, at least one class), ``clock_divisor`` (int), ``etu`` (int).
    Missing/None keys are left unchanged.  Never raises.
    """
    errors: dict[str, str] = {}
    reader = None
    try:
        reader = _make_reader(reader_factory)
        reader.connect(reader_name or None, direct=True)
    except Exception as exc:
        return {"connect": str(exc)}
    try:
        if settings.get("reader_mode_value") is not None:
            try:
                reader.set_mode(int(settings["reader_mode_value"]))
            except Exception as exc:
                errors["reader_mode"] = str(exc)
        if settings.get("voltage_mask") is not None:
            try:
                reader.set_voltage_classes(int(settings["voltage_mask"]))
            except Exception as exc:
                errors["voltage"] = str(exc)
        if settings.get("clock_divisor") is not None:
            try:
                reader.set_clock_divisor(int(settings["clock_divisor"]))
            except Exception as exc:
                errors["frequency"] = str(exc)
        if settings.get("etu") is not None:
            try:
                reader.set_etu(int(settings["etu"]))
            except Exception as exc:
                errors["etu"] = str(exc)
    finally:
        try:
            reader.close()
        except Exception:
            pass
    return errors



def read_atr_settings(reader_name: str | None = None, reader_factory=None) -> dict:
    """Serialized wrapper: PC/SC native calls must not race other threads."""
    with ContactReader._list_lock:
        return _read_atr_settings_impl(reader_name, reader_factory=reader_factory)


def apply_atr_settings(settings: dict, reader_name: str | None = None, reader_factory=None) -> dict:
    """Serialized wrapper: PC/SC native calls must not race other threads."""
    with ContactReader._list_lock:
        return _apply_atr_settings_impl(settings, reader_name, reader_factory=reader_factory)

# Backwards-compatible simple reader used by earlier callers/tests.
def read_atr_parameters(reader_name: str | None = None, reader_factory=None) -> dict[str, str]:
    """Display-string-only view of :func:`read_atr_settings`."""
    full = read_atr_settings(reader_name, reader_factory=reader_factory)
    return {key: full[key] for key in ("atr_info", "protocol", "voltage", "frequency", "baud")}
