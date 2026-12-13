"""Text that is safe to print and easy to read.

Record text is written by other people and is never trusted: before any of it
reaches a terminal, a draft or a JSON document it loses its escape sequences
and control characters and is cut to a fixed length. The formatting helpers
turn the engine's integers into what a reader in India expects to see: rupees
grouped as lakh and crore, rates as percentages, instants as clock times.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Optional

# One epoch and one day length for the whole package: India time here must
# never drift from the parser's.
from chief.timeutil import _EPOCH as EPOCH
from chief.timeutil import _SECONDS_PER_DAY as SECONDS_PER_DAY
from chief.timeutil import IST_OFFSET_SECONDS

__all__ = [
    "DEFAULT_LIMIT",
    "EPOCH",
    "SECONDS_PER_DAY",
    "clean",
    "has_control",
    "group_indian",
    "group_western",
    "inr",
    "inr_signed",
    "percent",
    "ist_clock",
    "ist_day",
    "ist_when",
    "span",
]

DEFAULT_LIMIT = 160
ELLIPSIS = "..."

# How much raw text is examined for every character kept. The bound stops a
# huge hostile field from being scanned in full just to print a short excerpt.
_SCAN_FACTOR = 4
_SCAN_SLACK = 256

# Terminal control sequences: CSI (colours, cursor moves) and OSC (window
# titles, hyperlinks). Each alternative is a run of single quantifiers over
# disjoint character classes, so matching is linear in the input.
_ESCAPES = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
)

# Unicode classes that draw nothing but can reorder, hide or break a line:
# controls, format marks (bidirectional overrides, zero-width characters),
# surrogates, private use, unassigned, and the line and paragraph separators.
_UNSAFE_CLASSES = frozenset(("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
# The unsafe characters that still separate words. They become a space; the
# rest vanish, so a word cannot be disguised by an invisible mark inside it.
_BREAKS = frozenset("\t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\u2028\u2029")

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _is_unsafe(char: str) -> bool:
    return unicodedata.category(char) in _UNSAFE_CLASSES


def _printable(char: str) -> str:
    if not _is_unsafe(char):
        return char
    return " " if char in _BREAKS else ""


def has_control(text: str) -> bool:
    """Whether ``text`` holds any character :func:`clean` would remove."""
    return any(_is_unsafe(char) for char in text)


def clean(value: Any, limit: int = DEFAULT_LIMIT) -> str:
    """Return ``value`` as one printable line of at most ``limit`` characters.

    Escape sequences are removed whole and so is every other control or
    invisible character, except that line breaks and tabs become a space. Runs
    of white space collapse to one space and an over-long result ends in an
    ellipsis. ``None`` becomes the empty string.
    """
    if value is None or limit <= 0:
        return ""
    raw = value if isinstance(value, str) else str(value)
    raw = raw[: limit * _SCAN_FACTOR + _SCAN_SLACK]
    raw = _ESCAPES.sub("", raw)
    text = " ".join("".join(_printable(char) for char in raw).split())
    if len(text) <= limit:
        return text
    if limit <= len(ELLIPSIS):
        return text[:limit]
    return text[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS


# --- money and rates -------------------------------------------------------


def group_indian(amount: int) -> str:
    """Group digits the Indian way: the last three, then pairs (``52,80,000``)."""
    digits = str(abs(amount))
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while len(head) > 2:
        pairs.append(head[-2:])
        head = head[:-2]
    if head:
        pairs.append(head)
    grouped = ",".join(pairs[::-1] + [tail])
    return f"-{grouped}" if amount < 0 else grouped


def group_western(amount: int) -> str:
    """Group digits in threes (``5,280,000``)."""
    return f"{amount:,}"


def inr(amount: int) -> str:
    """Format whole rupees, for example ``INR 52,80,000``."""
    return f"INR {group_indian(amount)}"


def inr_signed(amount: int) -> str:
    """Format a change in whole rupees with its sign, for example ``+INR 4,80,000``."""
    sign = "-" if amount < 0 else "+"
    return f"{sign}INR {group_indian(abs(amount))}"


def percent(bps: int) -> str:
    """Format basis points as a percentage without trailing zeros.

    ``1000`` is ``10%`` and ``409`` is ``4.09%``. Integer arithmetic only, so
    the text is exactly the basis points and never a rounded float.
    """
    whole, hundredths = divmod(abs(bps), 100)
    text = f"{whole}.{hundredths:02d}".rstrip("0").rstrip(".")
    return f"-{text}%" if bps < 0 else f"{text}%"


# --- instants --------------------------------------------------------------


def _india(epoch: int) -> datetime:
    return EPOCH + timedelta(seconds=epoch + IST_OFFSET_SECONDS)


def ist_clock(epoch: int) -> str:
    """Render an instant as an India clock time, for example ``4:12 pm``."""
    seconds = (epoch + IST_OFFSET_SECONDS) % SECONDS_PER_DAY
    hour, minute = seconds // 3600, seconds % 3600 // 60
    return f"{hour % 12 or 12}:{minute:02d} {'am' if hour < 12 else 'pm'}"


def ist_day(epoch: int) -> str:
    """Render the India calendar day of an instant, for example ``Mon 14 Dec 2026``."""
    local = _india(epoch)
    return (
        f"{_WEEKDAYS[local.weekday()]} {local.day} "
        f"{_MONTHS[local.month - 1]} {local.year}"
    )


def ist_when(epoch: int, reference: Optional[int] = None) -> str:
    """Render an instant for a reader standing at ``reference``.

    Three forms, all in India time: the clock time alone when both fall on
    the same India day (``4:12 pm``), because the day is then obvious; the
    clock time with weekday and date otherwise (``3:30 pm on Sun 13 Dec
    2026``), so that yesterday's 3:30 pm is never mistaken for today's. The
    year is always part of the date, so an instant in another year reads
    unambiguously too. Without a reference the long form is used.
    """
    if reference is not None and _india(epoch).date() == _india(reference).date():
        return ist_clock(epoch)
    return f"{ist_clock(epoch)} on {ist_day(epoch)}"


def span(minutes: int) -> str:
    """Render a length of time in minutes, with hours once it is long."""
    minutes = abs(minutes)
    if minutes == 1:
        return "1 minute"
    if minutes < 120:
        return f"{minutes} minutes"
    hours, rest = divmod(minutes, 60)
    if hours >= 48:
        return f"{hours // 24} days {hours % 24} h"
    return f"{hours} h {rest:02d} min"
