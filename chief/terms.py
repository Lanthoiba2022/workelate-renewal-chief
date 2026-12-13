"""Typed terms read from the text of contracts, amendments and quotations.

Typed record fields stay authoritative. Text is consulted only for what no
field carries: the contract's schedule code, supplier sender, booking desk and
cut-off, and the priced lines of any document.
"""

from __future__ import annotations

import re
from sys import intern
from typing import Iterable, NamedTuple, Optional, Tuple

from chief.timeutil import parse_instant

__all__ = [
    "AgreementTerms",
    "PricedLine",
    "first_year",
    "has_recurring",
    "parse_agreement",
    "parse_lines",
    "recurring",
]

MONTH, YEAR, ONCE = "month", "year", "once"
_TERMS = frozenset((MONTH, YEAR, ONCE))
_CURRENCY = "INR"
_MONTHS_PER_YEAR = 12
# Far beyond any real charge. The bound keeps a hostile run of digits from
# reaching the integer parser, which rejects very long numerals outright.
_MAX_AMOUNT_DIGITS = 18

# Single, non-nested quantifiers over disjoint character classes: linear time.
_SCHEDULE = re.compile(r"\bSchedule\s+(\S+)\.(?=\s|$)")
_SUPPLIER = re.compile(r"\bOnly offers from\s+(\S+)\s+count\b")
_BOOKING = re.compile(r"\bWrite to\s+(\S+)\s+before\s+(\S+)\s+to\b")


class PricedLine(NamedTuple):
    """One ``label | INR amount | term`` line."""

    label: str
    amount: int
    term: str


class AgreementTerms(NamedTuple):
    """What a contract's prose fixes for the renewal."""

    lot: str
    supplier: str
    desk: str
    cutoff: int


def parse_lines(text: str) -> Tuple[PricedLine, ...]:
    """Return the priced lines of a document, in the order printed.

    A line counts only when it has exactly three pipe-separated cells, an
    ``INR`` amount made of digits and grouping commas, and a known term.
    Anything else is prose and is ignored rather than guessed at.
    """
    lines = []
    for raw in text.splitlines():
        cells = raw.split("|")
        if len(cells) != 3:
            continue
        label, money, term = (cell.strip() for cell in cells)
        if not label or term not in _TERMS or not money.startswith(_CURRENCY):
            continue
        digits = money[len(_CURRENCY):].strip().replace(",", "")
        if digits.isascii() and digits.isdigit() and len(digits) <= _MAX_AMOUNT_DIGITS:
            lines.append(PricedLine(intern(label), int(digits), intern(term)))
    return tuple(lines)


def parse_agreement(text: str) -> Optional[AgreementTerms]:
    """Return the contract terms, or ``None`` when any of them is unreadable.

    A contract that cannot be read in full is treated like a missing one: a
    half-understood booking clause must never produce a reservation claim.
    """
    schedule = _SCHEDULE.search(text)
    supplier = _SUPPLIER.search(text)
    booking = _BOOKING.search(text)
    if schedule is None or supplier is None or booking is None:
        return None
    try:
        cutoff = parse_instant(booking.group(2))
    except ValueError:
        return None
    return AgreementTerms(
        lot=schedule.group(1),
        supplier=supplier.group(1),
        desk=booking.group(1),
        cutoff=cutoff,
    )


def recurring(lines: Iterable[PricedLine], label: str) -> int:
    """Yearly cost of the recurring lines named exactly ``label``.

    The printed term decides: monthly amounts cover twelve months and yearly
    amounts stand as they are. One-off amounts are not a recurring charge.
    """
    total = 0
    for line in lines:
        if line.label == label:
            if line.term == MONTH:
                total += line.amount * _MONTHS_PER_YEAR
            elif line.term == YEAR:
                total += line.amount
    return total


def has_recurring(lines: Iterable[PricedLine], label: str) -> bool:
    """Whether any line named exactly ``label`` is a monthly or yearly charge."""
    return any(line.label == label and line.term != ONCE for line in lines)


def first_year(lines: Iterable[PricedLine], label: str) -> int:
    """Cost of the lines named exactly ``label`` over the first year.

    Unlike :func:`recurring`, a one-off amount is counted once.
    """
    total = 0
    for line in lines:
        if line.label == label:
            total += line.amount * (_MONTHS_PER_YEAR if line.term == MONTH else 1)
    return total
