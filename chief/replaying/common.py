"""Names, limits and small helpers shared by every part of the replay."""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from chief import textsafe
from chief.engine import GROUPS
from chief.simulator import LABEL_LIMIT, Draft
from chief.timeutil import parse_instant

__all__ = [
    "AREAS",
    "DIGEST_LENGTH",
    "EXCERPT_LIMIT",
    "LABEL_LIMIT",
    "LINE_LIMIT",
    "NAME_LIMIT",
    "REASON_LIMIT",
    "REQUEST_LIMIT",
    "SIMULATED_NOTICE",
    "Answer",
    "Drafter",
    "Event",
    "Question",
    "digest",
    "instant_of",
    "plain",
    "refused",
    "when",
]

Answer = Mapping[str, Optional[Mapping[str, Any]]]
Question = Mapping[str, str]
Event = Tuple[str, Dict[str, Any]]
Drafter = Callable[[Question, Answer], Iterable[Draft]]

AREAS = ("responsibility", "price", "approval", "delivery", "next_step", "reminder")
SIMULATED_NOTICE = (
    "Simulated: nothing is sent, booked, signed or scheduled, "
    "and the input is never written to."
)

AGREEMENT, PRICE, APPROVAL, FOLLOWUP, NEXT = GROUPS

NAME_LIMIT = 60
EXCERPT_LIMIT = 60
# One sentence of reasoning: room for two labels side by side.
REASON_LIMIT = 2 * LABEL_LIMIT
# One whole line of narration, which can quote a label and several ids.
LINE_LIMIT = 4 * LABEL_LIMIT
DIGEST_LENGTH = 16

# Far more requests about one task than any renewal collects. The walk stops
# here, so a crafted folder cannot make one report grow without bound.
REQUEST_LIMIT = 100


def refused(groups: Answer) -> bool:
    """Whether an answer is the refusal: all five groups empty."""
    return all(groups.get(group) is None for group in GROUPS)


def instant_of(text: Any) -> Optional[int]:
    """The instant a stamp names, or ``None`` when it names none."""
    try:
        return parse_instant(text)
    except (TypeError, ValueError):
        return None


def when(instant: Optional[int], reference: Optional[int]) -> str:
    """India time for a reader standing at ``reference``; the day only when it differs."""
    return "an unknown time" if instant is None else textsafe.ist_when(instant, reference)


def digest(data: str) -> str:
    """A short SHA-256 of some text, enough to compare two results by eye."""
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:DIGEST_LENGTH]


def plain(value: Any) -> Any:
    """Copy report data, cleaning every string as all record text is cleaned.

    Ids and names come from records written by other people; once cleaned
    they carry no control characters into a terminal or a JSON consumer. A
    safe printable id is left exactly as it was.
    """
    if isinstance(value, Mapping):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return textsafe.clean(value, LINE_LIMIT) if isinstance(value, str) else value
