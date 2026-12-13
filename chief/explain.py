"""One answer, explained to the person who asked.

:func:`explain` turns an answer and its evidence trace into plain data: the
verdict on the buses, the reservation and the price as two separate matters,
who has to do what now, the records behind each claim, the records that were
set aside, and the wording prepared for review. :func:`render` turns that
data into text for a terminal. Keeping the two apart lets any other front end
read the same data.

Privacy rests on the trace. Apart from the people it names, an explanation
looks up only records the trace already holds, and the trace only ever
receives rows of the question's own organisation and room, recorded by the
question's instant. A viewer without a current grant gets one sentence and
nothing about the task. Every piece of record text is stripped of control
characters and cut to length before it is stored in the data.

Everything shown is a proposal. Nothing is sent, booked, signed or scheduled.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from chief import drafts, rules
from chief.engine import QUESTIONS_FILE, Engine
from chief.evidence import ACCESS
from chief.records import (
    ACCESS_TABLE,
    CHAT_TABLE,
    DELIVERED,
    DOCUMENT_TABLE,
    HANDOFF_TABLE,
    MAIL_TABLE,
    POLICY_TABLE,
    REMINDER_TABLE,
    SIGNOFF_TABLE,
    TASK_TABLE,
)
from chief.store import Store
from chief.textsafe import clean, inr, inr_signed, ist_day, ist_when, percent, span
from chief.timeutil import format_ist, parse_instant
from chief.trace import REJECTED, USED, Evidence, Trace

__all__ = ["NO_ACCESS", "NO_AUTHORITY", "add_parser", "explain", "find_question", "render", "run"]

NO_ACCESS = "The viewer has no current access to that room. Nothing can be shown."
NO_AUTHORITY = (
    "Nothing here authorises agreeing a price. A price change needs its own "
    "sign-offs and signatures."
)

EXIT_OK = 0
EXIT_USAGE = 2

_AGREEMENT, _PRICE, _APPROVAL, _FOLLOWUP, _NEXT = rules.GROUPS

_ID_LIMIT = 64
_NAME_LIMIT = 80
_ADDRESS_LIMIT = 120
_TITLE_LIMIT = 120
_QUOTE_LIMIT = 200
_EXCERPT_LIMIT = 80
_QUESTION_LIMIT = 300
_REASON_LIMIT = 160

# How much of the set-aside evidence is spelled out. A busy room rejects
# dozens of rows for the same reason; past these counts only totals are kept.
_MAX_REASONS = 8
_MAX_RECORDS = 5

# A percentage quoted in a letter. Bounded repeats only, so matching is linear.
_PERCENT = re.compile(r"([0-9]{1,4})(?:\.([0-9]{1,2}))?\s?%")
_LETTER_SCAN = 4000

Data = Dict[str, Any]


# --- reading one case ------------------------------------------------------


class _Case:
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
        name = "" if found is None else clean(found.name, _NAME_LIMIT)
        return {"id": clean(staff_id, _ID_LIMIT), "name": name}

    def sender(self, address: Optional[str]) -> str:
        """Who an address belongs to: a colleague with their id, else the address.

        The id matters: two people can share a name, and only the id says
        which of them wrote.
        """
        if address is None:
            return "an unknown sender"
        found = self.store.staff_by_email(self.org, address)
        if found is not None:
            return _tag(self.person(found.id))
        return clean(address, _ADDRESS_LIMIT)

    def moment(self, instant: Any) -> Optional[Data]:
        """An instant as its India timestamp and as words for this reader."""
        if instant is None:
            return None
        epoch = parse_instant(instant) if isinstance(instant, str) else instant
        return {"at": format_ist(epoch), "text": ist_when(epoch, self.now)}

    def minutes_until(self, stamp: Optional[str]) -> Optional[int]:
        return None if stamp is None else (parse_instant(stamp) - self.now) // 60

    def names(self) -> Dict[str, str]:
        """Names of the staff this case involves, by id, for the drafts."""
        ids = (
            self.question["viewer"],
            self.fact(_FOLLOWUP, "owner"),
            self.fact(_FOLLOWUP, "task_owner"),
            self.fact(_FOLLOWUP, "receipt_sender"),
            self.fact(_FOLLOWUP, "owner_at_receipt"),
            self.fact(_APPROVAL, "vp_officer"),
            self.fact(_APPROVAL, "finance_officer"),
            self.fact(_NEXT, "reminder_owner"),
        )
        found: Dict[str, str] = {}
        for staff_id in ids:
            person = self.person(staff_id)
            if person is not None and person["name"]:
                found[staff_id] = person["name"]
        return found


def _ident(value: Any) -> Optional[str]:
    return None if value is None else clean(value, _ID_LIMIT)


def _label(person: Optional[Mapping[str, str]]) -> str:
    """A person as ``Name (id)``; the bare id when no name is on file."""
    if person is None:
        return "nobody"
    return f"{person['name']} ({person['id']})" if person["name"] else person["id"]


def _tag(person: Optional[Mapping[str, str]]) -> str:
    """A person as ``Name [id]``, for use inside a bracketed aside."""
    if person is None:
        return "nobody"
    return f"{person['name']} [{person['id']}]" if person["name"] else person["id"]


def _text(moment: Optional[Mapping[str, str]]) -> str:
    return "an unknown time" if moment is None else moment["text"]


def _rate(amount: int, bps: int) -> Data:
    return {"amount": amount, "bps": bps, "percent": percent(bps)}


# --- the explanation as data -----------------------------------------------


def find_question(engine: Engine, question_id: str) -> Optional[Mapping[str, str]]:
    """Return the loaded question with this id, or ``None``."""
    for question in engine.questions:
        if question["id"] == question_id:
            return question
    return None


def explain(engine: Engine, question: Mapping[str, Any]) -> Data:
    """Explain the answer to one question as plain JSON-serialisable data.

    Without a current grant the result says only that access is refused: it
    carries the question's own id and time and nothing about the task.
    """
    trace = Trace()
    answer = engine.answer(question, trace)
    if not trace.facts.get(ACCESS, {}).get("granted"):
        return _refusal(question)
    case = _Case(engine.store, question, answer, trace)
    return {
        "access": {"granted": True},
        "simulated": True,
        "question": _question(case),
        "verdict": _verdict(case),
        "buses": _buses(case),
        "price": _price(case),
        "next": _next(case),
        "evidence": _evidence(case),
        "set_aside": _set_aside(case),
        "prepared": _prepared(case),
        # A copy, because the engine shares its answer with later replays.
        "answer": _plain(answer),
    }


def _plain(value: Any) -> Any:
    """Copy an answer, cleaning its strings like every other record text."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return clean(value, _ADDRESS_LIMIT) if isinstance(value, str) else value


def _refusal(question: Mapping[str, Any]) -> Data:
    now = parse_instant(question["at"])
    return {
        "access": {"granted": False},
        "simulated": True,
        "question": {
            "id": _ident(question.get("id")),
            "asked": {"at": format_ist(now), "text": ist_when(now)},
        },
        "message": NO_ACCESS,
    }


def _question(case: _Case) -> Data:
    task = case.store.task(case.org, case.question["task"])
    cutoff = case.fact(_AGREEMENT, "cutoff")
    return {
        "id": _ident(case.question.get("id")),
        "text": clean(case.question.get("text"), _QUESTION_LIMIT),
        "asked_by": case.person(case.question["viewer"]),
        "asked": dict(case.moment(case.now) or {}, day=ist_day(case.now)),
        "task": {
            "id": _ident(case.question["task"]),
            "title": "" if task is None else clean(task.title, _TITLE_LIMIT),
        },
        "cutoff": case.moment(cutoff),
        "minutes_to_cutoff": case.minutes_until(cutoff),
    }


# --- verdict ---------------------------------------------------------------


def _verdict(case: _Case) -> Data:
    """Say in one line where the buses stand."""
    follow = case.answer[_FOLLOWUP]
    if follow["receipt"] is not None:
        return _verdict_reserved(case)
    if follow["state"] == rules.EXPIRED:
        return _verdict_missed(case)
    if not case.available(_AGREEMENT):
        return {
            "status": "unknown",
            "headline": "CANNOT CONFIRM A RESERVATION",
            "summary": (
                "The task's signed agreement cannot be used: "
                f"{clean(case.fact(_AGREEMENT, 'reason'), _REASON_LIMIT)}. Without it the "
                "booking desk, the lot and the cut-off are unknown, so no message can "
                "be counted as a reservation."
            ),
            "missing": [],
        }
    return _verdict_open(case)


def _verdict_reserved(case: _Case) -> Data:
    kept = case.answer[_FOLLOWUP]["state"] == rules.KEPT
    received = _text(case.moment(case.fact(_FOLLOWUP, "receipt_at")))
    sender = _label(case.person(case.fact(_FOLLOWUP, "receipt_sender")))
    due = _text(case.moment(case.fact(_FOLLOWUP, "due")))
    cutoff = _text(case.moment(case.fact(_FOLLOWUP, "cutoff")))
    timing = (
        f"That is within the promise of {due}, so the promise was kept."
        if kept
        else f"That is after the promise of {due}, so the promise was late."
    )
    return {
        "status": "reserved",
        "headline": "RESERVED",
        "summary": (
            f"A valid request reached the booking desk at {received}, sent by {sender}. "
            f"The receipt is mail {_ident(case.answer[_FOLLOWUP]['receipt'])}. {timing} "
            f"It was before the supplier cut-off of {cutoff}, so the buses are held."
        ),
        "missing": [],
    }


def _verdict_missed(case: _Case) -> Data:
    cutoff = case.fact(_FOLLOWUP, "cutoff")
    since = -(case.minutes_until(cutoff) or 0)
    return {
        "status": "window_missed",
        "headline": "WINDOW MISSED - NOT RESERVED",
        "summary": (
            f"The supplier cut-off passed at {_text(case.moment(cutoff))}, {span(since)} ago, "
            "and no valid request had reached the booking desk. The buses are not secured."
        ),
        "missing": _missing(case),
    }


def _verdict_open(case: _Case) -> Data:
    due = case.fact(_FOLLOWUP, "due")
    late = case.minutes_until(due) or 0
    left = case.minutes_until(case.fact(_FOLLOWUP, "cutoff")) or 0
    promise = (
        f"The request promised for {_text(case.moment(due))} is {span(late)} overdue."
        if case.answer[_FOLLOWUP]["state"] == rules.OVERDUE
        else f"The request is promised for {_text(case.moment(due))}, which has not passed yet."
    )
    return {
        "status": "not_reserved",
        "headline": "NOT RESERVED",
        "summary": (
            f"No valid request has reached the booking desk. {promise} "
            f"{span(left).capitalize()} are left before the supplier cut-off."
        ),
        "missing": _missing(case),
    }


def _missing(case: _Case) -> List[str]:
    """What exactly a message needs in order to count as the reservation."""
    cutoff = _text(case.moment(case.fact(_FOLLOWUP, "cutoff")))
    return [
        f"is delivered to {_address(case.fact(_FOLLOWUP, 'desk'))}",
        f"starts with exactly \"{_hold_words(case)}\"",
        "is sent by the owner at that moment or by the procurement lead",
        f"arrives before {cutoff}, and not before the task was created",
    ]


def _hold_words(case: _Case) -> Optional[str]:
    """The exact opening of a valid request, trailing space included."""
    lot = case.fact(_FOLLOWUP, "lot")
    return None if lot is None else rules.hold_prefix(clean(lot, _ID_LIMIT))


# --- buses -----------------------------------------------------------------


def _buses(case: _Case) -> Data:
    """Who owns the promise, where it stands and what a valid request needs."""
    follow = case.answer[_FOLLOWUP]
    handoff = case.record(HANDOFF_TABLE, follow["handoff"])
    cutoff = case.fact(_FOLLOWUP, "cutoff")
    attempts = case.items_of(REJECTED, _FOLLOWUP, MAIL_TABLE)
    return {
        "known": case.available(_AGREEMENT),
        "owner": case.person(follow["owner"]),
        "task_owner": case.person(case.fact(_FOLLOWUP, "task_owner")),
        "handoff": None
        if handoff is None
        else {"id": _ident(handoff.id), "accepted": case.moment(handoff.at)},
        "promise": {
            "due": case.moment(follow["due"]),
            "state": follow["state"],
            "reason": clean(case.fact(_FOLLOWUP, "state_basis"), _REASON_LIMIT),
        },
        "desk": _address(case.fact(_FOLLOWUP, "desk")),
        "lot": _ident(case.fact(_FOLLOWUP, "lot")),
        "hold_prefix": _hold_words(case),
        "cutoff": case.moment(cutoff),
        "minutes_to_cutoff": case.minutes_until(cutoff),
        "valid_request": _missing(case) if case.available(_AGREEMENT) else [],
        "receipt": _receipt(case),
        "attempts_set_aside": len(attempts),
    }


def _address(value: Any) -> Optional[str]:
    return None if value is None else clean(value, _ADDRESS_LIMIT)


def _receipt(case: _Case) -> Optional[Data]:
    receipt = case.answer[_FOLLOWUP]["receipt"]
    if receipt is None:
        return None
    sender = case.fact(_FOLLOWUP, "receipt_sender")
    as_owner = sender is not None and sender == case.fact(_FOLLOWUP, "owner_at_receipt")
    return {
        "id": _ident(receipt),
        "delivered": case.moment(case.fact(_FOLLOWUP, "receipt_at")),
        "sender": case.person(sender),
        "sender_role": "owner at that moment" if as_owner else "procurement lead",
        "timing": case.answer[_FOLLOWUP]["state"],
    }


# --- price -----------------------------------------------------------------


def _price(case: _Case) -> Data:
    """What is paid, what is offered and how far the offer has been approved."""
    return {
        "charges": _charges(case),
        "offer": _offer(case),
        "policy": _policy(case),
        "sign_offs": _sign_offs(case),
        "cleared": bool(case.answer[_APPROVAL]["cleared"]),
        "contact": _contact(case),
        "authorises_agreement": False,
        "caution": NO_AUTHORITY,
    }


def _unavailable(case: _Case, group: str) -> Data:
    return {"available": False, "reason": clean(case.fact(group, "reason"), _REASON_LIMIT)}


def _charges(case: _Case) -> Data:
    if not case.available(_AGREEMENT):
        return _unavailable(case, _AGREEMENT)
    riders = case.fact(_AGREEMENT, "riders") or {}
    return {
        "available": True,
        "source": _ident(case.fact(_AGREEMENT, "source")),
        "original_annual": case.fact(_AGREEMENT, "original"),
        "current_annual": case.fact(_AGREEMENT, "current"),
        "riders": [
            {
                "id": _ident(rider_id),
                "series": _ident(rider["series"]),
                "change_annual": rider["delta_annual"],
            }
            for rider_id, rider in riders.items()
        ],
    }


def _offer(case: _Case) -> Data:
    if not case.available(_PRICE):
        return _unavailable(case, _PRICE)
    fact = case.facts[_PRICE]
    letter = case.record(MAIL_TABLE, fact["letter"])
    over_original = fact["annual"] - case.fact(_AGREEMENT, "original")
    return {
        "available": True,
        "quote": _ident(fact["quote"]),
        "revision": fact["revision"],
        "letter": _ident(fact["letter"]),
        "received": None if letter is None else case.moment(letter.at),
        "fleet_annual": fact["fleet_annual"],
        "dispatch_annual": fact["dispatch_annual"],
        "annual": fact["annual"],
        "mobilisation_once": fact["mobilisation"],
        "year_one_total": fact["year_one"],
        "increase": _rate(fact["increase"], fact["bps"]),
        "increase_over_original": _over_original(case, over_original),
        "headline": _headline(fact, "" if letter is None else letter.body),
    }


def _over_original(case: _Case, amount: int) -> Optional[Data]:
    original = case.fact(_AGREEMENT, "original")
    if not original or original <= 0:
        return None
    return _rate(amount, rules.nearest_bps(amount, original))


def _headline(fact: Mapping[str, Any], letter_body: str) -> Optional[Data]:
    """Compare a fleet-only percentage with the real increase.

    A supplier can quote the rise in the fleet line and stay silent about the
    mandatory dispatch charge. When the two figures differ the reader is told
    which one a headline percentage is likely to be, and whether the letter
    in fact states it.
    """
    if fact["fleet_only_bps"] == fact["bps"] and fact["fleet_only_increase"] == fact["increase"]:
        return None
    return {
        "fleet_only": _rate(fact["fleet_only_increase"], fact["fleet_only_bps"]),
        "real": _rate(fact["increase"], fact["bps"]),
        "left_out_annual": fact["dispatch_annual"],
        "stated_in_letter": fact["fleet_only_bps"] in _stated_bps(letter_body),
    }


def _stated_bps(body: str) -> List[int]:
    """Percentages printed in a letter, as basis points."""
    found = []
    for whole, fraction in _PERCENT.findall(body[:_LETTER_SCAN]):
        found.append(int(whole) * 100 + int((fraction or "0").ljust(2, "0")))
    return found


def _policy(case: _Case) -> Data:
    if not case.available(_APPROVAL):
        return _unavailable(case, _APPROVAL)
    fact = case.facts[_APPROVAL]
    year_one = case.fact(_PRICE, "year_one")
    excess = None if year_one is None else year_one - fact["year_one_limit"]
    return {
        "available": True,
        "id": _ident(fact["policy"]),
        "max_bps": fact["max_bps"],
        "max_percent": percent(fact["max_bps"]),
        "year_one_limit": fact["year_one_limit"],
        "over_limit": bool(fact["over_limit"]),
        "rate_over": bool(fact.get("rate_over", False)),
        "year_one_over": bool(fact.get("year_one_over", False)),
        "year_one_excess": excess,
    }


def _sign_offs(case: _Case) -> Optional[Data]:
    """Each named officer's latest decision on the exact quote on the table."""
    if not case.available(_APPROVAL):
        return None
    over = bool(case.fact(_APPROVAL, "over_limit"))
    vp_words = (rules.EXCEPTION,) if over else (rules.APPROVED, rules.EXCEPTION)
    return {
        "quote": _ident(case.fact(_PRICE, "quote")),
        "revision": case.fact(_PRICE, "revision"),
        "vp": _vote(case, "vp", vp_words),
        "finance": _vote(case, "finance", (rules.CLEARED,)),
    }


def _vote(case: _Case, role: str, accepted: Tuple[str, ...]) -> Data:
    sign_off = case.record(SIGNOFF_TABLE, case.answer[_APPROVAL][role])
    decision = None if sign_off is None else clean(sign_off.decision, _ID_LIMIT)
    return {
        "officer": case.person(case.fact(_APPROVAL, f"{role}_officer")),
        "sign_off": None if sign_off is None else _ident(sign_off.id),
        "decision": decision,
        "signed": None if sign_off is None else case.moment(sign_off.at),
        "must_say": list(accepted),
        "counts": decision in accepted,
    }


def _contact(case: _Case) -> Data:
    chat = case.record(CHAT_TABLE, case.answer[_APPROVAL]["instruction"])
    return {
        "paused": bool(case.answer[_APPROVAL]["paused"]),
        "instruction": None if chat is None else _ident(chat.id),
        "written": None if chat is None else case.moment(chat.at),
        "writer": case.person(case.fact(_APPROVAL, "vp_officer")),
        "text": None if chat is None else clean(chat.text, _QUOTE_LIMIT),
    }


# --- next ------------------------------------------------------------------

_OWNER, _LEAD = "owner", "procurement lead"

# action -> (what it means in plain words, who has to act).
_ACTIONS: Mapping[str, Tuple[str, str]] = MappingProxyType(
    {
        rules.CLOSED: (
            "Nothing more is needed for the buses: the reservation is complete. "
            "The price stays a separate decision.",
            _LEAD,
        ),
        rules.ESCALATE: (
            "Flag the missed window internally and look for other capacity. "
            "Do not tell anyone the buses are secured.",
            _LEAD,
        ),
        rules.PAUSE_CONTACT: (
            "Ask the owner to resolve the VP's pause internally. No message goes to "
            "the supplier while the pause stands. The reservation is still open.",
            _OWNER,
        ),
        rules.REVIEW_PRICE: (
            "Review the approved price figures. The reservation is still open: "
            "no valid request has reached the booking desk.",
            _LEAD,
        ),
        rules.REQUEST_HOLD: (
            "Review and send a capacity-only hold request to the booking desk. "
            "It keeps the buses while the price is decided, and commits to no price. "
            "The procurement lead may send it instead of the owner.",
            _OWNER,
        ),
    }
)


_NO_AGREEMENT = (
    "Find the task's signed agreement first. Without it the booking desk and "
    "the lot are unknown, so no hold request can be prepared."
)


def _next(case: _Case) -> Data:
    """The proposed action, the person responsible and the reminder decision."""
    step = case.answer[_NEXT]
    meaning, role = _ACTIONS[step["action"]]
    if step["action"] == rules.REQUEST_HOLD and not case.available(_AGREEMENT):
        meaning = _NO_AGREEMENT
    staff_id = case.answer[_FOLLOWUP]["owner"] if role == _OWNER else case.question["viewer"]
    return {
        "action": step["action"],
        "meaning": meaning,
        "why": clean(case.fact(_NEXT, "basis"), _REASON_LIMIT),
        "responsible": dict(case.person(staff_id) or {}, role=role),
        "owner": case.person(case.answer[_FOLLOWUP]["owner"]),
        "reservation_open": step["action"] in (rules.PAUSE_CONTACT, rules.REVIEW_PRICE),
        "reminder": _reminder(case),
    }


def _reminder(case: _Case) -> Data:
    step = case.answer[_NEXT]
    ring = None if step["ring"] is None else parse_instant(step["ring"])
    return {
        "decision": step["reminder"],
        "text": drafts.reminder_sentence(
            case.answer, case.facts, now=case.now, names=case.names()
        ),
        "ring": case.moment(ring),
        "surface_now": ring is not None and ring <= case.now,
        "ledger": _ident(step["ledger"]),
        "live": bool(case.fact(_NEXT, "live")),
        "ledger_owner": case.person(case.fact(_NEXT, "reminder_owner")),
    }


# --- evidence --------------------------------------------------------------


def _evidence(case: _Case) -> List[Data]:
    """Each important claim with the record it rests on."""
    task = case.store.task(case.org, case.question["task"])
    claims = [] if task is None else [_claim(_FOLLOWUP, TASK_TABLE, task.id, _task_claim(case))]
    for item in case.items:
        if item.verdict == USED:
            describe = _CLAIMS.get((item.group, item.table), _plain_claim)
            claims.append(_claim(item.group, item.table, item.record_id, describe(case, item)))
    return claims


def _claim(section: str, table: str, record_id: str, text: str) -> Data:
    return {"section": section, "table": table, "record_id": _ident(record_id), "claim": text}


def _plain_claim(case: _Case, item: Evidence) -> str:
    return clean(item.note, _REASON_LIMIT)


def _task_claim(case: _Case) -> str:
    due = _text(case.moment(case.fact(_FOLLOWUP, "due")))
    owner = _label(case.person(case.fact(_FOLLOWUP, "task_owner")))
    return f"The promise: {owner} was to get a written request to the booking desk by {due}."


def _access_claim(case: _Case, item: Evidence) -> str:
    return f"{_label(case.person(case.question['viewer']))} holds a current grant for this room."


def _agreement_claim(case: _Case, item: Evidence) -> str:
    if item.record_id == case.fact(_AGREEMENT, "source"):
        return (
            f"Signed agreement: schedule {_ident(case.fact(_AGREEMENT, 'lot'))}, booking desk "
            f"{_address(case.fact(_AGREEMENT, 'desk'))}, cut-off "
            f"{_text(case.moment(case.fact(_AGREEMENT, 'cutoff')))}, fleet "
            f"{inr(case.fact(_AGREEMENT, 'original'))} a year."
        )
    rider = (case.fact(_AGREEMENT, "riders") or {}).get(item.record_id)
    if rider is None:
        return _plain_claim(case, item)
    return (
        f"Rider series {_ident(rider['series'])} is signed and in effect: "
        f"{inr_signed(rider['delta_annual'])} a year."
    )


def _quote_claim(case: _Case, item: Evidence) -> str:
    return (
        f"Latest valid offer: revision {case.fact(_PRICE, 'revision')}, "
        f"{inr(case.fact(_PRICE, 'annual'))} a year with mandatory dispatch."
    )


def _letter_claim(case: _Case, item: Evidence) -> str:
    letter = case.record(MAIL_TABLE, item.record_id)
    received = "" if letter is None else f" at {_text(case.moment(letter.at))}"
    return f"The offer was received from the supplier sender named in the agreement{received}."


def _policy_claim(case: _Case, item: Evidence) -> str:
    return (
        f"Policy in force: increase up to {percent(case.fact(_APPROVAL, 'max_bps'))}, "
        f"year one up to {inr(case.fact(_APPROVAL, 'year_one_limit'))}."
    )


def _sign_off_claim(case: _Case, item: Evidence) -> str:
    role = "VP" if item.record_id == case.answer[_APPROVAL]["vp"] else "Finance"
    sign_off = case.record(SIGNOFF_TABLE, item.record_id)
    decision = "" if sign_off is None else clean(sign_off.decision, _ID_LIMIT)
    when = "" if sign_off is None else f" at {_text(case.moment(sign_off.at))}"
    return f"{role} decision on this exact quote: \"{decision}\"{when}."


def _instruction_claim(case: _Case, item: Evidence) -> str:
    effect = "pauses supplier contact" if case.answer[_APPROVAL]["paused"] else "does not pause"
    return f"The VP's latest instruction on this task; it {effect}."


def _handoff_claim(case: _Case, item: Evidence) -> str:
    handoff = case.record(HANDOFF_TABLE, item.record_id)
    when = "" if handoff is None else f" at {_text(case.moment(handoff.at))}"
    owner = _label(case.person(case.answer[_FOLLOWUP]["owner"]))
    return f"Accepted handoff{when}: {owner} is now the owner."


def _receipt_claim(case: _Case, item: Evidence) -> str:
    received = _text(case.moment(case.fact(_FOLLOWUP, "receipt_at")))
    return f"The receipt: the first valid HOLD delivered to the booking desk, at {received}."


def _reminder_claim(case: _Case, item: Evidence) -> str:
    state = "open" if case.fact(_NEXT, "live") else "closed"
    owner = _label(case.person(case.fact(_NEXT, "reminder_owner")))
    due = _text(case.moment(case.fact(_NEXT, "reminder_due")))
    return f"Latest reminder on file: {state}, for {owner}, ringing at {due}."


_CLAIMS: Mapping[Tuple[str, str], Callable[[_Case, Evidence], str]] = MappingProxyType(
    {
        (ACCESS, ACCESS_TABLE): _access_claim,
        (_AGREEMENT, DOCUMENT_TABLE): _agreement_claim,
        (_PRICE, DOCUMENT_TABLE): _quote_claim,
        (_PRICE, MAIL_TABLE): _letter_claim,
        (_APPROVAL, POLICY_TABLE): _policy_claim,
        (_APPROVAL, SIGNOFF_TABLE): _sign_off_claim,
        (_APPROVAL, CHAT_TABLE): _instruction_claim,
        (_FOLLOWUP, HANDOFF_TABLE): _handoff_claim,
        (_FOLLOWUP, MAIL_TABLE): _receipt_claim,
        (_NEXT, REMINDER_TABLE): _reminder_claim,
    }
)


# --- evidence set aside ----------------------------------------------------

# (trace group, table) -> (stable key, heading), in the order shown.
_SET_ASIDE: Mapping[Tuple[str, str], Tuple[str, str]] = MappingProxyType(
    {
        (_FOLLOWUP, MAIL_TABLE): ("reservation_attempts", "Messages that reserved nothing"),
        (_FOLLOWUP, HANDOFF_TABLE): ("handoffs", "Handoffs that did not change the owner"),
        (_AGREEMENT, DOCUMENT_TABLE): ("agreement_documents", "Agreement papers not used"),
        (_PRICE, DOCUMENT_TABLE): ("quotes", "Quotes that cannot be used"),
        (_PRICE, MAIL_TABLE): ("quote_mails", "Mails with the quote, not the offer letter"),
        (_APPROVAL, POLICY_TABLE): ("policies", "Older policies"),
        (_APPROVAL, SIGNOFF_TABLE): ("sign_offs", "Sign-offs that do not count for this quote"),
        (_APPROVAL, CHAT_TABLE): ("chat", "Chat that is not the VP's instruction on this task"),
        (_NEXT, REMINDER_TABLE): ("reminders", "Older reminder rows"),
    }
)


def _set_aside(case: _Case) -> Data:
    """The rejected records, grouped, with one tempting mistake picked out."""
    groups = []
    for (group, table), (key, title) in _SET_ASIDE.items():
        items = case.items_of(REJECTED, group, table)
        if items:
            groups.append(_set_aside_group(case, key, title, items))
    return {
        "total": sum(group["total"] for group in groups),
        "tempting_mistake": _tempting_mistake(case),
        "groups": groups,
    }


def _set_aside_group(case: _Case, key: str, title: str, items: List[Evidence]) -> Data:
    """Fold the items of one group by reason, keeping a capped sample of each."""
    by_reason: Dict[str, List[Evidence]] = {}
    for item in items:
        by_reason.setdefault(clean(item.note, _REASON_LIMIT), []).append(item)
    reasons = [
        {
            "reason": reason,
            "count": len(held),
            "records": [_set_aside_record(case, item) for item in held[:_MAX_RECORDS]],
        }
        for reason, held in list(by_reason.items())[:_MAX_REASONS]
    ]
    return {
        "key": key,
        "title": title,
        "table": items[0].table,
        "total": len(items),
        "reasons": reasons,
        "more_reasons": max(0, len(by_reason) - _MAX_REASONS),
    }


def _set_aside_record(case: _Case, item: Evidence) -> Data:
    describe = _DETAILS.get(item.table)
    record = case.record(item.table, item.record_id)
    detail = "" if describe is None or record is None else describe(case, record)
    return {"record_id": _ident(item.record_id), "detail": detail}


def _mail_detail(case: _Case, mail: Any) -> str:
    return f"{_text(case.moment(mail.at))}, from {case.sender(mail.sender)}"


def _document_detail(case: _Case, document: Any) -> str:
    return "" if document.revision is None else f"revision {document.revision}"


def _sign_off_detail(case: _Case, sign_off: Any) -> str:
    decision = clean(sign_off.decision, _ID_LIMIT)
    return f"\"{decision}\" by {_tag(case.person(sign_off.by))}"


def _chat_detail(case: _Case, chat: Any) -> str:
    return f"from {_tag(case.person(chat.writer))}"


_DETAILS: Mapping[str, Callable[[_Case, Any], str]] = MappingProxyType(
    {
        CHAT_TABLE: _chat_detail,
        MAIL_TABLE: _mail_detail,
        DOCUMENT_TABLE: _document_detail,
        SIGNOFF_TABLE: _sign_off_detail,
    }
)


# --- the tempting mistake --------------------------------------------------


def _tempting_mistake(case: _Case) -> Optional[Data]:
    """Pick the one rejected record most likely to mislead a hurried reader.

    The order is fixed, so the same records always give the same choice: a
    message that reads like a reservation, then a quote with a higher revision
    than the one used, then a sign-off that seems to approve, then a chat.
    """
    for pick in (_hold_like, _higher_revision, _stale_sign_off, _stray_chat):
        found = pick(case)
        if found is not None:
            return found
    return None


def _mistake(kind: str, item: Evidence, looks: str, effect: str) -> Data:
    reason = clean(item.note, _REASON_LIMIT)
    return {
        "kind": kind,
        "table": item.table,
        "record_id": _ident(item.record_id),
        "why_tempting": looks,
        "why_set_aside": reason,
        "if_counted": effect,
    }


def _hold_like(case: _Case) -> Optional[Data]:
    """The failed reservation attempt that came closest to counting."""
    desk, prefix = case.fact(_FOLLOWUP, "desk"), case.fact(_FOLLOWUP, "hold_prefix")
    receipt_at = case.fact(_FOLLOWUP, "receipt_at")
    before = None if receipt_at is None else parse_instant(receipt_at)
    best: Optional[Tuple[Evidence, Any, List[str]]] = None
    best_rank: Tuple[Any, ...] = ()
    for item in case.items_of(REJECTED, _FOLLOWUP, MAIL_TABLE):
        mail = case.record(MAIL_TABLE, item.record_id)
        if mail is None or not mail.body.startswith(rules.HOLD_WORD):
            continue
        if before is not None and mail.at >= before:
            continue
        signs = _hold_signs(mail, desk, prefix)
        rank = (len(signs), mail.at, mail.id)
        if best is None or rank > best_rank:
            best, best_rank = (item, mail, signs), rank
    if best is None:
        return None
    item, mail, signs = best
    looks = (
        f"Mail {_ident(mail.id)}, {_mail_detail(case, mail)}, reads like the "
        f"reservation: {_and(signs)}."
    )
    effect = (
        "Counting it would wrongly show the buses as reserved."
        if before is None
        else "Counting it would wrongly move the reservation to an earlier time."
    )
    return _mistake("hold_like_message", item, looks, effect)


def _hold_signs(mail: Any, desk: Optional[str], prefix: Optional[str]) -> List[str]:
    """What a failed attempt got right, which is what makes it convincing."""
    signs = ["it opens with a HOLD line"]
    if prefix is not None and mail.body.startswith(prefix):
        signs.append("it names the right lot")
    if desk is not None and mail.to == desk:
        signs.append("it is addressed to the right booking desk")
    if mail.delivery == DELIVERED:
        signs.append("it was delivered")
    return signs


def _and(parts: List[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _higher_revision(case: _Case) -> Optional[Data]:
    """A rejected quote numbered above the revision actually used."""
    chosen = case.fact(_PRICE, "revision")
    best: Optional[Tuple[Evidence, Any]] = None
    best_rank: Tuple[Any, ...] = ()
    for item in case.items_of(REJECTED, _PRICE, DOCUMENT_TABLE):
        quote = case.record(DOCUMENT_TABLE, item.record_id)
        if quote is None or quote.revision is None:
            continue
        if chosen is not None and quote.revision <= chosen:
            continue
        rank = (quote.revision, quote.at, quote.id)
        if best is None or rank > best_rank:
            best, best_rank = (item, quote), rank
    if best is None:
        return None
    item, quote = best
    used = "no revision could be used" if chosen is None else f"revision {chosen} is used"
    looks = (
        f"Quote {_ident(quote.id)} is revision {quote.revision}, which looks like "
        f"the latest offer, yet {used}."
    )
    return _mistake("higher_revision", item, looks, "Counting it would misstate the price.")


def _stale_sign_off(case: _Case) -> Optional[Data]:
    """A rejected sign-off whose wording would seem to approve the price."""
    officers = (case.fact(_APPROVAL, "vp_officer"), case.fact(_APPROVAL, "finance_officer"))
    quote = case.fact(_PRICE, "quote")
    best: Optional[Tuple[Evidence, Any]] = None
    best_rank: Tuple[Any, ...] = ()
    for item in case.items_of(REJECTED, _APPROVAL, SIGNOFF_TABLE):
        sign_off = case.record(SIGNOFF_TABLE, item.record_id)
        if sign_off is None or sign_off.decision not in _APPROVING:
            continue
        other_quote = sign_off.by in officers and sign_off.quote != quote
        rank = (other_quote, sign_off.at, sign_off.id)
        if best is None or rank > best_rank:
            best, best_rank = (item, sign_off), rank
    if best is None:
        return None
    item, sign_off = best
    looks = (
        f"Sign-off {_ident(sign_off.id)} says {_sign_off_detail(case, sign_off)} "
        f"on quote {_ident(sign_off.quote)}, which reads like approval."
    )
    effect = (
        "A sign-off counts only for the exact quote revision, and only from an "
        "officer named in the current policy."
    )
    return _mistake("sign_off_does_not_count", item, looks, effect)


_APPROVING = (rules.APPROVED, rules.EXCEPTION, rules.CLEARED)


def _stray_chat(case: _Case) -> Optional[Data]:
    """A rejected chat, preferring one that reads like a pause."""
    best: Optional[Tuple[Evidence, Any]] = None
    best_rank: Tuple[Any, ...] = ()
    for item in case.items_of(REJECTED, _APPROVAL, CHAT_TABLE):
        chat = case.record(CHAT_TABLE, item.record_id)
        if chat is None:
            continue
        rank = (chat.text.startswith(rules.PAUSE_PREFIX), chat.at, chat.id)
        if best is None or rank > best_rank:
            best, best_rank = (item, chat), rank
    if best is None:
        return None
    item, chat = best
    looks = (
        f"Chat {_ident(chat.id)} from {_tag(case.person(chat.writer))} at "
        f"{_text(case.moment(chat.at))} says \"{clean(chat.text, _EXCERPT_LIMIT)}\"."
    )
    effect = (
        "Chat pauses supplier contact only when the policy VP writes it on this "
        "task, and chat never approves a price."
    )
    return _mistake("chat_does_not_count", item, looks, effect)


# --- prepared for review ---------------------------------------------------


def _prepared(case: _Case) -> Data:
    """The internal note, and the supplier draft when a hold request is due."""
    task = case.store.task(case.org, case.question["task"])
    names = case.names()
    reminder = drafts.internal_reminder(
        case.answer,
        case.facts,
        now=case.now,
        names=names,
        task_title="" if task is None else task.title,
    )
    draft, withheld = None, None
    try:
        draft = drafts.supplier_draft(case.answer, case.facts, names=names)
    except drafts.DraftError as error:
        # The reason is fixed wording from the drafts module, never record text.
        withheld = str(error)
    return {
        "simulated": True,
        "note": drafts.SIMULATED,
        "reminder": reminder.to_dict(),
        "supplier_draft": None if draft is None else draft.to_dict(),
        "supplier_draft_withheld": withheld,
    }


# --- text ------------------------------------------------------------------

_WIDTH = 78
_PARA_LIMIT = 2000
_BOLD, _RED, _GREEN, _YELLOW, _DIM, _RESET = "1", "1;31", "1;32", "1;33", "2", "0"
_VERDICT_COLOUR: Mapping[str, str] = MappingProxyType(
    {"reserved": _GREEN, "not_reserved": _RED, "window_missed": _RED}
)


# Stands in for a space that must not become a line break. Cleaned record
# text never contains it, because cleaning folds every kind of white space
# into a plain space.
_TIE = "\u00a0"


class _Page:
    """Collects the lines of one rendering; colour is applied here only.

    ``solid`` lists phrases that are never split across lines. The exact
    words a request must open with end in a space, and a line break there
    would hide it.
    """

    __slots__ = ("lines", "color", "solid")

    def __init__(self, color: bool, solid: Tuple[str, ...] = ()) -> None:
        self.lines: List[str] = []
        self.color = color
        self.solid = solid

    def paint(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[{_RESET}m" if self.color else text

    def heading(self, text: str, code: str = _BOLD) -> None:
        if self.lines:
            self.lines.append("")
        self.lines.append(self.paint(clean(text, _WIDTH), code))

    def para(self, text: str, indent: int = 2, bullet: str = "", code: str = "") -> None:
        """Add wrapped prose; a bullet hangs so that follow-on lines align.

        ``code`` colours the bullet. It is applied after wrapping, so colour
        never changes where a line breaks.
        """
        lead = " " * indent + bullet
        # The data is already clean. Cleaning again here means the page is
        # safe to print whoever built the data it was handed.
        text = clean(text, _PARA_LIMIT)
        for phrase in self.solid:
            text = text.replace(phrase, phrase.replace(" ", _TIE))
        wrapped = textwrap.wrap(
            text,
            width=_WIDTH,
            initial_indent=lead,
            subsequent_indent=" " * len(lead),
            break_long_words=False,
            break_on_hyphens=False,
        ) or [lead.rstrip()]
        if code and bullet:
            wrapped[0] = " " * indent + self.paint(bullet, code) + wrapped[0][len(lead):]
        self.lines.extend(line.replace(_TIE, " ") for line in wrapped)

    def field(self, label: str, text: str, width: int = 20) -> None:
        self.para(text, bullet=f"{label}:".ljust(width))

    def block(self, text: str) -> None:
        """Add text whose own line breaks matter, such as the body of a draft."""
        for line in text.split("\n"):
            if line:
                self.para(line, indent=4, bullet="| ")
            else:
                self.lines.append("    |")


def render(explanation: Mapping[str, Any], color: bool = False) -> str:
    """Render the data from :func:`explain` as text for a terminal."""
    if not explanation["access"]["granted"]:
        return explanation["message"] + "\n"
    prefix = explanation["buses"]["hold_prefix"]
    page = _Page(color, () if prefix is None else (f"\"{prefix}\"",))
    for section in _SECTIONS:
        section(page, explanation)
    return "\n".join(page.lines) + "\n"


def _render_question(page: _Page, data: Mapping[str, Any]) -> None:
    question = data["question"]
    page.heading(f"QUESTION {question['id']}")
    page.para(f"\"{question['text']}\"")
    page.para(
        f"Asked by {_label(question['asked_by'])} at {question['asked']['text']} "
        f"India time, {question['asked']['day']}."
    )
    page.para(f"Task: {question['task']['title']} ({question['task']['id']}).")
    page.para(
        "Supplier cut-off: " + _cutoff_words(question["cutoff"], question["minutes_to_cutoff"])
    )


def _cutoff_words(cutoff: Optional[Mapping[str, str]], minutes: Optional[int]) -> str:
    if cutoff is None or minutes is None:
        return "unknown, because the agreement cannot be read."
    if minutes < 0:
        return f"{cutoff['text']}. It passed {span(minutes)} ago."
    return f"{cutoff['text']}. {span(minutes).capitalize()} left."


def _render_verdict(page: _Page, data: Mapping[str, Any]) -> None:
    verdict = data["verdict"]
    code = _VERDICT_COLOUR.get(verdict["status"], _YELLOW)
    page.heading(f"VERDICT ON THE BUSES: {verdict['headline']}", code)
    page.para(verdict["summary"])
    if verdict["missing"]:
        page.para("Missing: a message that " + "; ".join(verdict["missing"]) + ".")


def _render_buses(page: _Page, data: Mapping[str, Any]) -> None:
    buses = data["buses"]
    page.heading("BUSES - what can be done about the reservation")
    page.field("Owner now", _owner_sentence(buses))
    promise = buses["promise"]
    page.field(
        "Promise",
        f"a written request by {_text(promise['due'])}. State: {promise['state']} "
        f"({promise['reason']}).",
    )
    if not buses["known"]:
        page.field("Booking desk", "unknown, because the agreement cannot be read.")
        return
    page.field("Booking desk", f"{buses['desk']} (lot {buses['lot']})")
    page.field("Cut-off", _cutoff_words(buses["cutoff"], buses["minutes_to_cutoff"]))
    receipt = buses["receipt"]
    if receipt is not None:
        page.field(
            "Receipt",
            f"mail {receipt['id']}, delivered {_text(receipt['delivered'])} by "
            f"{_label(receipt['sender'])}, the {receipt['sender_role']}. "
            f"Promise {receipt['timing']}.",
        )
    if receipt is None:
        page.para("A request counts only if it:")
        for need in buses["valid_request"]:
            page.para(need, indent=4, bullet="- ")
    if buses["attempts_set_aside"]:
        page.para(
            f"{buses['attempts_set_aside']} message(s) looked like an attempt and did "
            "not count. See EVIDENCE SET ASIDE."
        )


def _owner_sentence(buses: Mapping[str, Any]) -> str:
    owner = _label(buses["owner"])
    handoff = buses["handoff"]
    if handoff is None:
        return f"{owner}. No handoff has been accepted, so the task owner is still responsible."
    return (
        f"{owner}, by handoff {handoff['id']} accepted at {_text(handoff['accepted'])}. "
        f"Before that: {_label(buses['task_owner'])}."
    )


def _render_price(page: _Page, data: Mapping[str, Any]) -> None:
    price = data["price"]
    page.heading("PRICE - what can be agreed to pay (a separate decision)")
    _render_charges(page, price["charges"])
    _render_offer(page, price["offer"])
    _render_policy(page, price)
    _render_sign_offs(page, price)
    contact = price["contact"]
    page.field("Supplier contact", _contact_sentence(contact))
    page.para(price["caution"])


def _render_charges(page: _Page, charges: Mapping[str, Any]) -> None:
    if not charges["available"]:
        page.field("Agreement", f"not usable: {charges['reason']}.")
        return
    page.field(
        "Originally signed",
        f"{inr(charges['original_annual'])} a year (fleet only, agreement {charges['source']})",
    )
    riders = "; ".join(
        f"rider {rider['series']} {rider['id']}: {inr_signed(rider['change_annual'])}"
        for rider in charges["riders"]
    )
    page.field(
        "Paid today",
        f"{inr(charges['current_annual'])} a year "
        f"({riders or 'no rider in effect'})",
    )


def _render_offer(page: _Page, offer: Mapping[str, Any]) -> None:
    if not offer["available"]:
        page.field("Latest valid offer", f"none: {offer['reason']}.")
        return
    page.field(
        "Latest valid offer",
        f"{inr(offer['annual'])} a year (revision {offer['revision']}, quote "
        f"{offer['quote']}, letter {offer['letter']} received {_text(offer['received'])})",
    )
    page.field(
        "  made up of",
        f"fleet {inr(offer['fleet_annual'])} + mandatory dispatch "
        f"{inr(offer['dispatch_annual'])}",
    )
    page.field("Change", _change_sentence(offer))
    if offer["headline"] is not None:
        page.field("Headline figure", _headline_sentence(offer["headline"]))
    page.field(
        "One-time charge",
        f"mobilisation {inr(offer['mobilisation_once'])}, paid once. It is not part "
        "of the yearly cost.",
    )
    page.field("Year-one total", f"{inr(offer['year_one_total'])} (yearly cost plus mobilisation)")


def _change_sentence(offer: Mapping[str, Any]) -> str:
    change = offer["increase"]
    word = "less" if change["amount"] < 0 else "more"
    text = (
        f"{inr(abs(change['amount']))} a year {word} than is paid today "
        f"({percent(abs(change['bps']))})."
    )
    original = offer["increase_over_original"]
    if original is not None:
        word = "less" if original["amount"] < 0 else "more"
        text += (
            f" Against the original signed charge: {inr(abs(original['amount']))} "
            f"{word} ({percent(abs(original['bps']))})."
        )
    return text


def _headline_sentence(headline: Mapping[str, Any]) -> str:
    fleet, real = headline["fleet_only"], headline["real"]
    opening = (
        f"The supplier's letter says {fleet['percent']}. That counts"
        if headline["stated_in_letter"]
        else f"A supplier's headline percentage of {fleet['percent']} would count"
    )
    return (
        f"{opening} the fleet line only ({inr(fleet['amount'])}). It leaves out the "
        f"mandatory dispatch charge of {inr(headline['left_out_annual'])} a year. "
        f"The real change is {real['percent']} ({inr(real['amount'])})."
    )


def _render_policy(page: _Page, price: Mapping[str, Any]) -> None:
    policy = price["policy"]
    if not policy["available"]:
        page.field("Policy limits", f"none: {policy['reason']}.")
        return
    page.field(
        "Policy limits",
        f"increase up to {policy['max_percent']}; year one up to "
        f"{inr(policy['year_one_limit'])} (policy {policy['id']})",
    )
    if not price["offer"]["available"]:
        return
    rate = "OVER the limit" if policy["rate_over"] else "within the limit"
    year_one = (
        f"OVER the limit by {inr(policy['year_one_excess'])}"
        if policy["year_one_over"]
        else "within the limit"
    )
    page.field("  against them", f"increase {rate}; year one {year_one}.")


def _render_sign_offs(page: _Page, price: Mapping[str, Any]) -> None:
    votes = price["sign_offs"]
    if votes is None or votes["quote"] is None:
        page.field("Price cleared", "NO. There is nothing to sign off.")
        return
    page.para(f"Sign-offs on this exact quote (revision {votes['revision']}, {votes['quote']}):")
    page.para(_vote_sentence("VP", votes["vp"]), indent=4, bullet="- ")
    page.para(_vote_sentence("Finance", votes["finance"]), indent=4, bullet="- ")
    page.field("Price cleared", "YES, both sign-offs count." if price["cleared"] else "NO.")


def _vote_sentence(role: str, vote: Mapping[str, Any]) -> str:
    who = f"{role} {_label(vote['officer'])}"
    needed = " or ".join(f"\"{word}\"" for word in vote["must_say"])
    if vote["sign_off"] is None:
        return f"{who}: no sign-off on this quote. Needed: {needed}."
    said = f"{who}: \"{vote['decision']}\" (sign-off {vote['sign_off']}, {_text(vote['signed'])})."
    return f"{said} Counts." if vote["counts"] else f"{said} Does not count; needed: {needed}."


def _contact_sentence(contact: Mapping[str, Any]) -> str:
    state = "PAUSED by the VP." if contact["paused"] else "not paused."
    if contact["instruction"] is None:
        return f"{state} The policy VP has written no instruction on this task."
    return (
        f"{state} Latest VP instruction (chat {contact['instruction']}, "
        f"{_text(contact['written'])}): \"{contact['text']}\""
    )


def _render_next(page: _Page, data: Mapping[str, Any]) -> None:
    step = data["next"]
    page.heading("WHO NEEDS TO DO WHAT NOW")
    page.field("Action", f"{step['action']} - {step['meaning']}")
    page.field("Why", f"{step['why']}.")
    responsible = step["responsible"]
    page.field("Who", f"{_label(responsible)}, the {responsible['role']}.")
    if step["reservation_open"] and responsible["role"] != _OWNER:
        page.field("Also", f"{_label(step['owner'])}, the owner, still owns the open reservation.")
    reminder = step["reminder"]
    page.field("Reminder", f"{reminder['decision']} - {reminder['text']}")


def _render_evidence(page: _Page, data: Mapping[str, Any]) -> None:
    page.heading("EVIDENCE - the record behind each claim")
    for claim in data["evidence"]:
        page.field(f"{claim['table']} {claim['record_id']}", claim["claim"], width=26)


def _render_set_aside(page: _Page, data: Mapping[str, Any]) -> None:
    aside = data["set_aside"]
    page.heading(f"EVIDENCE SET ASIDE - {aside['total']} record(s) that did not count")
    mistake = aside["tempting_mistake"]
    if mistake is not None:
        page.para(
            f"{mistake['why_tempting']} Why it does not count: {mistake['why_set_aside']}. "
            f"{mistake['if_counted']}",
            bullet="TEMPTING MISTAKE: ",
            code=_YELLOW,
        )
    for group in aside["groups"]:
        page.para(f"{group['title']} ({group['total']}):")
        for reason in group["reasons"]:
            page.para(_reason_sentence(group["table"], reason), indent=4, bullet="- ")
        if group["more_reasons"]:
            page.para(f"and {group['more_reasons']} more reason(s).", indent=4, bullet="- ")


def _reason_sentence(table: str, reason: Mapping[str, Any]) -> str:
    shown = ", ".join(
        f"{record['record_id']} ({record['detail']})" if record["detail"] else record["record_id"]
        for record in reason["records"]
    )
    more = reason["count"] - len(reason["records"])
    tail = f" and {more} more" if more else ""
    return f"{reason['reason']}: {table} {shown}{tail}"


def _render_prepared(page: _Page, data: Mapping[str, Any]) -> None:
    prepared = data["prepared"]
    page.heading("PREPARED FOR REVIEW - simulated, nothing has been sent")
    reminder = prepared["reminder"]
    page.para(f"Internal reminder [{reminder['status']}] - internal only")
    page.para(f"To: {reminder['to']}", indent=4)
    page.para(f"Subject: {reminder['subject']}", indent=4)
    page.block(reminder["body"])
    draft = prepared["supplier_draft"]
    if draft is None:
        reason = prepared["supplier_draft_withheld"]
        page.para(
            "Supplier draft: none. "
            + (
                f"It was withheld: {reason}."
                if reason
                else "A supplier draft is prepared only when the action is request_hold."
            )
        )
        return
    page.para(f"Supplier draft [{draft['status']}] - capacity only, for a person to review")
    page.para(f"To: {draft['to']}", indent=4)
    page.para(f"Subject: {draft['subject']}", indent=4)
    page.block(draft["body"])
    page.para(
        "It holds no price, limit, approval or internal note. To count it must go "
        "from the owner's or the procurement lead's own address.",
        indent=4,
    )


_SECTIONS: Tuple[Callable[[_Page, Mapping[str, Any]], None], ...] = (
    _render_question,
    _render_verdict,
    _render_buses,
    _render_price,
    _render_next,
    _render_evidence,
    _render_set_aside,
    _render_prepared,
)


# --- command line ----------------------------------------------------------


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or "NO_COLOR" in os.environ:
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _write(text: str) -> None:
    """Write text, replacing what the terminal's encoding cannot express."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(text.encode(encoding, errors="replace").decode(encoding))
    sys.stdout.flush()


def run(args: argparse.Namespace) -> int:
    """Explain one question of a data folder as text or JSON."""
    engine = Engine.from_folder(args.folder)
    question = find_question(engine, args.question_id)
    if question is None:
        shown = clean(args.question_id, _ID_LIMIT)
        print(f"chief: error: unknown question id: {shown}", file=sys.stderr)
        return EXIT_USAGE
    explanation = explain(engine, question)
    if args.as_json:
        _write(json.dumps(explanation, indent=2) + "\n")
    else:
        _write(render(explanation, color=_use_color(args)))
    return EXIT_OK


def add_parser(commands: Any) -> None:
    """Register the ``explain`` subcommand on a set of subparsers."""
    parser = commands.add_parser(
        "explain",
        help="explain one answer with its evidence and prepared drafts",
        description=(
            "Explain the answer to one question in plain words, with the record "
            "behind each claim. Drafts are simulated: nothing is ever sent."
        ),
    )
    parser.add_argument(
        "folder", type=Path, help=f"folder holding {QUESTIONS_FILE} and the table files"
    )
    parser.add_argument("question_id", help="id of the question to explain")
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="print the explanation as JSON"
    )
    parser.add_argument("--no-color", action="store_true", help="never colour the output")
    parser.set_defaults(handler=run)
