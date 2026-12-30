"""Rejection-file rules: which cards go into the rejection file, and how the
file is built so it can be loaded again as a (re-run) data file.

A card number belongs in the rejection file when any of these holds:

* a device reported BAD for it during production (ATR, NFC or laser), or
* it entered production (was numbered at DOUBLE CARD, or had a device
  cycle) but produced no LIVE OUTPUT DATA row ("NOT PROCESSED").

The rejection file contains the *original data-file rows* for those card
numbers, in card-number order, prefixed with the original data-row serial
number (``SERIAL_NO``) so production can tell which row was rejected.  When
the file is loaded again (RE-RUN REJECTED CARDS, or as a normal data file),
the ``SERIAL_NO`` metadata column is stripped and the original serials are
kept with the rows, so output/rejection files still show the true original
row number.
"""

from __future__ import annotations

#: Header name of the metadata column added to rejection files.
SERIAL_COLUMN = "SERIAL_NO"

#: Delimiters tried (in order) when splitting a data/format/rejection row.
_DELIMITERS = (",", "\t", ";", "|")

#: Header names recognised as the rejection-file serial metadata column
#: (compared after removing spaces, underscores, dots and dashes).
_SERIAL_HEADER_NAMES = {
    "SERIALNO",
    "SRNO",
}


def split_row(line: str) -> list[str]:
    """Split one data/rejection line into cells (same rules as CONTROLS)."""
    best = max(_DELIMITERS, key=lambda d: line.count(d))
    if line.count(best) == 0:
        return line.split()
    return [cell.strip() for cell in line.split(best)]


def _is_serial_header(cell: str) -> bool:
    compact = "".join(ch for ch in cell.strip().upper() if ch.isalnum())
    return compact in _SERIAL_HEADER_NAMES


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


def build_rejection_lines(
    rows_by_serial: dict[int, str], header: str = ""
) -> list[str]:
    """Build rejection-file lines: ``SERIAL_NO,...`` header, then rows in
    serial-number order.

    *rows_by_serial* maps each original data-row serial number to the raw
    original data-file row.  Rows are normalised to comma-separated cells so
    the generated file always has one clean delimiter.
    """
    if not rows_by_serial:
        return []
    header_cells = [SERIAL_COLUMN]
    if header.strip():
        header_cells.extend(split_row(header))
    lines = [",".join(header_cells)]
    for serial in sorted(rows_by_serial):
        cells = split_row(rows_by_serial[serial].strip())
        lines.append(",".join([str(int(serial))] + cells))
    return lines


def strip_serial_column(lines: list[str]) -> tuple[list[str], list[int] | None]:
    """Strip a leading ``SERIAL_NO`` metadata column from data-file lines.

    Returns ``(normalised_lines, serials)``.  When the first line is not a
    serial header, the lines are returned unchanged with ``None`` serials.
    ``serials`` is parallel to the data rows that follow the optional header.
    Raises ``ValueError`` if a serial cell is not a positive integer.
    """
    if not lines:
        return [], None
    header_cells = split_row(lines[0])
    if not header_cells or not _is_serial_header(header_cells[0]):
        return list(lines), None

    serials: list[int] = []
    normalised: list[str] = []
    remaining_header = header_cells[1:]
    if any(cell.strip() for cell in remaining_header):
        normalised.append(",".join(remaining_header))

    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        cells = split_row(line)
        raw_serial = cells[0].strip() if cells else ""
        try:
            serial = int(raw_serial)
        except ValueError:
            raise ValueError(
                f"row {line_number}: serial number '{raw_serial}' is not an integer"
            ) from None
        if serial < 1:
            raise ValueError(
                f"row {line_number}: serial number must be >= 1 (got {serial})"
            )
        serials.append(serial)
        normalised.append(",".join(cells[1:]))
    return normalised, serials
