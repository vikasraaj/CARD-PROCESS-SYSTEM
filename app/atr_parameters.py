"""Read ATR parameters via the vendored SCR3310 V2 library (extended ATR).

Used by the PARAMETER button on the CONTACT READER card.  Everything
here runs on a worker thread (the caller owns threading): the reader is
opened, queried and closed inside :func:`read_atr_parameters`, and each
field degrades independently to an "Unavailable …" string instead of
raising, so one failed query (e.g. no card inserted, or CCID escape
commands disabled in the registry) never blanks the whole popup.
"""

from __future__ import annotations

#: Popup field keys, in display order.
FIELD_KEYS = ("atr_info", "protocol", "voltage", "frequency", "baud")

_PROTOCOLS = {0: "None (no card)", 1: "T=0", 2: "T=1", 3: "T=0 / T=1"}


def _unavailable(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return f"Unavailable ({text})"


def _voltage_text(settings) -> str:
    parts = []
    if settings.class_a_enabled:
        parts.append("5V (Class A)")
    if settings.class_b_enabled:
        parts.append("3V (Class B)")
    if settings.class_c_enabled:
        parts.append("1.8V (Class C)")
    return ", ".join(parts) if parts else "None enabled"


def read_atr_parameters(reader_name: str | None = None, reader_factory=None) -> dict[str, str]:
    """Return the five ATR parameter strings for the popup.

    Keys are ``FIELD_KEYS``; every failure is reported per-field as
    ``"Unavailable (…)"`` rather than raised.
    """
    result = {key: "Unavailable" for key in FIELD_KEYS}
    if reader_factory is None:
        from .extended_atr import SCR3310V2Reader as reader_factory  # lazy: PC/SC only when used

    reader = None
    try:
        reader = reader_factory()
        try:
            reader.connect(reader_name or None, direct=True)
        except Exception as exc:  # not an SCR3310 / escape disabled / busy
            for key in FIELD_KEYS:
                result[key] = _unavailable(exc)
            return result

        # Voltage level (enabled classes) + clock frequency via escapes.
        try:
            result["voltage"] = _voltage_text(reader.get_power_up_settings())
        except Exception as exc:
            result["voltage"] = _unavailable(exc)
        frequency_mhz = None
        try:
            frequency_mhz = float(reader.get_clock_frequency_mhz())
            result["frequency"] = f"{frequency_mhz:g} MHz"
        except Exception as exc:
            result["frequency"] = _unavailable(exc)

        # Baud speed = clock / ETU.
        try:
            etu = int(reader.get_etu())
            if frequency_mhz is None or etu <= 0:
                raise ValueError("clock/ETU unavailable")
            baud = int(round(frequency_mhz * 1_000_000 / etu))
            result["baud"] = f"{baud} bps"
        except Exception as exc:
            result["baud"] = _unavailable(exc)

        # ATR + active protocol need a powered card (non-direct mode).
        try:
            reader.reconnect(direct=False)
            _name, _state, protocol, atr = reader.get_card_status()
            result["atr_info"] = atr.hex(" ").upper() if atr else "No ATR (no card inserted)"
            result["protocol"] = _PROTOCOLS.get(int(protocol), f"Unknown ({protocol})")
        except Exception as exc:
            result["atr_info"] = _unavailable(exc)
            result["protocol"] = _unavailable(exc)
        return result
    except Exception as exc:  # factory itself failed
        return {key: _unavailable(exc) for key in FIELD_KEYS}
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
