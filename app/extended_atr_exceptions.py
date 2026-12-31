"""Custom exception hierarchy for the SCR3310 V2 library."""

from __future__ import annotations

from typing import Optional

from .extended_atr_constants import STATUS_WORDS


class SCR3310Error(Exception):
    """Base exception for all SCR3310 V2 library errors."""


class DependencyError(SCR3310Error):
    """Raised when pyscard is not installed or cannot be loaded."""


class ReaderNotFoundError(SCR3310Error):
    """Raised when no matching SCR3310 V2 reader is found."""


class ReaderConnectionError(SCR3310Error):
    """Raised when establishing context, connecting, or disconnecting fails."""

    def __init__(self, message: str, hresult: Optional[int] = None) -> None:
        self.hresult = hresult
        super().__init__(message)


class EscapeCommandError(SCR3310Error):
    """Raised when SCardControl / escape command execution fails."""

    def __init__(
        self,
        message: str,
        command_code: Optional[int] = None,
        hresult: Optional[int] = None,
    ) -> None:
        self.command_code = command_code
        self.hresult = hresult
        super().__init__(message)


class EscapeDisabledError(EscapeCommandError):
    """Raised when OS CCID driver rejects escape commands because they are disabled.

    Contains actionable OS-specific instructions to enable them.
    """


class ProtocolError(SCR3310Error):
    """Raised when APDU transmission or raw card exchange fails."""

    def __init__(self, message: str, hresult: Optional[int] = None) -> None:
        self.hresult = hresult
        super().__init__(message)


class ResponseParseError(SCR3310Error):
    """Raised when reader response bytes do not match the documented format."""


class ValidationError(ValueError, SCR3310Error):
    """Raised when an invalid parameter value is passed to a reader command."""


class CardStatusError(SCR3310Error):
    """Raised when a card returns a non-9000 status word and strict checking is enabled."""

    def __init__(self, sw1: int, sw2: int, message: Optional[str] = None) -> None:
        self.sw1 = sw1
        self.sw2 = sw2
        desc = STATUS_WORDS.get((sw1, sw2), "UNKNOWN STATUS WORD")
        super().__init__(message or f"Card returned SW={sw1:02X}{sw2:02X} ({desc})")
