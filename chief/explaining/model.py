"""One answer, explained as plain JSON-serialisable data.

:func:`explain` gives the verdict on the buses, the reservation and the price
as two separate matters, who has to do what now, the records behind each
claim, the records that were set aside, and the wording prepared for review.
A viewer without a current grant gets one sentence and nothing about the task.

Everything shown is a proposal. Nothing is sent, booked, signed or scheduled.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Any, List, Mapping, Optional, Tuple

from chief import drafts, rules
from chief.engine import Engine
from chief.evidence import ACCESS
from chief.explaining.aside import set_aside
from chief.explaining.case import (
    AGREEMENT,
    APPROVAL,
    FOLLOWUP,
    ID_LIMIT,
    NEXT,
    PRICE,
    QUESTION_LIMIT,
    QUOTE_LIMIT,
    REASON_LIMIT,
    TITLE_LIMIT,
    Case,
    Data,
    address,
    ident,
    label,
    rate,
)
from chief.explaining.claims import evidence
from chief.records import CHAT_TABLE, HANDOFF_TABLE, MAIL_TABLE, SIGNOFF_TABLE
from chief.textsafe import clean, ist_day, ist_when, percent, span
from chief.timeutil import format_ist, parse_instant
from chief.trace import REJECTED, Trace
from chief.wording import REMINDER_LABELS, action_label

__all__ = ["NO_ACCESS", "NO_AUTHORITY", "OWNER", "explain", "find_question"]

NO_ACCESS = "The viewer has no current access to that room. Nothing can be shown."
NO_AUTHORITY = (
    "Nothing here authorises agreeing a price. A price change needs its own "
    "sign-offs and signatures."
)

# Answer strings are identifiers, codes, addresses and stamps; none is longer.
_ANSWER_TEXT_LIMIT = 120

# A percentage quoted in a letter. Bounded repeats only, so matching is linear.
_PERCENT = re.compile(r"([0-9]{1,4})(?:\.([0-9]{1,2}))?\s?%")
_LETTER_SCAN = 4000

OWNER, LEAD = "owner", "procurement lead"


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
    case = Case(engine.store, question, answer, trace)
    return {
        "access": {"granted": True},
        "simulated": True,
        "question": _question(case),
        "verdict": _verdict(case),
        "buses": _buses(case),
        "price": _price(case),
        "next": _next(case),
        "evidence": evidence(case),
        "set_aside": set_aside(case),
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
    return clean(value, _ANSWER_TEXT_LIMIT) if isinstance(value, str) else value


def _refusal(question: Mapping[str, Any]) -> Data:
    now = parse_instant(question["at"])
    return {
        "access": {"granted": False},
        "simulated": True,
        "question": {
            "id": ident(question.get("id")),
            "asked": {"at": format_ist(now), "text": ist_when(now)},
        },
        "message": NO_ACCESS,
    }


def _question(case: Case) -> Data:
    task = case.store.task(case.org, case.question["task"])
    cutoff = case.fact(AGREEMENT, "cutoff")
    return {
        "id": ident(case.question.get("id")),
        "text": clean(case.question.get("text"), QUESTION_LIMIT),
        "asked_by": case.person(case.question["viewer"]),
        "asked": dict(case.moment(case.now) or {}, day=ist_day(case.now)),
        "task": {
            "id": ident(case.question["task"]),
            "title": "" if task is None else clean(task.title, TITLE_LIMIT),
        },
        "cutoff": case.moment(cutoff),
        "minutes_to_cutoff": case.minutes_until(cutoff),
    }


# --- verdict ---------------------------------------------------------------


def _verdict(case: Case) -> Data:
    """Say in one line where the buses stand."""
    follow = case.answer[FOLLOWUP]
    if follow["receipt"] is not None:
        return _verdict_reserved(case)
    if follow["state"] == rules.EXPIRED:
        return _verdict_missed(case)
    if not case.available(AGREEMENT):
        return {
            "status": "unknown",
            "headline": "CANNOT CONFIRM A RESERVATION",
            "summary": (
                "The task's signed agreement cannot be used: "
                f"{clean(case.fact(AGREEMENT, 'reason'), REASON_LIMIT)}. Without it the "
                "booking desk, the lot and the cut-off are unknown, so no message can "
                "be counted as a reservation."
            ),
            "missing": [],
        }
    return _verdict_open(case)


def _verdict_reserved(case: Case) -> Data:
    kept = case.answer[FOLLOWUP]["state"] == rules.KEPT
    received = case.when(case.fact(FOLLOWUP, "receipt_at"))
    sender = label(case.person(case.fact(FOLLOWUP, "receipt_sender")))
    due = case.when(case.fact(FOLLOWUP, "due"))
    cutoff = case.when(case.fact(FOLLOWUP, "cutoff"))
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
            f"The receipt is mail {ident(case.answer[FOLLOWUP]['receipt'])}. {timing} "
            f"It was before the supplier cut-off of {cutoff}, so the buses are held."
        ),
        "missing": [],
    }


def _verdict_missed(case: Case) -> Data:
    cutoff = case.fact(FOLLOWUP, "cutoff")
    since = -(case.minutes_until(cutoff) or 0)
    return {
        "status": "window_missed",
        "headline": "WINDOW MISSED - NOT RESERVED",
        "summary": (
            f"The supplier cut-off passed at {case.when(cutoff)}, {span(since)} ago, "
            "and no valid request had reached the booking desk. The buses are not secured."
        ),
        "missing": _missing(case),
    }


def _verdict_open(case: Case) -> Data:
    due = case.fact(FOLLOWUP, "due")
    late = case.minutes_until(due) or 0
    promise = (
        f"The request promised for {case.when(due)} is {span(late)} overdue."
        if case.answer[FOLLOWUP]["state"] == rules.OVERDUE
        else f"The request is promised for {case.when(due)}, which has not passed yet."
    )
    left = case.minutes_until(case.fact(FOLLOWUP, "cutoff")) or 0
    return {
        "status": "not_reserved",
        "headline": "NOT RESERVED",
        "summary": f"No valid request has reached the booking desk. {promise} {_time_left(left)}",
        "missing": _missing(case),
    }


def _time_left(minutes: int) -> str:
    """How long until the cut-off, as a sentence that reads right for any count."""
    if minutes <= 0:
        return "The supplier cut-off is now."
    return f"The supplier cut-off is {span(minutes)} away."


def _missing(case: Case) -> List[str]:
    """What exactly a message needs in order to count as the reservation."""
    cutoff = case.when(case.fact(FOLLOWUP, "cutoff"))
    return [
        f"is delivered to {address(case.fact(FOLLOWUP, 'desk'))}",
        f"starts with exactly \"{_hold_words(case)}\"",
        "is sent by the owner at that moment or by the procurement lead",
        f"arrives before {cutoff}, and not before the task was created",
    ]


def _hold_words(case: Case) -> Optional[str]:
    """The exact opening of a valid request, trailing space included."""
    lot = case.fact(FOLLOWUP, "lot")
    return None if lot is None else rules.hold_prefix(clean(lot, ID_LIMIT))


# --- buses -----------------------------------------------------------------


def _buses(case: Case) -> Data:
    """Who owns the promise, where it stands and what a valid request needs."""
    follow = case.answer[FOLLOWUP]
    handoff = case.record(HANDOFF_TABLE, follow["handoff"])
    cutoff = case.fact(FOLLOWUP, "cutoff")
    return {
        "known": case.available(AGREEMENT),
        "owner": case.person(follow["owner"]),
        "task_owner": case.person(case.fact(FOLLOWUP, "task_owner")),
        "handoff": None
        if handoff is None
        else {"id": ident(handoff.id), "accepted": case.moment(handoff.at)},
        "promise": {
            "due": case.moment(follow["due"]),
            "state": follow["state"],
            "reason": clean(case.fact(FOLLOWUP, "state_basis"), REASON_LIMIT),
        },
        "desk": address(case.fact(FOLLOWUP, "desk")),
        "lot": ident(case.fact(FOLLOWUP, "lot")),
        "hold_prefix": _hold_words(case),
        "cutoff": case.moment(cutoff),
        "minutes_to_cutoff": case.minutes_until(cutoff),
        "valid_request": _missing(case) if case.available(AGREEMENT) else [],
        "receipt": _receipt(case),
        "attempts_set_aside": len(case.items_of(REJECTED, FOLLOWUP, MAIL_TABLE)),
    }


def _receipt(case: Case) -> Optional[Data]:
    receipt = case.answer[FOLLOWUP]["receipt"]
    if receipt is None:
        return None
    sender = case.fact(FOLLOWUP, "receipt_sender")
    as_owner = sender is not None and sender == case.fact(FOLLOWUP, "owner_at_receipt")
    return {
        "id": ident(receipt),
        "delivered": case.moment(case.fact(FOLLOWUP, "receipt_at")),
        "sender": case.person(sender),
        "sender_role": "owner at that moment" if as_owner else LEAD,
        "timing": case.answer[FOLLOWUP]["state"],
    }


# --- price -----------------------------------------------------------------


def _price(case: Case) -> Data:
    """What is paid, what is offered and how far the offer has been approved."""
    return {
        "charges": _charges(case),
        "offer": _offer(case),
        "policy": _policy(case),
        "sign_offs": _sign_offs(case),
        "cleared": bool(case.answer[APPROVAL]["cleared"]),
        "contact": _contact(case),
        "authorises_agreement": False,
        "caution": NO_AUTHORITY,
    }


def _unavailable(case: Case, group: str) -> Data:
    return {"available": False, "reason": clean(case.fact(group, "reason"), REASON_LIMIT)}


def _charges(case: Case) -> Data:
    if not case.available(AGREEMENT):
        return _unavailable(case, AGREEMENT)
    riders = case.fact(AGREEMENT, "riders") or {}
    return {
        "available": True,
        "source": ident(case.fact(AGREEMENT, "source")),
        "original_annual": case.fact(AGREEMENT, "original"),
        "current_annual": case.fact(AGREEMENT, "current"),
        "riders": [
            {
                "id": ident(rider_id),
                "series": ident(rider["series"]),
                "change_annual": rider["delta_annual"],
            }
            for rider_id, rider in riders.items()
        ],
    }


def _offer(case: Case) -> Data:
    if not case.available(PRICE):
        return _unavailable(case, PRICE)
    fact = case.facts[PRICE]
    letter = case.record(MAIL_TABLE, fact["letter"])
    over_original = fact["annual"] - case.fact(AGREEMENT, "original")
    return {
        "available": True,
        "quote": ident(fact["quote"]),
        "revision": fact["revision"],
        "letter": ident(fact["letter"]),
        "received": None if letter is None else case.moment(letter.at),
        "fleet_annual": fact["fleet_annual"],
        "dispatch_annual": fact["dispatch_annual"],
        "annual": fact["annual"],
        "mobilisation_once": fact["mobilisation"],
        "year_one_total": fact["year_one"],
        "increase": rate(fact["increase"], fact["bps"]),
        "increase_over_original": _over_original(case, over_original),
        "headline": _headline(fact, "" if letter is None else letter.body),
    }


def _over_original(case: Case, amount: int) -> Optional[Data]:
    original = case.fact(AGREEMENT, "original")
    if not original or original <= 0:
        return None
    return rate(amount, rules.nearest_bps(amount, original))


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
        "fleet_only": rate(fact["fleet_only_increase"], fact["fleet_only_bps"]),
        "real": rate(fact["increase"], fact["bps"]),
        "left_out_annual": fact["dispatch_annual"],
        "stated_in_letter": fact["fleet_only_bps"] in _stated_bps(letter_body),
    }


def _stated_bps(body: str) -> List[int]:
    """Percentages printed in a letter, as basis points."""
    return [
        int(whole) * 100 + int((fraction or "0").ljust(2, "0"))
        for whole, fraction in _PERCENT.findall(body[:_LETTER_SCAN])
    ]


def _policy(case: Case) -> Data:
    if not case.available(APPROVAL):
        return _unavailable(case, APPROVAL)
    fact = case.facts[APPROVAL]
    year_one = case.fact(PRICE, "year_one")
    excess = None if year_one is None else year_one - fact["year_one_limit"]
    return {
        "available": True,
        "id": ident(fact["policy"]),
        "max_bps": fact["max_bps"],
        "max_percent": percent(fact["max_bps"]),
        "year_one_limit": fact["year_one_limit"],
        "over_limit": bool(fact["over_limit"]),
        "rate_over": bool(fact.get("rate_over", False)),
        "year_one_over": bool(fact.get("year_one_over", False)),
        "year_one_excess": excess,
    }


def _sign_offs(case: Case) -> Optional[Data]:
    """Each named officer's latest decision on the exact quote on the table."""
    if not case.available(APPROVAL):
        return None
    over = bool(case.fact(APPROVAL, "over_limit"))
    vp_words = (rules.EXCEPTION,) if over else (rules.APPROVED, rules.EXCEPTION)
    return {
        "quote": ident(case.fact(PRICE, "quote")),
        "revision": case.fact(PRICE, "revision"),
        "vp": _vote(case, "vp", vp_words),
        "finance": _vote(case, "finance", (rules.CLEARED,)),
    }


def _vote(case: Case, role: str, accepted: Tuple[str, ...]) -> Data:
    sign_off = case.record(SIGNOFF_TABLE, case.answer[APPROVAL][role])
    decision = None if sign_off is None else ident(sign_off.decision)
    return {
        "officer": case.person(case.fact(APPROVAL, f"{role}_officer")),
        "sign_off": None if sign_off is None else ident(sign_off.id),
        "decision": decision,
        "signed": None if sign_off is None else case.moment(sign_off.at),
        "must_say": list(accepted),
        "counts": decision in accepted,
    }


def _contact(case: Case) -> Data:
    chat = case.record(CHAT_TABLE, case.answer[APPROVAL]["instruction"])
    return {
        "paused": bool(case.answer[APPROVAL]["paused"]),
        "instruction": None if chat is None else ident(chat.id),
        "written": None if chat is None else case.moment(chat.at),
        "writer": case.person(case.fact(APPROVAL, "vp_officer")),
        "text": None if chat is None else clean(chat.text, QUOTE_LIMIT),
    }


# --- next ------------------------------------------------------------------

# action -> (what it means in plain words, who has to act). The words follow
# the action's label from the shared wording, so they do not repeat it.
_ACTIONS: Mapping[str, Tuple[str, str]] = MappingProxyType(
    {
        rules.CLOSED: (
            "Nothing more is needed for the buses. The price stays a separate decision.",
            LEAD,
        ),
        rules.ESCALATE: (
            "Flag it internally and look for other capacity. "
            "Do not tell anyone the buses are secured.",
            LEAD,
        ),
        rules.PAUSE_CONTACT: (
            "The owner settles it internally with the VP. No message goes to the "
            "supplier while the pause stands. The reservation is still open.",
            OWNER,
        ),
        rules.REVIEW_PRICE: (
            "Both sign-offs are in; a person checks the figures before anything is "
            "agreed. The reservation is still open: no valid request has reached "
            "the booking desk.",
            LEAD,
        ),
        rules.REQUEST_HOLD: (
            "Review and send the prepared request to the booking desk. It keeps the "
            "buses while the price is decided, and commits to no price. The "
            "procurement lead may send it instead of the owner.",
            OWNER,
        ),
    }
)

_NO_AGREEMENT = (
    "Find the task's signed agreement first. Without it the booking desk and "
    "the lot are unknown, so no hold request can be prepared."
)


def _next(case: Case) -> Data:
    """The proposed action, the person responsible and the reminder decision."""
    step = case.answer[NEXT]
    meaning, role = _ACTIONS[step["action"]]
    if step["action"] == rules.REQUEST_HOLD and not case.available(AGREEMENT):
        meaning = _NO_AGREEMENT
    staff_id = case.answer[FOLLOWUP]["owner"] if role == OWNER else case.question["viewer"]
    return {
        "action": step["action"],
        "action_label": action_label(step["action"]),
        "meaning": meaning,
        "why": clean(case.fact(NEXT, "basis"), REASON_LIMIT),
        "responsible": dict(case.person(staff_id) or {}, role=role),
        "owner": case.person(case.answer[FOLLOWUP]["owner"]),
        "reservation_open": step["action"] in (rules.PAUSE_CONTACT, rules.REVIEW_PRICE),
        "reminder": _reminder(case),
    }


def _reminder(case: Case) -> Data:
    step = case.answer[NEXT]
    ring = None if step["ring"] is None else parse_instant(step["ring"])
    return {
        "decision": step["reminder"],
        "label": REMINDER_LABELS.get(step["reminder"], step["reminder"]),
        "text": drafts.reminder_sentence(
            case.answer, case.facts, now=case.now, names=case.names()
        ),
        "ring": case.moment(ring),
        "surface_now": ring is not None and ring <= case.now,
        "ledger": ident(step["ledger"]),
        "live": bool(case.fact(NEXT, "live")),
        "ledger_owner": case.person(case.fact(NEXT, "reminder_owner")),
    }


# --- prepared for review ---------------------------------------------------


def _prepared(case: Case) -> Data:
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
