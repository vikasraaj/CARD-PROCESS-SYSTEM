"""LIVE OUTPUT DATA row lifecycle rules.

Each card gets one LIVE OUTPUT DATA row when it is injected/numbered at the
DOUBLE CARD station.  The row is colour-coded by its production state:

* **processing (blue)** - the card is still under process (not all active
  devices for the current working mode have finished, or the card has not
  yet exited in TRANSPORT ONLY MODE),
* **finished (green)** - all active devices for the mode finished with a
  GOOD result (or the card exited production according to the rejection
  rules without being rejected),
* **rejected (red)** - the card matches the rejection rules (any device
  reported BAD, or the card entered production but produced no processed
  output row / left production without a valid result).

The rule applies to every working mode because the required devices are
derived from the mode.
"""

from __future__ import annotations

#: Row state names stored with each LIVE OUTPUT DATA row.
ROW_PROCESSING = "processing"
ROW_FINISHED = "finished"
ROW_REJECTED = "rejected"

#: Active production devices required to finish a card in each mode.
MODE_REQUIRED_DEVICES: dict[str, tuple[str, ...]] = {
    "TRANSPORT ONLY MODE": (),
    "CONTACT MODE ONLY": ("atr",),
    "NFC MODE ONLY": ("nfc",),
    "LASER MODE ONLY": ("laser",),
    "CONTACT + LASER MODE": ("atr", "laser"),
    "NFC + LASER MODE": ("nfc", "laser"),
}


def required_devices(mode: str) -> tuple[str, ...]:
    """Return the device names that must finish for a card in *mode*."""
    return MODE_REQUIRED_DEVICES.get(mode, ())


def output_row_state(
    mode: str,
    results: dict[str, bool],
    *,
    rejected: bool = False,
    exited: bool = False,
) -> str:
    """Classify a card's LIVE OUTPUT DATA row.

    *results* maps device names (``atr``/``nfc``/``laser``) to their recorded
    GOOD (``True``) / BAD (``False``) result for the card.  *rejected* is the
    rejection-rule verdict (``card in compute_rejected_cards(...)``) when it
    is already known, and *exited* is True once the card leaves station 10.
    """
    if rejected:
        return ROW_REJECTED
    required = required_devices(mode)
    if any(results.get(device) is False for device in required):
        return ROW_REJECTED
    if required and all(device in results for device in required):
        return ROW_FINISHED
    if exited:
        return ROW_FINISHED
    return ROW_PROCESSING
