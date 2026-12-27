"""NFC reader parameters via the vendored RRHFOEM04 library.

Used by the PARAMETER button on the NFC READER card.  Everything runs
on the *existing* library client of the connected ``NfcReader`` — the
reader accepts a single TCP session, so no second connection is ever
opened here.  The caller owns threading; every field degrades
independently to "Unavailable (…)" instead of raising.
"""

from __future__ import annotations


def _unavailable(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return f"Unavailable ({text})"


def read_nfc_parameters(client) -> dict:
    """Read reader info + editable settings from a connected client.

    Returns display strings plus raw editable values:
    ``rf_power`` (1=100mW, 2=200mW), ``auto_15693`` / ``auto_14443``
    (bools when known from the status bytes, else None — the status
    bit layout is firmware-defined, so toggles start unchecked unless
    the caller loaded them from a file).  Never raises.
    """
    result: dict = {
        "reader_info": "Unavailable",
        "ip": "Unavailable",
        "subnet_mask": "Unavailable",
        "gateway": "Unavailable",
        "mac_address": "Unavailable",
        "server_port": "Unavailable",
        "client_port": "Unavailable",
        "rf_power": None,
        "auto_status": "Unavailable",
    }
    if client is None:
        for key in result:
            if key != "rf_power":
                result[key] = "Unavailable (NFC reader is not connected)"
        return result

    try:
        data = client.get_reader_info()
        if data and len(data) >= 17:
            serial = (data[14] << 16) | (data[15] << 8) | data[16]
            result["reader_info"] = f"RRHFOEM04 · S/N {serial:05d}"
        elif data:
            result["reader_info"] = "RRHFOEM04"
    except Exception as exc:
        result["reader_info"] = _unavailable(exc)

    try:
        tcp = client.get_tcp_info()
        result["ip"] = str(tcp.ip)
        result["subnet_mask"] = str(tcp.subnet_mask)
        result["gateway"] = str(tcp.gateway)
        result["mac_address"] = str(tcp.mac_address)
        result["server_port"] = str(tcp.server_port)
        result["client_port"] = str(tcp.client_port)
    except Exception as exc:
        for key in ("ip", "subnet_mask", "gateway", "mac_address", "server_port", "client_port"):
            result[key] = _unavailable(exc)

    try:
        result["rf_power"] = int(client.get_rf_power())
    except Exception:
        result["rf_power"] = None

    try:
        raw = client.get_auto_inventory_status()
        result["auto_status"] = bytes(raw).hex(" ").upper() or "(none)"
    except Exception as exc:
        result["auto_status"] = _unavailable(exc)
    return result


def apply_nfc_settings(settings: dict, client) -> dict:
    """Write editable settings. Returns {field: error} ({} = OK). Never raises.

    Recognised keys: ``rf_power`` (1 or 2), ``auto_15693`` (bool),
    ``auto_14443`` (bool).  Auto-inventory: both off -> disable all;
    otherwise enable each requested mode (15693 first, then 14443A).
    """
    if client is None:
        return {"connect": "NFC reader is not connected"}
    errors: dict[str, str] = {}
    if settings.get("rf_power") is not None:
        try:
            from .rrhfoem04 import RFPower

            client.set_rf_power(RFPower(int(settings["rf_power"])))
        except Exception as exc:
            errors["rf_power"] = str(exc)
    auto_15693 = settings.get("auto_15693")
    auto_14443 = settings.get("auto_14443")
    if auto_15693 is not None or auto_14443 is not None:
        try:
            if not auto_15693 and not auto_14443:
                client.disable_auto_inventory()
            else:
                if auto_15693:
                    client.enable_15693_auto_inventory()
                if auto_14443:
                    client.enable_14443_auto_inventory()
        except Exception as exc:
            errors["auto_inventory"] = str(exc)
    return errors
