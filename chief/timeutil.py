"""Instants as whole UTC epoch seconds, displayed in India time.

Records spell the same moment with different offsets, so comparing the raw
text would let future records leak into an answer. Everything is therefore
reduced to an integer once, at the edge, and compared as integers afterwards.

Nothing is rounded on the way in. A stamp finer than a second is refused
rather than truncated, because truncation would make two different moments
compare equal and let the later one count as already recorded.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Optional

__all__ = ["IST_OFFSET_SECONDS", "format_ist", "parse_instant"]

IST_OFFSET_SECONDS = 5 * 3600 + 30 * 60

_EPOCH = datetime(1970, 1, 1)
_ONE_SECOND = timedelta(seconds=1)

# Instants are kept a day inside the calendar the standard library can render.
# Shifting one to India time, or by the few minutes a rule adds or subtracts,
# can then never overflow.
_SECONDS_PER_DAY = 24 * 3600
_EARLIEST = (datetime.min - _EPOCH) // _ONE_SECOND + _SECONDS_PER_DAY
_LATEST = (datetime.max - _EPOCH) // _ONE_SECOND - _SECONDS_PER_DAY

# Every quantifier is bounded and nothing is nested, so matching is linear.
_STAMP = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt ]([0-9]{2}):([0-9]{2})"
    r"(?::([0-9]{2})(?:[.,]([0-9]{1,9}))?)?"
    r"(?:[Zz]|([+-])([0-9]{2})(?::?([0-9]{2}))?)"
)


def parse_instant(text: str) -> int:
    """Return the UTC epoch second named by an ISO-8601 stamp.

    Accepts ``Z`` or any numeric offset (``+05:30``, ``+0530``, ``+05``) and
    optional seconds. A fraction of a second is accepted only when it is zero.
    Raises ``ValueError`` for a stamp without an offset, because a naive time
    cannot be ordered against the others; for a non-zero fraction, because a
    whole second cannot hold it; for anything that is not a real calendar
    moment; and for a moment too close to either end of the calendar to be
    displayed.
    """
    if not isinstance(text, str):
        raise ValueError(f"expected a timestamp string, got {type(text).__name__}")
    return _parse(text)


# Bounded memo of a pure function: a dataset reuses a small set of stamps.
@lru_cache(maxsize=8192)
def _parse(text: str) -> int:
    match = _STAMP.fullmatch(text)
    if match is None:
        raise ValueError(f"not an ISO-8601 timestamp with a UTC offset: {text!r}")
    year, month, day, hour, minute, second, fraction, sign, off_hours, off_minutes = (
        match.groups()
    )
    if fraction is not None and fraction.strip("0"):
        raise ValueError(f"timestamp is finer than one second, which is not supported: {text!r}")
    try:
        local = datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second or 0)
        )
    except ValueError as error:
        raise ValueError(f"impossible timestamp {text!r}: {error}") from None
    epoch = (local - _EPOCH) // _ONE_SECOND - _offset_seconds(text, sign, off_hours, off_minutes)
    if not _EARLIEST <= epoch <= _LATEST:
        raise ValueError(f"timestamp is outside the supported range of years: {text!r}")
    return epoch


def _offset_seconds(
    text: str, sign: Optional[str], hours_text: Optional[str], minutes_text: Optional[str]
) -> int:
    """Seconds east of UTC for a matched offset; ``sign`` is ``None`` for ``Z``."""
    if sign is None:
        return 0
    hours, minutes = int(hours_text or 0), int(minutes_text or 0)
    if hours > 23 or minutes > 59:
        raise ValueError(f"impossible UTC offset in timestamp {text!r}")
    offset = hours * 3600 + minutes * 60
    return -offset if sign == "-" else offset


@lru_cache(maxsize=2048)
def format_ist(epoch: int) -> str:
    """Render an epoch second in India time, truncated to the minute.

    Raises ``ValueError`` for an instant the calendar cannot express; no
    instant returned by :func:`parse_instant` is that far out, even after a
    rule has shifted it by minutes.
    """
    try:
        local = _EPOCH + timedelta(seconds=epoch + IST_OFFSET_SECONDS)
    except OverflowError:
        raise ValueError(f"instant is outside the supported range of years: {epoch!r}") from None
    # Built by hand: how ``strftime`` pads a year below 1000 varies by platform.
    return (
        f"{local.year:04d}-{local.month:02d}-{local.day:02d}"
        f"T{local.hour:02d}:{local.minute:02d}+05:30"
    )
