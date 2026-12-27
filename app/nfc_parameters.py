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
        "primary_dns": "Unavailable",
        "secondary_dns": "Unavailable",
        "server_ip": "Unavailable",
        "mac_address": "Unavailable",
        "server_port": "Unavailable",
        "client_port": "Unavailable",
        "rf_power": None,
        "auto_15693": None,
        "auto_14443": None,
        "auto_status": "Unavailable",
        "auto_status_raw": "",
    }
    if client is None:
        for key in result:
            # Keep raw values (rf_power/auto_*) as None, not strings:
            # bool("Unavailable (...)") is True and would wrongly tick
            # the auto-inventory checkboxes in the popup.
            if key not in ("rf_power", "auto_15693", "auto_14443", "auto_status_raw"):
                result[key] = "Unavailable (NFC reader is not connected)"
        return result

    try:
        data = client.get_reader_info()
        if data and len(data) >= 17:
            serial = (data[14] << 16) | (data[15] << 8) | data[16]
            result["reader_info"] = f"RRHFOEM04 · S/N {serial:05d}"
        elif data:
            printable = bytes(b for b in bytes(data) if 32 <= b < 127).decode("ascii", "replace").strip()
            result["reader_info"] = (
                f"RRHFOEM04 · {printable}" if len(printable) >= 4
                else "RRHFOEM04 · " + bytes(data).hex(" ").upper()
            )
    except Exception as exc:
        result["reader_info"] = _unavailable(exc)

    try:
        tcp = client.get_tcp_info()
        result["ip"] = str(tcp.ip)
        result["subnet_mask"] = str(tcp.subnet_mask)
        result["gateway"] = str(tcp.gateway)
        result["primary_dns"] = str(tcp.primary_dns)
        result["secondary_dns"] = str(tcp.secondary_dns)
        result["server_ip"] = str(tcp.server_ip)
        result["mac_address"] = str(tcp.mac_address)
        result["server_port"] = str(tcp.server_port)
        result["client_port"] = str(tcp.client_port)
    except Exception as exc:
        for key in ("ip", "subnet_mask", "gateway", "primary_dns", "secondary_dns",
                    "server_ip", "mac_address", "server_port", "client_port"):
            result[key] = _unavailable(exc)

    try:
        result["rf_power"] = int(client.get_rf_power())
    except Exception:
        result["rf_power"] = None

    try:
        raw = bytes(client.get_auto_inventory_status())
        result["auto_status_raw"] = raw.hex(" ").upper()
        if raw and raw[0] <= 0x03:
            # First status byte is a flags bitmask: bit0 = 15693, bit1 = 14443A.
            result["auto_15693"] = bool(raw[0] & 0x01)
            result["auto_14443"] = bool(raw[0] & 0x02)
            result["auto_status"] = (
                f"0x{raw[0]:02X} (ISO 15693 {'ON' if raw[0] & 1 else 'OFF'}, "
                f"ISO 14443A {'ON' if raw[0] & 2 else 'OFF'})"
            )
        else:
            result["auto_status"] = raw.hex(" ").upper() or "(none)"
    except Exception as exc:
        result["auto_status"] = _unavailable(exc)
    return result


def apply_nfc_settings(settings: dict, client) -> dict:
    """Write editable settings. Returns {field: error} ({} = OK). Never raises.

    Recognised keys: ``rf_power`` (1 or 2), ``auto_15693`` /
    ``auto_14443`` (bool), ``relay1`` / ``relay2`` (bool),
    ``relay_auto_off`` (int 0-255).  Missing/None keys are left
    unchanged.  Network identity fields are read-only in the UI and
    are never written here.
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
    for relay_no, key in ((1, "relay1"), (2, "relay2")):
        if settings.get(key) is not None:
            try:
                client.set_relay(relay_no, bool(settings[key]))
            except Exception as exc:
                errors[key] = str(exc)
    if settings.get("relay_auto_off") is not None:
        try:
            for relay_no in (1, 2):
                client.set_relay_auto_off(relay_no, int(settings["relay_auto_off"]))
        except Exception as exc:
            errors["relay_auto_off"] = str(exc)
    auto_15693 = settings.get("auto_15693")
    auto_14443 = settings.get("auto_14443")
    if not errors and (auto_15693 is not None or auto_14443 is not None):
        try:
            raw_status = bytes(client.get_auto_inventory_status())
            if not raw_status or raw_status[0] > 0x03:
                raise ValueError(
                    f"unsupported auto-inventory status: {raw_status.hex(' ').upper() or '(empty)'}"
                )
            current_status = raw_status[0]
            enabled_15693 = (
                bool(current_status & 0x01)
                if auto_15693 is None
                else bool(auto_15693)
            )
            enabled_14443 = (
                bool(current_status & 0x02)
                if auto_14443 is None
                else bool(auto_14443)
            )
            client.disable_auto_inventory()
            if enabled_15693:
                client.enable_15693_auto_inventory()
            if enabled_14443:
                client.enable_14443_auto_inventory()
        except Exception as exc:
            errors["auto_inventory"] = str(exc)
    return errors
