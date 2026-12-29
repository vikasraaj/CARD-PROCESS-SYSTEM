"""Rejection-file rules: which cards go into the rejection file, and how the
file is built so it can be loaded again as a (re-run) data file.

A card number belongs in the rejection file when any of these holds:

* a device reported BAD for it during production (ATR, NFC or laser), or
* it entered production (was numbered at DOUBLE CARD, or had a device
  cycle) but produced no LIVE OUTPUT DATA row ("NOT PROCESSED").

The rejection file contains the *original data-file rows* for those card
numbers, in card-number order, with the job header when the original file
had one, so it loads exactly like a normal data file.
"""

from __future__ import annotations


def compute_rejected_cards(
    bad_reasons: dict[int, str],
    attempted: set[int],
    output_seen: set[int],
) -> dict[int, str]:
    """Return {card_number: reason} for every rejected card number."""
    rejected = {int(n): str(reason) for n, reason in bad_reasons.items()}
    for number in sorted(attempted):
        number = int(number)
        if number not in output_seen and number not in rejected:
            rejected[number] = "NOT PROCESSED"
    return rejected


def build_rejection_lines(rows_by_card: dict[int, str], header: str = "") -> list[str]:
    """Build file lines: optional header, then rows in card-number order."""
    if not rows_by_card:
        return []
    lines = [header] if header else []
    lines.extend(rows_by_card[n] for n in sorted(rows_by_card))
    return lines
