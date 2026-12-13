"""Fills a :class:`~chief.trace.Trace` with the evidence behind one answer.

For each decision this records the rows that support it and every tempting
row that was set aside, with a one-line reason. Reasons come from the same
tests the rules apply, so an explanation cannot contradict the answer.

Everything is read through the question's own snapshot, which is what keeps
other organisations, other rooms and later records out of a trace. A refused
question records nothing but the refusal.

Each decision has one function that walks the rows and names their part, and
one that gathers the derived figures; neither changes what was decided.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional

from chief import rules
from chief.records import (
    ACCEPTED,
    ACCESS_TABLE,
    AGREEMENT,
    AMENDMENT,
    AMENDMENTS_OF,
    CARRIERS_OF,
    CHATS,
    CHAT_TABLE,
    DOCUMENTS,
    DOCUMENT_TABLE,
    HANDOFFS_OF,
    HANDOFF_TABLE,
    MAIL,
    MAIL_TABLE,
    POLICIES,
    POLICY_TABLE,
    QUOTATION,
    REMINDERS_OF,
    REMINDER_TABLE,
    SIGNOFFS,
    SIGNOFF_TABLE,
    Document,
    Mail,
    Policy,
    Signoff,
)
from chief.rules import Agreement, Approval, Decisions, Followup, NextStep, Offer, Snapshot
from chief.terms import first_year, recurring
from chief.timeutil import format_ist
from chief.trace import Trace

__all__ = ["ACCESS", "record_decisions", "record_refusal"]

ACCESS = "access"
_AGREEMENT, _PRICE, _APPROVAL, _FOLLOWUP, _NEXT = rules.GROUPS

_PROPOSED = "proposed"

_STATE_BASIS: Mapping[str, str] = MappingProxyType(
    {
        rules.KEPT: "a valid reservation reached the desk by the promised time",
        rules.LATE: "a valid reservation reached the desk, but after the promised time",
        rules.OPEN: "no valid reservation yet, and the promise is not yet due",
        rules.OVERDUE: "the promised time passed without a valid reservation",
        rules.EXPIRED: "the supplier cut-off passed without a valid reservation",
    }
)
_CUTOFF_FIRST = "; the cut-off came before the promised time and takes precedence"

_ACTION_BASIS: Mapping[str, str] = MappingProxyType(
    {
        rules.CLOSED: "a valid reservation receipt exists",
        rules.ESCALATE: "the cut-off passed without a receipt",
        rules.PAUSE_CONTACT: "the policy VP has paused supplier contact",
        rules.REVIEW_PRICE: "both required approvals are in place",
        rules.REQUEST_HOLD: "the reservation is open and a capacity-only request is allowed",
    }
)


def record_refusal(trace: Trace) -> None:
    """Record a refusal without saying why.

    An unknown task, a task in a room the viewer never had and a revoked
    grant all look the same, so a refusal confirms nothing about the task.
    """
    trace.fact(ACCESS, "granted", False)


def record_decisions(trace: Trace, snap: Snapshot, decisions: Decisions) -> None:
    """Record the evidence behind each of the five decisions."""
    trace.used(ACCESS, ACCESS_TABLE, snap.grant.id, "current grant for this viewer")
    trace.fact(ACCESS, "granted", True)
    _agreement(trace, snap, decisions.agreement)
    _price(trace, snap, decisions.agreement, decisions.price)
    _approval(trace, snap, decisions.price, decisions.approval)
    _followup(trace, snap, decisions.agreement, decisions.followup)
    _next(trace, snap, decisions.next)


def _note(trace: Trace, group: str, values: Mapping[str, Any]) -> None:
    for name, value in values.items():
        trace.fact(group, name, value)


def _unavailable(trace: Trace, group: str, reason: str) -> None:
    _note(trace, group, {"available": False, "reason": reason})


# --- agreement -------------------------------------------------------------


def _agreement(trace: Trace, snap: Snapshot, contract: Optional[Agreement]) -> None:
    if contract is None:
        source = snap.document(snap.task.source)
        reason = rules.source_flaw(snap.task, source)
        if reason is None and source is not None:
            reason = _unreadable_riders(trace, snap, source)
        elif source is not None:
            trace.rejected(_AGREEMENT, DOCUMENT_TABLE, source.id, reason)
        _unavailable(trace, _AGREEMENT, reason or "the source could not be used")
        return
    _agreement_rows(trace, snap, contract)
    _note(trace, _AGREEMENT, _agreement_facts(contract))


def _agreement_rows(trace: Trace, snap: Snapshot, contract: Agreement) -> None:
    source = contract.source
    trace.used(
        _AGREEMENT,
        DOCUMENT_TABLE,
        source.id,
        f"signed source of the task: schedule {contract.terms.lot}, "
        f"Fleet {contract.original} a year",
    )
    chosen = {rider.id for rider in contract.riders}
    for doc in snap.rows(DOCUMENTS):
        if doc.id == source.id:
            continue
        if doc.kind == AGREEMENT:
            reason = f"{doc.status} copy, not the task's source document"
            trace.rejected(_AGREEMENT, DOCUMENT_TABLE, doc.id, reason)
        elif doc.kind == AMENDMENT and doc.id in chosen:
            note = (
                f"latest signed copy of series {doc.series} in effect: "
                f"{rules.rider_delta(doc):+d} a year"
            )
            trace.used(_AGREEMENT, DOCUMENT_TABLE, doc.id, note)
        elif doc.kind == AMENDMENT:
            reason = _rider_reason(snap, contract, doc)
            trace.rejected(_AGREEMENT, DOCUMENT_TABLE, doc.id, reason)


def _agreement_facts(contract: Agreement) -> Dict[str, Any]:
    terms = contract.terms
    return {
        "available": True,
        "source": contract.source.id,
        "lot": terms.lot,
        "supplier": terms.supplier,
        "desk": terms.desk,
        "cutoff": format_ist(terms.cutoff),
        "original": contract.original,
        "current": contract.current,
        "riders": {rider.id: _rider_fact(rider) for rider in contract.riders},
    }


def _rider_fact(rider: Document) -> Dict[str, Any]:
    return {
        "series": rider.series,
        "standby_annual": recurring(rider.lines, rules.STANDBY),
        "service_credit_annual": recurring(rider.lines, rules.SERVICE_CREDIT),
        "delta_annual": rules.rider_delta(rider),
    }


def _unreadable_riders(trace: Trace, snap: Snapshot, source: Document) -> str:
    reason = "a rider in force has a charge that could not be read"
    for rider in snap.rows(AMENDMENTS_OF, source.id):
        if rules.rider_flaw(rider, snap.now) is None and rules.rider_unreadable(rider):
            trace.rejected(_AGREEMENT, DOCUMENT_TABLE, rider.id, reason)
    return reason


def _rider_reason(snap: Snapshot, contract: Agreement, rider: Document) -> str:
    if rider.parent != contract.source.id:
        return "amends a different document"
    flaw = rules.rider_flaw(rider, snap.now)
    if flaw is not None:
        return flaw
    return f"superseded by a later signed copy of series {rider.series}"


# --- price -----------------------------------------------------------------


def _price(
    trace: Trace, snap: Snapshot, contract: Optional[Agreement], offer: Optional[Offer]
) -> None:
    if contract is None:
        _unavailable(trace, _PRICE, "no agreement to price against")
        return
    _quote_rows(trace, snap, contract, offer)
    if offer is None:
        _unavailable(trace, _PRICE, _no_offer_reason(snap, contract))
        return
    supplier = contract.terms.supplier
    _letter_rows(trace, snap, offer, supplier)
    _note(trace, _PRICE, _price_facts(offer, supplier))


def _no_offer_reason(snap: Snapshot, contract: Agreement) -> str:
    if contract.current <= 0:
        return "the current charge is not positive"
    best = rules.best_quote(snap, contract)
    if best is None:
        return "no eligible quotation"
    return f"the highest eligible revision cannot be priced: {rules.unpriceable(best[0])}"


def _quote_rows(
    trace: Trace, snap: Snapshot, contract: Agreement, offer: Optional[Offer]
) -> None:
    for doc in snap.rows(DOCUMENTS):
        if doc.kind != QUOTATION:
            continue
        if offer is not None and doc.id == offer.quote.id:
            note = f"revision {doc.revision}, the highest eligible"
            trace.used(_PRICE, DOCUMENT_TABLE, doc.id, note)
        else:
            reason = _quote_reason(snap, contract, offer, doc)
            trace.rejected(_PRICE, DOCUMENT_TABLE, doc.id, reason)


def _letter_rows(trace: Trace, snap: Snapshot, offer: Offer, supplier: str) -> None:
    for mail in snap.rows(CARRIERS_OF, offer.quote.id):
        if mail.id == offer.letter.id:
            note = "most recent received mail from the supplier sender carrying the quote"
            trace.used(_PRICE, MAIL_TABLE, mail.id, note)
        elif rules.is_letter(mail, supplier):
            trace.rejected(_PRICE, MAIL_TABLE, mail.id, "earlier mail carrying the same quote")
        else:
            reason = "carries the quote but was not received from the supplier sender"
            trace.rejected(_PRICE, MAIL_TABLE, mail.id, reason)


def _price_facts(offer: Offer, supplier: str) -> Dict[str, Any]:
    lines = offer.quote.lines
    fleet = recurring(lines, rules.FLEET)
    return {
        "available": True,
        "quote": offer.quote.id,
        "letter": offer.letter.id,
        "revision": offer.quote.revision,
        "supplier": supplier,
        "fleet_annual": fleet,
        "dispatch_annual": recurring(lines, rules.DISPATCH),
        "mobilisation": first_year(lines, rules.MOBILISATION),
        "annual": offer.annual,
        "current": offer.current,
        "increase": offer.increase,
        "bps": offer.bps,
        "year_one": offer.year_one,
        "fleet_only_increase": fleet - offer.current,
        "fleet_only_bps": rules.nearest_bps(fleet - offer.current, offer.current),
    }


def _quote_reason(
    snap: Snapshot, contract: Agreement, offer: Optional[Offer], quote: Document
) -> str:
    lot, supplier = contract.terms.lot, contract.terms.supplier
    if quote.parent != contract.source.id:
        return "quotes a different agreement"
    flaw = rules.quote_flaw(quote, lot, snap.now)
    if flaw == rules.LOT_DIFFERS:
        return f"lot field {quote.lot} differs from agreement lot {lot}"
    if flaw is not None:
        return flaw
    if rules.letter_for(snap, quote, supplier) is None:
        return _unmailed_reason(snap, quote, supplier)
    if offer is None:
        best = rules.best_quote(snap, contract) if contract.current > 0 else None
        if best is None:
            return "eligible, but the current charge is not positive"
        if quote.id == best[0].id:
            return f"highest eligible revision, but {rules.unpriceable(quote)}"
        return f"revision {quote.revision} is below the highest eligible revision"
    if quote.revision != offer.quote.revision:
        return f"revision {quote.revision} is below eligible revision {offer.quote.revision}"
    return "another copy of the same revision was mailed more recently"


def _unmailed_reason(snap: Snapshot, quote: Document, supplier: str) -> str:
    carriers = snap.rows(CARRIERS_OF, quote.id)
    if not carriers:
        return "never attached to a mail"
    if any(mail.sender == supplier for mail in carriers):
        return "only attached to supplier mail that was not received"
    return "only attached to mail from another sender"


# --- approval --------------------------------------------------------------


def _approval(trace: Trace, snap: Snapshot, offer: Optional[Offer], approved: Approval) -> None:
    policy = approved.policy
    if policy is None:
        _unavailable(trace, _APPROVAL, "no policy recorded for this room")
        return
    for row in snap.rows(POLICIES):
        if row.id == policy.id:
            trace.used(_APPROVAL, POLICY_TABLE, row.id, "latest room policy")
        else:
            trace.rejected(_APPROVAL, POLICY_TABLE, row.id, "superseded by a later policy")
    _signoff_rows(trace, snap, offer, policy, approved)
    _chat_rows(trace, snap, policy, approved)
    _note(trace, _APPROVAL, _approval_facts(offer, policy, approved))


def _signoff_rows(
    trace: Trace, snap: Snapshot, offer: Optional[Offer], policy: Policy, approved: Approval
) -> None:
    for signoff in snap.rows(SIGNOFFS):
        if approved.vp is not None and signoff.id == approved.vp.id:
            note = f"latest VP decision on the quote: {signoff.decision}"
            trace.used(_APPROVAL, SIGNOFF_TABLE, signoff.id, note)
        elif approved.finance is not None and signoff.id == approved.finance.id:
            note = f"latest Finance decision on the quote: {signoff.decision}"
            trace.used(_APPROVAL, SIGNOFF_TABLE, signoff.id, note)
        else:
            reason = _signoff_reason(snap, offer, policy, signoff)
            trace.rejected(_APPROVAL, SIGNOFF_TABLE, signoff.id, reason)


def _signoff_reason(
    snap: Snapshot, offer: Optional[Offer], policy: Policy, signoff: Signoff
) -> str:
    if signoff.by not in (policy.vp, policy.finance):
        return "signer is not an officer named in the current policy"
    if offer is None:
        return "there is no eligible quote to sign off"
    if signoff.quote != offer.quote.id:
        other = snap.document(signoff.quote)
        older = (
            other is not None
            and other.revision is not None
            and offer.quote.revision is not None
            and other.revision < offer.quote.revision
        )
        return "for an older quote" if older else "for a different quote"
    return "superseded by a later sign-off from the same officer"


def _chat_rows(trace: Trace, snap: Snapshot, policy: Policy, approved: Approval) -> None:
    instruction = approved.instruction
    for chat in snap.rows(CHATS):
        if instruction is not None and chat.id == instruction.id:
            effect = "pauses supplier contact" if approved.paused else "does not pause contact"
            note = f"latest instruction from the policy VP on this task; {effect}"
            trace.used(_APPROVAL, CHAT_TABLE, chat.id, note)
        elif chat.writer != policy.vp:
            reason = "written by someone other than the policy VP"
            trace.rejected(_APPROVAL, CHAT_TABLE, chat.id, reason)
        elif chat.link != snap.task.id:
            trace.rejected(_APPROVAL, CHAT_TABLE, chat.id, "linked to another task")
        else:
            reason = "replaced by a later instruction from the same VP"
            trace.rejected(_APPROVAL, CHAT_TABLE, chat.id, reason)


def _approval_facts(offer: Optional[Offer], policy: Policy, approved: Approval) -> Dict[str, Any]:
    instruction = approved.instruction
    facts: Dict[str, Any] = {
        "available": True,
        "policy": policy.id,
        "vp_officer": policy.vp,
        "finance_officer": policy.finance,
        "max_bps": policy.max_bps,
        "year_one_limit": policy.year_one_limit,
        "vp_decision": None if approved.vp is None else approved.vp.decision,
        "finance_decision": None if approved.finance is None else approved.finance.decision,
        "over_limit": approved.over_limit,
        "vp_must_say": rules.EXCEPTION
        if approved.over_limit
        else f"{rules.APPROVED} or {rules.EXCEPTION}",
        "cleared": approved.cleared,
        "paused": approved.paused,
        "instruction_text": None if instruction is None else instruction.text,
    }
    if offer is not None:
        facts["rate_over"] = rules.rate_over(offer, policy)
        facts["year_one_over"] = rules.year_one_over(offer, policy)
    return facts


# --- followup --------------------------------------------------------------


def _followup(
    trace: Trace, snap: Snapshot, contract: Optional[Agreement], follow: Followup
) -> None:
    _handoff_rows(trace, snap, follow)
    facts = _followup_facts(snap, follow)
    if contract is not None:
        _hold_rows(trace, snap, contract, follow.receipt)
        facts.update(_desk_facts(snap, contract, follow.receipt))
    _note(trace, _FOLLOWUP, facts)


def _handoff_rows(trace: Trace, snap: Snapshot, follow: Followup) -> None:
    for handoff in snap.rows(HANDOFFS_OF, snap.task.id):
        if follow.handoff is not None and handoff.id == follow.handoff.id:
            note = f"latest accepted handoff, to {handoff.to}"
            trace.used(_FOLLOWUP, HANDOFF_TABLE, handoff.id, note)
        elif handoff.status == ACCEPTED:
            reason = "superseded by a later accepted handoff"
            trace.rejected(_FOLLOWUP, HANDOFF_TABLE, handoff.id, reason)
        elif handoff.status == _PROPOSED:
            trace.rejected(_FOLLOWUP, HANDOFF_TABLE, handoff.id, "proposal only")
        else:
            reason = f"{handoff.status}, not accepted"
            trace.rejected(_FOLLOWUP, HANDOFF_TABLE, handoff.id, reason)


def _hold_rows(
    trace: Trace, snap: Snapshot, contract: Agreement, receipt: Optional[Mail]
) -> None:
    desk = contract.terms.desk
    for mail in snap.rows(MAIL):
        if receipt is not None and mail.id == receipt.id:
            note = "first valid HOLD delivered to the agreement's desk"
            trace.used(_FOLLOWUP, MAIL_TABLE, mail.id, note)
        elif mail.to == desk or mail.body.startswith(rules.HOLD_WORD):
            reason = (
                rules.hold_flaw(snap, contract, mail)
                or "valid, but a reservation had already been delivered"
            )
            trace.rejected(_FOLLOWUP, MAIL_TABLE, mail.id, reason)


def _followup_facts(snap: Snapshot, follow: Followup) -> Dict[str, Any]:
    basis = _STATE_BASIS[follow.state]
    if follow.state == rules.EXPIRED and snap.now <= follow.due:
        basis += _CUTOFF_FIRST
    return {
        "owner": follow.owner,
        "task_owner": snap.task.owner,
        "handoff": None if follow.handoff is None else follow.handoff.id,
        "created": format_ist(snap.task.at),
        "due": format_ist(follow.due),
        "state": follow.state,
        "state_basis": basis,
        "cutoff": None,
        "receipt": None,
    }


def _desk_facts(snap: Snapshot, contract: Agreement, receipt: Optional[Mail]) -> Dict[str, Any]:
    terms = contract.terms
    facts: Dict[str, Any] = {
        "desk": terms.desk,
        "lot": terms.lot,
        "cutoff": format_ist(terms.cutoff),
        "hold_prefix": rules.hold_prefix(terms.lot),
    }
    if receipt is not None:
        sender = snap.staff_by_email(receipt.sender)
        facts.update(
            receipt=receipt.id,
            receipt_at=format_ist(receipt.at),
            receipt_sender=None if sender is None else sender.id,
            owner_at_receipt=rules.owner_at(snap, receipt.at)[0],
        )
    return facts


# --- next ------------------------------------------------------------------


def _next(trace: Trace, snap: Snapshot, step: NextStep) -> None:
    ledger = step.ledger
    for reminder in snap.rows(REMINDERS_OF, snap.task.id):
        if ledger is not None and reminder.id == ledger.id:
            note = (
                f"latest reminder row: {reminder.status}, owner {reminder.owner}, "
                f"due {format_ist(reminder.due)}"
            )
            trace.used(_NEXT, REMINDER_TABLE, reminder.id, note)
        else:
            reason = "superseded by a later reminder row"
            trace.rejected(_NEXT, REMINDER_TABLE, reminder.id, reason)
    _note(
        trace,
        _NEXT,
        {
            "action": step.action,
            "basis": _ACTION_BASIS[step.action],
            "reminder": step.reminder,
            "ring": None if step.ring is None else format_ist(step.ring),
            "ledger": None if ledger is None else ledger.id,
            "live": ledger is not None and ledger.status == rules.LIVE,
            "reminder_owner": None if ledger is None else ledger.owner,
            "reminder_due": None if ledger is None else format_ist(ledger.due),
        },
    )
