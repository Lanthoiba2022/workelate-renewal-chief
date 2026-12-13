"""Evidence behind an answer: what supported each claim and what was set aside.

A trace is optional. The engine fills one only when the caller passes it, so a
plain run never pays for collecting evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

__all__ = ["REJECTED", "USED", "Evidence", "Trace"]

USED = "used"
REJECTED = "rejected"


@dataclass(frozen=True)
class Evidence:
    """One record's part in one decision group."""

    group: str
    table: str
    record_id: str
    verdict: str
    note: str


class Trace:
    """Collects evidence and derived figures while one question is answered.

    ``items`` keeps the order in which records were examined. ``facts`` holds,
    per decision group, the derived values an explanation needs but the graded
    answer does not carry. A trace only ever receives records the question was
    allowed to see: same organisation, same room, visible at its instant.
    """

    __slots__ = ("items", "facts")

    def __init__(self) -> None:
        self.items: List[Evidence] = []
        self.facts: Dict[str, Dict[str, Any]] = {}

    def used(self, group: str, table: str, record_id: str, note: str) -> None:
        """Record a row that supports a claim in ``group``."""
        self.items.append(Evidence(group, table, record_id, USED, note))

    def rejected(self, group: str, table: str, record_id: str, reason: str) -> None:
        """Record a tempting row that was set aside, with the reason."""
        self.items.append(Evidence(group, table, record_id, REJECTED, reason))

    def fact(self, group: str, name: str, value: Any) -> None:
        """Store one derived value for ``group``."""
        self.facts.setdefault(group, {})[name] = value
