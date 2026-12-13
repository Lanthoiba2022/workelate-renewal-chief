"""Each important claim of an explanation, with the record it rests on."""

from __future__ import annotations

from types import MappingProxyType
from typing import Callable, List, Mapping, Tuple

from chief.evidence import ACCESS
from chief.explaining.case import (
    AGREEMENT,
    APPROVAL,
    FOLLOWUP,
    NEXT,
    PRICE,
    REASON_LIMIT,
    Case,
    Data,
    address,
    ident,
    label,
)
from chief.records import (
    ACCESS_TABLE,
    CHAT_TABLE,
    DOCUMENT_TABLE,
    HANDOFF_TABLE,
    MAIL_TABLE,
    POLICY_TABLE,
    REMINDER_TABLE,
    SIGNOFF_TABLE,
    TASK_TABLE,
)
from chief.textsafe import clean, inr, inr_signed, percent
from chief.trace import USED, Evidence

__all__ = ["evidence"]


def evidence(case: Case) -> List[Data]:
    """Each important claim with the record it rests on."""
    task = case.store.task(case.org, case.question["task"])
    claims = [] if task is None else [_claim(FOLLOWUP, TASK_TABLE, task.id, _task_claim(case))]
    for item in case.items:
        if item.verdict == USED:
            describe = _CLAIMS.get((item.group, item.table), _plain_claim)
            claims.append(_claim(item.group, item.table, item.record_id, describe(case, item)))
    return claims


def _claim(section: str, table: str, record_id: str, text: str) -> Data:
    return {"section": section, "table": table, "record_id": ident(record_id), "claim": text}


def _plain_claim(case: Case, item: Evidence) -> str:
    return clean(item.note, REASON_LIMIT)


def _task_claim(case: Case) -> str:
    due = case.when(case.fact(FOLLOWUP, "due"))
    owner = label(case.person(case.fact(FOLLOWUP, "task_owner")))
    return f"The promise: {owner} was to get a written request to the booking desk by {due}."


def _access_claim(case: Case, item: Evidence) -> str:
    return f"{label(case.person(case.question['viewer']))} holds a current grant for this room."


def _agreement_claim(case: Case, item: Evidence) -> str:
    if item.record_id == case.fact(AGREEMENT, "source"):
        return (
            f"Signed agreement: schedule {ident(case.fact(AGREEMENT, 'lot'))}, booking desk "
            f"{address(case.fact(AGREEMENT, 'desk'))}, cut-off "
            f"{case.when(case.fact(AGREEMENT, 'cutoff'))}, fleet "
            f"{inr(case.fact(AGREEMENT, 'original'))} a year."
        )
    rider = (case.fact(AGREEMENT, "riders") or {}).get(item.record_id)
    if rider is None:
        return _plain_claim(case, item)
    return (
        f"Rider series {ident(rider['series'])} is signed and in effect: "
        f"{inr_signed(rider['delta_annual'])} a year."
    )


def _quote_claim(case: Case, item: Evidence) -> str:
    return (
        f"Latest valid offer: revision {case.fact(PRICE, 'revision')}, "
        f"{inr(case.fact(PRICE, 'annual'))} a year with mandatory dispatch."
    )


def _letter_claim(case: Case, item: Evidence) -> str:
    letter = case.record(MAIL_TABLE, item.record_id)
    received = "" if letter is None else f" at {case.when(letter.at)}"
    return f"The offer was received from the supplier sender named in the agreement{received}."


def _policy_claim(case: Case, item: Evidence) -> str:
    return (
        f"Policy in force: increase up to {percent(case.fact(APPROVAL, 'max_bps'))}, "
        f"year one up to {inr(case.fact(APPROVAL, 'year_one_limit'))}."
    )


def _sign_off_claim(case: Case, item: Evidence) -> str:
    role = "VP" if item.record_id == case.answer[APPROVAL]["vp"] else "Finance"
    sign_off = case.record(SIGNOFF_TABLE, item.record_id)
    decision = "" if sign_off is None else ident(sign_off.decision)
    signed = "" if sign_off is None else f" at {case.when(sign_off.at)}"
    return f"{role} decision on this exact quote: \"{decision}\"{signed}."


def _instruction_claim(case: Case, item: Evidence) -> str:
    effect = "pauses supplier contact" if case.answer[APPROVAL]["paused"] else "does not pause"
    return f"The VP's latest instruction on this task; it {effect}."


def _handoff_claim(case: Case, item: Evidence) -> str:
    handoff = case.record(HANDOFF_TABLE, item.record_id)
    accepted = "" if handoff is None else f" at {case.when(handoff.at)}"
    owner = label(case.person(case.answer[FOLLOWUP]["owner"]))
    return f"Accepted handoff{accepted}: {owner} is now the owner."


def _receipt_claim(case: Case, item: Evidence) -> str:
    received = case.when(case.fact(FOLLOWUP, "receipt_at"))
    return f"The receipt: the first valid HOLD delivered to the booking desk, at {received}."


def _reminder_claim(case: Case, item: Evidence) -> str:
    state = "open" if case.fact(NEXT, "live") else "closed"
    owner = label(case.person(case.fact(NEXT, "reminder_owner")))
    due = case.when(case.fact(NEXT, "reminder_due"))
    return f"Latest reminder on file: {state}, for {owner}, ringing at {due}."


_CLAIMS: Mapping[Tuple[str, str], Callable[[Case, Evidence], str]] = MappingProxyType(
    {
        (ACCESS, ACCESS_TABLE): _access_claim,
        (AGREEMENT, DOCUMENT_TABLE): _agreement_claim,
        (PRICE, DOCUMENT_TABLE): _quote_claim,
        (PRICE, MAIL_TABLE): _letter_claim,
        (APPROVAL, POLICY_TABLE): _policy_claim,
        (APPROVAL, SIGNOFF_TABLE): _sign_off_claim,
        (APPROVAL, CHAT_TABLE): _instruction_claim,
        (FOLLOWUP, HANDOFF_TABLE): _handoff_claim,
        (FOLLOWUP, MAIL_TABLE): _receipt_claim,
        (NEXT, REMINDER_TABLE): _reminder_claim,
    }
)
