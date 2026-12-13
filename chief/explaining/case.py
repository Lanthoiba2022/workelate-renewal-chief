"""One authorised answer with its trace, read for explanation.

Privacy rests on the trace. Apart from the people it names, an explanation
looks up only records the trace already holds, and the trace only ever
receives rows of the question's own organisation and room, recorded by the
question's instant. Every piece of record text is stripped of control
characters and cut to length before it is stored in the data.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from chief import rules
from chief.store import Store
from chief.textsafe import clean, ist_when, percent
from chief.timeutil import format_ist, parse_instant
from chief.trace import Evidence, Trace

__all__ = [
    "AGREEMENT",
    "APPROVAL",
    "FOLLOWUP",
    "NEXT",
    "PRICE",
    "Case",
    "Data",
    "address",
    "ident",
    "label",
    "rate",
    "when",
]

AGREEMENT, PRICE, APPROVAL, FOLLOWUP, NEXT = rules.GROUPS

# Lengths record text is cut to before it is stored, by what the text is.
ID_LIMIT = 64
NAME_LIMIT = 80
ADDRESS_LIMIT = 120
TITLE_LIMIT = 120
QUOTE_LIMIT = 200
EXCERPT_LIMIT = 80
QUESTION_LIMIT = 300
REASON_LIMIT = 160

Data = Dict[str, Any]


class Case:
    """One authorised answer with its trace, read for explanation."""

    __slots__ = ("store", "org", "now", "question", "answer", "facts", "items", "_seen")

    def __init__(
        self, store: Store, question: Mapping[str, Any], answer: Mapping[str, Any], trace: Trace
    ) -> None:
        self.store = store
        self.org: str = question["org"]
        self.now = parse_instant(question["at"])
        self.question = question
        self.answer = answer
        self.facts = trace.facts
        self.items = trace.items
        self._seen = frozenset((item.table, item.record_id) for item in trace.items)

    def fact(self, group: str, name: str) -> Any:
        """One derived value of a decision group, or ``None``."""
        return self.facts.get(group, {}).get(name)

    def available(self, group: str) -> bool:
        return bool(self.fact(group, "available"))

    def record(self, table: str, record_id: Optional[str]) -> Optional[Any]:
        """A record by id, but only one the trace has already vouched for."""
        if record_id is None or (table, record_id) not in self._seen:
            return None
        return self.store.record(table, self.org, record_id)

    def items_of(self, verdict: str, group: str, table: str) -> List[Evidence]:
        return [
            item
            for item in self.items
            if item.verdict == verdict and item.group == group and item.table == table
        ]

    def person(self, staff_id: Optional[str]) -> Optional[Data]:
        """A staff member of the question's organisation as id and name."""
        if staff_id is None:
            return None
        found = self.store.staff(self.org, staff_id)
        name = "" if found is None else clean(found.name, NAME_LIMIT)
        return {"id": clean(staff_id, ID_LIMIT), "name": name}

    def sender(self, mail_address: Optional[str]) -> str:
        """Who an address belongs to: a colleague with their id, else the address.

        The id matters: two people can share a name, and only the id says
        which of them wrote.
        """
        if mail_address is None:
            return "an unknown sender"
        found = self.store.staff_by_email(self.org, mail_address)
        if found is not None:
            return label(self.person(found.id))
        return clean(mail_address, ADDRESS_LIMIT)

    def moment(self, instant: Any) -> Optional[Data]:
        """An instant as its India timestamp and as words for this reader."""
        if instant is None:
            return None
        epoch = parse_instant(instant) if isinstance(instant, str) else instant
        return {"at": format_ist(epoch), "text": ist_when(epoch, self.now)}

    def when(self, instant: Any) -> str:
        """An instant as words for this reader."""
        return when(self.moment(instant))

    def minutes_until(self, stamp: Optional[str]) -> Optional[int]:
        return None if stamp is None else (parse_instant(stamp) - self.now) // 60

    def names(self) -> Dict[str, str]:
        """Names of the staff this case involves, by id, for the drafts."""
        ids = (
            self.question["viewer"],
            self.fact(FOLLOWUP, "owner"),
            self.fact(FOLLOWUP, "task_owner"),
            self.fact(FOLLOWUP, "receipt_sender"),
            self.fact(FOLLOWUP, "owner_at_receipt"),
            self.fact(APPROVAL, "vp_officer"),
            self.fact(APPROVAL, "finance_officer"),
            self.fact(NEXT, "reminder_owner"),
        )
        found: Dict[str, str] = {}
        for staff_id in ids:
            person = self.person(staff_id)
            if person is not None and person["name"]:
                found[staff_id] = person["name"]
        return found


def ident(value: Any) -> Optional[str]:
    """A record or staff identifier, cleaned; ``None`` stays ``None``."""
    return None if value is None else clean(value, ID_LIMIT)


def address(value: Any) -> Optional[str]:
    """A mail address, cleaned; ``None`` stays ``None``."""
    return None if value is None else clean(value, ADDRESS_LIMIT)


def label(person: Optional[Mapping[str, str]]) -> str:
    """A person as ``Name (id)``; the bare id when no name is on file."""
    if person is None:
        return "nobody"
    return f"{person['name']} ({person['id']})" if person["name"] else person["id"]


def when(moment: Optional[Mapping[str, str]]) -> str:
    """The words of a moment built by :meth:`Case.moment`."""
    return "an unknown time" if moment is None else moment["text"]


def rate(amount: int, bps: int) -> Data:
    """An amount with its rate in basis points and as a percentage."""
    return {"amount": amount, "bps": bps, "percent": percent(bps)}
