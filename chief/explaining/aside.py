"""The records an answer set aside, and the one most likely to mislead."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from chief import rules
from chief.explaining.case import (
    AGREEMENT,
    APPROVAL,
    EXCERPT_LIMIT,
    FOLLOWUP,
    NEXT,
    PRICE,
    REASON_LIMIT,
    Case,
    Data,
    ident,
    label,
)
from chief.records import (
    CHAT_TABLE,
    DELIVERED,
    DOCUMENT_TABLE,
    HANDOFF_TABLE,
    MAIL_TABLE,
    POLICY_TABLE,
    REMINDER_TABLE,
    SIGNOFF_TABLE,
)
from chief.textsafe import clean
from chief.timeutil import parse_instant
from chief.trace import REJECTED, Evidence

__all__ = ["set_aside"]

# How much of the set-aside evidence is spelled out. A busy room rejects
# dozens of rows for the same reason; past these counts only totals are kept.
_MAX_REASONS = 8
_MAX_RECORDS = 5

# (trace group, table) -> (stable key, heading), in the order shown.
_GROUPS: Mapping[Tuple[str, str], Tuple[str, str]] = MappingProxyType(
    {
        (FOLLOWUP, MAIL_TABLE): ("reservation_attempts", "Messages that reserved nothing"),
        (FOLLOWUP, HANDOFF_TABLE): ("handoffs", "Handoffs that did not change the owner"),
        (AGREEMENT, DOCUMENT_TABLE): ("agreement_documents", "Agreement papers not used"),
        (PRICE, DOCUMENT_TABLE): ("quotes", "Quotes that cannot be used"),
        (PRICE, MAIL_TABLE): ("quote_mails", "Mails with the quote, not the offer letter"),
        (APPROVAL, POLICY_TABLE): ("policies", "Older policies"),
        (APPROVAL, SIGNOFF_TABLE): ("sign_offs", "Sign-offs that do not count for this quote"),
        (APPROVAL, CHAT_TABLE): ("chat", "Chat that is not the VP's instruction on this task"),
        (NEXT, REMINDER_TABLE): ("reminders", "Older reminder rows"),
    }
)

# Decisions that read like approval to a hurried reader.
_APPROVING = (rules.APPROVED, rules.EXCEPTION, rules.CLEARED)


def set_aside(case: Case) -> Data:
    """The rejected records, grouped, with one tempting mistake picked out."""
    groups = []
    for (group, table), (key, title) in _GROUPS.items():
        items = case.items_of(REJECTED, group, table)
        if items:
            groups.append(_group(case, key, title, items))
    return {
        "total": sum(group["total"] for group in groups),
        "tempting_mistake": _tempting_mistake(case),
        "groups": groups,
    }


def _group(case: Case, key: str, title: str, items: List[Evidence]) -> Data:
    """Fold the items of one group by reason, keeping a capped sample of each."""
    by_reason: Dict[str, List[Evidence]] = {}
    for item in items:
        by_reason.setdefault(clean(item.note, REASON_LIMIT), []).append(item)
    reasons = [
        {
            "reason": reason,
            "count": len(held),
            "records": [_record(case, item) for item in held[:_MAX_RECORDS]],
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


def _record(case: Case, item: Evidence) -> Data:
    describe = _DETAILS.get(item.table)
    record = case.record(item.table, item.record_id)
    detail = "" if describe is None or record is None else describe(case, record)
    return {"record_id": ident(item.record_id), "detail": detail}


def _mail_detail(case: Case, mail: Any) -> str:
    return f"{case.when(mail.at)}, from {case.sender(mail.sender)}"


def _document_detail(case: Case, document: Any) -> str:
    return "" if document.revision is None else f"revision {document.revision}"


def _sign_off_detail(case: Case, sign_off: Any) -> str:
    return f"\"{ident(sign_off.decision)}\" by {label(case.person(sign_off.by))}"


def _chat_detail(case: Case, chat: Any) -> str:
    return f"from {label(case.person(chat.writer))}"


_DETAILS: Mapping[str, Callable[[Case, Any], str]] = MappingProxyType(
    {
        CHAT_TABLE: _chat_detail,
        MAIL_TABLE: _mail_detail,
        DOCUMENT_TABLE: _document_detail,
        SIGNOFF_TABLE: _sign_off_detail,
    }
)


# --- the tempting mistake --------------------------------------------------

# A rejected item, the record behind it, and the ordering key among its kind.
_Candidate = Tuple[Evidence, Any, Tuple[Any, ...]]


def _tempting_mistake(case: Case) -> Optional[Data]:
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


def _best(candidates: List[_Candidate]) -> Optional[_Candidate]:
    """The candidate with the highest ordering key; on a tie, the first listed."""
    return max(candidates, key=lambda candidate: candidate[2], default=None)


def _mistake(kind: str, item: Evidence, looks: str, effect: str) -> Data:
    return {
        "kind": kind,
        "table": item.table,
        "record_id": ident(item.record_id),
        "why_tempting": looks,
        "why_set_aside": clean(item.note, REASON_LIMIT),
        "if_counted": effect,
    }


def _hold_like(case: Case) -> Optional[Data]:
    """The failed reservation attempt that came closest to counting."""
    desk, prefix = case.fact(FOLLOWUP, "desk"), case.fact(FOLLOWUP, "hold_prefix")
    receipt_at = case.fact(FOLLOWUP, "receipt_at")
    before = None if receipt_at is None else parse_instant(receipt_at)
    candidates = []
    for item in case.items_of(REJECTED, FOLLOWUP, MAIL_TABLE):
        mail = case.record(MAIL_TABLE, item.record_id)
        if mail is None or not mail.body.startswith(rules.HOLD_WORD):
            continue
        if before is None or mail.at < before:
            signs = len(_hold_signs(mail, desk, prefix))
            candidates.append((item, mail, (signs, mail.at, mail.id)))
    best = _best(candidates)
    if best is None:
        return None
    item, mail, _ = best
    looks = (
        f"Mail {ident(mail.id)}, {_mail_detail(case, mail)}, reads like the "
        f"reservation: {_and(_hold_signs(mail, desk, prefix))}."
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


def _higher_revision(case: Case) -> Optional[Data]:
    """A rejected quote numbered above the revision actually used."""
    chosen = case.fact(PRICE, "revision")
    candidates = []
    for item in case.items_of(REJECTED, PRICE, DOCUMENT_TABLE):
        quote = case.record(DOCUMENT_TABLE, item.record_id)
        if quote is None or quote.revision is None:
            continue
        if chosen is None or quote.revision > chosen:
            candidates.append((item, quote, (quote.revision, quote.at, quote.id)))
    best = _best(candidates)
    if best is None:
        return None
    item, quote, _ = best
    used = "no revision could be used" if chosen is None else f"revision {chosen} is used"
    looks = (
        f"Quote {ident(quote.id)} is revision {quote.revision}, which looks like "
        f"the latest offer, yet {used}."
    )
    return _mistake("higher_revision", item, looks, "Counting it would misstate the price.")


def _stale_sign_off(case: Case) -> Optional[Data]:
    """A rejected sign-off whose wording would seem to approve the price."""
    officers = (case.fact(APPROVAL, "vp_officer"), case.fact(APPROVAL, "finance_officer"))
    quote = case.fact(PRICE, "quote")
    candidates = []
    for item in case.items_of(REJECTED, APPROVAL, SIGNOFF_TABLE):
        sign_off = case.record(SIGNOFF_TABLE, item.record_id)
        if sign_off is not None and sign_off.decision in _APPROVING:
            other_quote = sign_off.by in officers and sign_off.quote != quote
            candidates.append((item, sign_off, (other_quote, sign_off.at, sign_off.id)))
    best = _best(candidates)
    if best is None:
        return None
    item, sign_off, _ = best
    looks = (
        f"Sign-off {ident(sign_off.id)} says {_sign_off_detail(case, sign_off)} "
        f"on quote {ident(sign_off.quote)}, which reads like approval."
    )
    effect = (
        "A sign-off counts only for the exact quote revision, and only from an "
        "officer named in the current policy."
    )
    return _mistake("sign_off_does_not_count", item, looks, effect)


def _stray_chat(case: Case) -> Optional[Data]:
    """A rejected chat, preferring one that reads like a pause."""
    candidates = []
    for item in case.items_of(REJECTED, APPROVAL, CHAT_TABLE):
        chat = case.record(CHAT_TABLE, item.record_id)
        if chat is not None:
            pause_like = chat.text.startswith(rules.PAUSE_PREFIX)
            candidates.append((item, chat, (pause_like, chat.at, chat.id)))
    best = _best(candidates)
    if best is None:
        return None
    item, chat, _ = best
    looks = (
        f"Chat message {ident(chat.id)} from {label(case.person(chat.writer))} at "
        f"{case.when(chat.at)} says \"{clean(chat.text, EXCERPT_LIMIT)}\"."
    )
    effect = (
        "Chat pauses supplier contact only when the policy VP writes it on this "
        "task, and chat never approves a price."
    )
    return _mistake("chat_does_not_count", item, looks, effect)
