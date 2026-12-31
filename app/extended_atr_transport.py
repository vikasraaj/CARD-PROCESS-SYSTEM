"""Cross-platform PC/SC transport layer built on pyscard.

Handles:
- Lazy pyscard import (allows offline testing and clear DependencyError).
- Platform-specific IOCTL_CCID_ESCAPE calculation:
    * Windows inbox CCID driver: SCARD_CTL_CODE(3500) [0xDAC]
    * Linux / macOS pcsc-lite libccid: SCARD_CTL_CODE(1)
- Thread-safe access via RLock.
- Clean SCARD_SHARE_DIRECT vs card-level connection modes.
- Actionable diagnostics when escape commands are disabled by the OS driver.
"""

from __future__ import annotations

import platform
import threading
from typing import Any, Iterable, List, Optional, Protocol, Tuple

from .extended_atr_constants import (
    IOCTL_CCID_ESCAPE_CODE_PCSC_LITE,
    IOCTL_CCID_ESCAPE_CODE_WINDOWS,
    USB_PID,
    USB_VID,
)
from .extended_atr_exceptions import (
    DependencyError,
    EscapeCommandError,
    EscapeDisabledError,
    ProtocolError,
    ReaderConnectionError,
)


def _import_scard() -> Any:
    try:
        import smartcard.scard as scard  # type: ignore
        return scard
    except ImportError:
        try:
            from smartcard.scard import scard  # type: ignore
            return scard
        except ImportError as exc:
            raise DependencyError(
                "pyscard is required to communicate with the SCR3310 V2 reader. "
                "Install it with: pip install pyscard"
            ) from exc


def get_escape_disabled_hint() -> str:
    """Return OS-specific instructions for enabling CCID escape commands."""
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return (
            "Escape commands are disabled by default on Windows. Add a REG_DWORD "
            "named 'EscapeCommandEnable' = 1 under:\n"
            f"  HKLM\\SYSTEM\\CurrentControlSet\\Enum\\USB\\VID_{USB_VID:04X}&PID_{USB_PID:04X}"
            "\\<DeviceInstance>\\Device Parameters\\WUDFUsbccidDriver\n"
            "(Note: the Identiv manual page 20 contains a typo 'PID_5816'; the actual "
            f"SCR3310 V2 PID is '{USB_PID:04X}'.) Unplug and replug the reader after editing."
        )
    if sys_name == "darwin":
        return (
            "Escape commands are disabled by default on macOS libccid. Edit the CCID "
            "driver Info.plist, change <key>ifdDriverOptions</key> from 0000 to 0001 "
            "(bit 0 enables CCID escape commands), and restart pcscd."
        )
    return (
        "Escape commands are disabled by default in Linux pcsc-lite/libccid. Edit "
        "/etc/libccid_Info.plist (or /usr/lib/pcsc/drivers/ifd-ccid.bundle/Contents/Info.plist), "
        "set <key>ifdDriverOptions</key> bit 0 (e.g. 0x0001), and restart pcscd:\n"
        "  sudo systemctl restart pcscd"
    )


class TransportProtocol(Protocol):
    """Protocol implemented by PCSCTransport and mock transports in tests."""

    @property
    def is_connected(self) -> bool: ...

    @property
    def reader_name(self) -> Optional[str]: ...

    @property
    def active_protocol(self) -> int: ...

    def list_readers(self) -> List[str]: ...

    def connect(
        self,
        reader_name: str,
        *,
        direct: bool = True,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
    ) -> int: ...

    def reconnect(
        self,
        *,
        direct: bool = False,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
        initialization: Optional[int] = None,
    ) -> int: ...

    def disconnect(self, disposition: Optional[int] = None) -> None: ...

    def control_escape(
        self,
        payload: Iterable[int] | bytes,
        *,
        command_code: Optional[int] = None,
    ) -> bytes: ...

    def transmit(self, apdu: Iterable[int] | bytes) -> bytes: ...

    def get_attrib(self, attr_id: int) -> bytes: ...

    def get_status(self) -> Tuple[str, int, int, bytes]: ...

    def close(self) -> None: ...


class PCSCTransport:
    """Thread-safe cross-platform pyscard wrapper for SCR3310 V2."""

    def __init__(self, scard_module: Any = None, escape_ioctl: Optional[int] = None) -> None:
        self._scard = scard_module if scard_module is not None else _import_scard()
        self._lock = threading.RLock()
        self._hcontext: Optional[Any] = None
        self._hcard: Optional[Any] = None
        self._reader_name: Optional[str] = None
        self._active_protocol: int = 0
        self._custom_escape_ioctl = escape_ioctl

    @property
    def is_connected(self) -> bool:
        return self._hcard is not None

    @property
    def reader_name(self) -> Optional[str]:
        return self._reader_name

    @property
    def active_protocol(self) -> int:
        return self._active_protocol

    def _error_text(self, hresult: int) -> str:
        try:
            return str(self._scard.SCardGetErrorMessage(hresult))
        except Exception:
            return f"0x{hresult & 0xFFFFFFFF:08X}"

    def _ensure_context(self) -> Any:
        if self._hcontext is None:
            scope = getattr(self._scard, "SCARD_SCOPE_USER", 0)
            hresult, hcontext = self._scard.SCardEstablishContext(scope)
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardEstablishContext failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            self._hcontext = hcontext
        return self._hcontext

    def _resolve_escape_ioctl(self) -> int:
        if self._custom_escape_ioctl is not None:
            return self._custom_escape_ioctl
        code = (
            IOCTL_CCID_ESCAPE_CODE_WINDOWS
            if platform.system().lower() == "windows"
            else IOCTL_CCID_ESCAPE_CODE_PCSC_LITE
        )
        return int(self._scard.SCARD_CTL_CODE(code))

    def list_readers(self) -> List[str]:
        with self._lock:
            hcontext = self._ensure_context()
            hresult, readers = self._scard.SCardListReaders(hcontext, [])
            if hresult != self._scard.SCARD_S_SUCCESS:
                no_readers = getattr(self._scard, "SCARD_E_NO_READERS_AVAILABLE", -2146435026)
                if hresult == no_readers:
                    return []
                raise ReaderConnectionError(
                    f"SCardListReaders failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            return list(readers)

    def connect(
        self,
        reader_name: str,
        *,
        direct: bool = True,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
    ) -> int:
        with self._lock:
            if self._hcard is not None:
                self.disconnect()

            hcontext = self._ensure_context()
            if share_mode is None:
                share_mode = (
                    self._scard.SCARD_SHARE_DIRECT
                    if direct
                    else self._scard.SCARD_SHARE_SHARED
                )
            if preferred_protocols is None:
                preferred_protocols = (
                    self._scard.SCARD_PROTOCOL_UNDEFINED
                    if direct
                    else (self._scard.SCARD_PROTOCOL_T0 | self._scard.SCARD_PROTOCOL_T1)
                )

            hresult, hcard, active_protocol = self._scard.SCardConnect(
                hcontext,
                reader_name,
                share_mode,
                preferred_protocols,
            )
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardConnect('{reader_name}') failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            self._hcard = hcard
            self._reader_name = reader_name
            self._active_protocol = int(active_protocol)
            return self._active_protocol

    def reconnect(
        self,
        *,
        direct: bool = False,
        share_mode: Optional[int] = None,
        preferred_protocols: Optional[int] = None,
        initialization: Optional[int] = None,
    ) -> int:
        with self._lock:
            if self._hcard is None:
                raise ReaderConnectionError("Not connected to any reader.")

            if share_mode is None:
                share_mode = (
                    self._scard.SCARD_SHARE_DIRECT
                    if direct
                    else self._scard.SCARD_SHARE_SHARED
                )
            if preferred_protocols is None:
                preferred_protocols = (
                    self._scard.SCARD_PROTOCOL_UNDEFINED
                    if direct
                    else (self._scard.SCARD_PROTOCOL_T0 | self._scard.SCARD_PROTOCOL_T1)
                )
            if initialization is None:
                initialization = getattr(self._scard, "SCARD_RESET_CARD", 1)

            hresult, active_protocol = self._scard.SCardReconnect(
                self._hcard,
                share_mode,
                preferred_protocols,
                initialization,
            )
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardReconnect failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            self._active_protocol = int(active_protocol)
            return self._active_protocol

    def disconnect(self, disposition: Optional[int] = None) -> None:
        with self._lock:
            if self._hcard is None:
                return
            if disposition is None:
                disposition = getattr(self._scard, "SCARD_LEAVE_CARD", 0)
            hcard = self._hcard
            self._hcard = None
            self._reader_name = None
            self._active_protocol = 0
            hresult = self._scard.SCardDisconnect(hcard, disposition)
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardDisconnect failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )

    def close(self) -> None:
        with self._lock:
            try:
                if self._hcard is not None:
                    self.disconnect()
            finally:
                if self._hcontext is not None:
                    hcontext = self._hcontext
                    self._hcontext = None
                    try:
                        self._scard.SCardReleaseContext(hcontext)
                    except Exception:
                        pass

    def _is_escape_disabled_error(self, hresult: int) -> bool:
        code_u32 = hresult & 0xFFFFFFFF
        # SCARD_E_UNSUPPORTED_FEATURE / ERROR_NOT_SUPPORTED / E_NOTSUPPORTED
        return code_u32 in (
            0x80100022,  # SCARD_E_UNSUPPORTED_FEATURE
            0x8010001F,  # SCARD_E_UNSUPPORTED_FEATURE (older winscard alias)
            0x8010002E,  # SCARD_E_INVALID_PARAMETER (some drivers when disabled)
            0x00000032,  # ERROR_NOT_SUPPORTED (Win32)
        )

    def control_escape(
        self,
        payload: Iterable[int] | bytes,
        *,
        command_code: Optional[int] = None,
    ) -> bytes:
        with self._lock:
            if self._hcard is None:
                raise ReaderConnectionError("Not connected to any reader.")
            in_buf = [int(b) & 0xFF for b in payload]
            ioctl = self._resolve_escape_ioctl()
            hresult, response = self._scard.SCardControl(self._hcard, ioctl, in_buf)
            if hresult != self._scard.SCARD_S_SUCCESS:
                err_msg = self._error_text(hresult)
                cmd_label = f"0x{command_code:02X}" if command_code is not None else "escape"
                if self._is_escape_disabled_error(hresult):
                    raise EscapeDisabledError(
                        f"SCardControl ({cmd_label}) failed: {err_msg}.\n"
                        f"{get_escape_disabled_hint()}",
                        command_code=command_code,
                        hresult=hresult,
                    )
                raise EscapeCommandError(
                    f"SCardControl ({cmd_label}) failed: {err_msg}",
                    command_code=command_code,
                    hresult=hresult,
                )
            return bytes(response) if response is not None else b""

    def transmit(self, apdu: Iterable[int] | bytes) -> bytes:
        with self._lock:
            if self._hcard is None:
                raise ReaderConnectionError("Not connected to any reader.")
            if self._active_protocol == getattr(self._scard, "SCARD_PROTOCOL_T0", 1):
                send_pci = self._scard.SCARD_PCI_T0
            elif self._active_protocol == getattr(self._scard, "SCARD_PROTOCOL_T1", 2):
                send_pci = self._scard.SCARD_PCI_T1
            else:
                raise ProtocolError(
                    "Cannot transmit APDU without an active T=0 or T=1 card protocol. "
                    "Connect with direct=False (or reconnect(direct=False)) with a card inserted."
                )
            cmd = [int(b) & 0xFF for b in apdu]
            hresult, response = self._scard.SCardTransmit(self._hcard, send_pci, cmd)
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ProtocolError(
                    f"SCardTransmit failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            return bytes(response) if response is not None else b""

    def get_attrib(self, attr_id: int) -> bytes:
        with self._lock:
            if self._hcard is None:
                raise ReaderConnectionError("Not connected to any reader.")
            hresult, data = self._scard.SCardGetAttrib(self._hcard, attr_id)
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardGetAttrib(0x{attr_id:08X}) failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            return bytes(data) if data is not None else b""

    def get_status(self) -> Tuple[str, int, int, bytes]:
        with self._lock:
            if self._hcard is None:
                raise ReaderConnectionError("Not connected to any reader.")
            hresult, reader, state, protocol, atr = self._scard.SCardStatus(self._hcard)
            if hresult != self._scard.SCARD_S_SUCCESS:
                raise ReaderConnectionError(
                    f"SCardStatus failed: {self._error_text(hresult)}",
                    hresult=hresult,
                )
            return str(reader), int(state), int(protocol), bytes(atr) if atr is not None else b""
