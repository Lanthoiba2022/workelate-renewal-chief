"""Wording prepared for a person to review. Nothing here is ever sent.

Two pieces of text follow from an answer: an internal note for the person
responsible, which may cite figures, and, only when a hold request is the
proposed action, a message to the supplier's booking desk.

The supplier message is assembled from an allow-list: the lot, the booking
desk and the sender's name. Each of the three must have a plain shape (a
short code, one mailbox, a name in plain ASCII letters) and is screened like
the rest of the text. The finished message is then checked against
everything the answer and its evidence know, and is withheld if a figure, an
identifier, an officer's name or any approval or pause wording is found in
it. The check is separate from the wording on purpose, so a later change to
the wording cannot leak what the template never meant to say.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from itertools import chain
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Set, Tuple

from chief import rules
from chief.textsafe import (
    clean,
    group_indian,
    group_western,
    has_control,
    inr,
    ist_when,
    percent,
    span,
)
from chief.records import CHAT_TABLE
from chief.timeutil import parse_instant
from chief.wording import record_ref

__all__ = [
    "DRAFT_STATUS",
    "SIMULATED",
    "DraftError",
    "DraftLeak",
    "InternalReminder",
    "SupplierDraft",
    "check_supplier_draft",
    "internal_reminder",
    "reminder_sentence",
    "supplier_draft",
]

DRAFT_STATUS = "DRAFT - not sent"
SIMULATED = "Simulated: nothing has been sent, booked, signed or scheduled."
NEUTRAL_SIGNATURE = "Procurement team"

_AGREEMENT, _PRICE, _APPROVAL, _FOLLOWUP, _NEXT = rules.GROUPS

_NAME_LIMIT = 80
_ID_LIMIT = 64
_TITLE_LIMIT = 120
_LINE_LIMIT = 600
# Instruction text is compared whole, so it is read far past any display limit.
_INSTRUCTION_SCAN = 10_000

# The three allow-listed values, each as a full match with bounded quantifiers
# only (linear time). A lot is a short code of ASCII letters and digits joined
# by hyphens, dots or slashes: a comma, a space or anything longer could carry
# a figure or a note. A desk is one plain mailbox, with no display name, no
# comment and no second address. A signer is plain ASCII words, so look-alike
# letters, numerals of other scripts and digits are all refused at once.
_LOT_SHAPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9./-]{0,31}")
_DESK_SHAPE = re.compile(r"[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}")
_SIGNER_SHAPE = re.compile(r"[A-Za-z][A-Za-z .'-]{0,59}")
_MAX_ADDRESS = 254

# Short fragments match by accident; a name part or an identifier has to be
# at least this long before its presence in a draft means anything.
_MIN_WORD = 3
_MIN_IDENTIFIER = 4
_MIN_QUOTE = 12
# Single digits are everywhere (revision 2, lot N1); from two digits on, a
# number the answer holds is treated as an internal figure.
_MIN_FIGURE = 10

# Wording that could only be describing money, limits, approvals or a pause.
_FORBIDDEN_WORDS = frozenset(
    "inr rs rupee rupees lakh lakhs crore crores percent percentage bps "
    "limit limits ceiling budget max maximum policy approve approved approval "
    "approvals cleared clearance exception signoff signoffs finance vp officer "
    "officers audit pause paused pausing internal".split()
)
_FORBIDDEN_MARKS = ("%", "\u20b9", "sign-off", "sign off", "basis point", "per cent")
# Numbers spelled out. The long words are found even inside other words
# ("Fiftyfivelakh"); the short ones only standing alone, because they hide in
# ordinary names ("Leighton" holds "eight", "Tenzin" holds "ten").
_NUMBER_STEMS = (
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty",
    "seventy", "eighty", "ninety", "hundred", "thousand", "lakh", "crore",
    "million", "billion",
)
_NUMBER_WORDS = frozenset("zero one two three four five six seven eight nine ten".split())
# In a signer's name even a run-together word is searched, since an invisible
# mark between two words is dropped when the name is cleaned. Only the longer
# forbidden words are searched this way; short ones hide in ordinary names.
_NAME_SEARCH_FROM = 5
_NAME_STEMS = tuple(sorted(word for word in _FORBIDDEN_WORDS if len(word) >= _NAME_SEARCH_FROM))

# Where the answer and its evidence hold identifiers. Listed by field, not
# swept up by type, because plain vocabulary such as "keep" or "open" sits in
# the same groups and is ordinary English that a draft may well use.
_ANSWER_IDS: Tuple[Tuple[str, str], ...] = (
    (_AGREEMENT, "source"),
    (_AGREEMENT, "riders"),
    (_PRICE, "quote"),
    (_PRICE, "letter"),
    (_APPROVAL, "instruction"),
    (_APPROVAL, "policy"),
    (_APPROVAL, "vp"),
    (_APPROVAL, "finance"),
    (_FOLLOWUP, "owner"),
    (_FOLLOWUP, "handoff"),
    (_FOLLOWUP, "receipt"),
    (_NEXT, "ledger"),
)
_FACT_IDS: Tuple[Tuple[str, str], ...] = (
    (_PRICE, "supplier"),
    (_APPROVAL, "vp_officer"),
    (_APPROVAL, "finance_officer"),
    (_FOLLOWUP, "task_owner"),
    (_FOLLOWUP, "receipt_sender"),
    (_NEXT, "reminder_owner"),
)

# Single quantifiers over one character class each: linear time.
_WORDS = re.compile(r"[a-z]+")
_DIGIT = re.compile(r"[0-9]")
_DIGIT_RUN = re.compile(r"[0-9]+")

_SUBJECTS: Mapping[str, str] = MappingProxyType(
    {
        rules.CLOSED: "Reservation complete",
        rules.ESCALATE: "Reservation window missed - escalate internally",
        rules.PAUSE_CONTACT: "Supplier contact is paused - resolve internally",
        rules.REVIEW_PRICE: "Price ready for review - reservation still open",
        rules.REQUEST_HOLD: "Reservation not yet made - hold request ready for review",
    }
)


class DraftError(ValueError):
    """A supplier draft cannot be prepared from what the agreement gives."""


class DraftLeak(DraftError):
    """A finished supplier draft contains something that must stay internal."""


@dataclass(frozen=True)
class SupplierDraft:
    """A capacity-only message to the booking desk, awaiting human review."""

    to: str
    subject: str
    body: str
    status: str
    sender_name: str

    def to_dict(self) -> Dict[str, Any]:
        """Return the draft as plain JSON-serialisable data."""
        return asdict(self)


@dataclass(frozen=True)
class InternalReminder:
    """An internal note for the responsible person, with the reminder decision.

    ``action`` is what to do with the task's single reminder (create, keep,
    replace, cancel or none) and ``next_action`` is the step it supports.
    ``ring`` keeps the reminder's own time even when that time has passed;
    ``surface_now`` then says it should be shown immediately.
    """

    to: str
    subject: str
    body: str
    status: str
    owner: str
    ring: Optional[str]
    action: str
    next_action: str
    surface_now: bool

    def to_dict(self) -> Dict[str, Any]:
        """Return the note as plain JSON-serialisable data."""
        return asdict(self)


Answer = Mapping[str, Optional[Mapping[str, Any]]]
Facts = Mapping[str, Mapping[str, Any]]


def _group(source: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    return source.get(name) or {}


def _epoch(stamp: Optional[str]) -> Optional[int]:
    return None if stamp is None else parse_instant(stamp)


def _who(names: Mapping[str, str], staff_id: Optional[str]) -> str:
    """A person as ``Name (id)``, or the bare id when the name is unknown."""
    if staff_id is None:
        return "nobody"
    ident = clean(staff_id, _ID_LIMIT)
    name = clean(names.get(staff_id), _NAME_LIMIT)
    return f"{name} ({ident})" if name else ident


# --- supplier draft --------------------------------------------------------


def supplier_draft(
    answer: Answer, facts: Facts, *, names: Mapping[str, str]
) -> Optional[SupplierDraft]:
    """Prepare the capacity-only hold request, or ``None`` when none is due.

    A draft exists only when the proposed action is a hold request. It uses
    the agreement's lot and booking desk and the current owner's name from
    ``names`` (staff id to name), and nothing else from any record. Its body
    opens with the exact words a valid reservation must open with. Raises
    :class:`DraftError` when the lot or desk is not of a plain shape, and
    :class:`DraftLeak` when the finished text fails :func:`check_supplier_draft`,
    which includes a lot or desk carrying internal detail. Either way the
    message is fixed wording that never repeats the value.
    """
    if _group(answer, _NEXT).get("action") != rules.REQUEST_HOLD:
        return None
    contract = answer.get(_AGREEMENT)
    if contract is None:
        raise DraftError("the booking desk and lot are unknown without a readable agreement")
    lot, desk = _lot(contract.get("lot")), _desk(contract.get("desk"))
    signature = _signature(names.get(_group(answer, _FOLLOWUP).get("owner", "")))
    opening = rules.hold_prefix(lot)
    body = "\n".join(
        (
            f"{opening}capacity request",
            "",
            f"Please keep the capacity under schedule {lot} available, as provided "
            "in the booking clause of our signed agreement.",
            "This message reserves capacity only. It does not accept, reject or "
            "change any commercial terms.",
            "",
            signature,
        )
    )
    subject = f"{rules.HOLD_WORD}{lot} - capacity request"
    draft = SupplierDraft(desk, subject, body, DRAFT_STATUS, signature)
    check_supplier_draft(draft, answer, facts, names)
    return draft


def _lot(value: Any) -> str:
    """The lot exactly as the agreement gives it, or refuse.

    The code cannot be tidied: a reservation counts only with the exact lot,
    so a code that is not a plain short code means no draft at all.
    """
    if not isinstance(value, str) or _LOT_SHAPE.fullmatch(value) is None:
        raise DraftError("the lot code cannot be written safely")
    return value


def _desk(value: Any) -> str:
    """The booking desk as one plain mailbox, or refuse."""
    if (
        not isinstance(value, str)
        or len(value) > _MAX_ADDRESS
        or _DESK_SHAPE.fullmatch(value) is None
    ):
        raise DraftError("the booking desk is not one plain address")
    return value


def _fold(text: Any) -> str:
    """Record text cleaned and folded to its compatibility form (NFKC).

    Folding turns full-width and other styled letters and digits into their
    plain forms, so ``Ｌｉｍｉｔ`` is read as ``Limit`` by every check below.
    """
    return " ".join(unicodedata.normalize("NFKC", clean(text, _NAME_LIMIT)).split())


def _signature(name: Optional[str]) -> str:
    """The sender's name if it reads as a plain name, else a neutral signature."""
    return _plain_name(name) or NEUTRAL_SIGNATURE


def _plain_name(name: Any) -> str:
    """``name`` as plain ASCII words, or ``""`` when it cannot be trusted."""
    folded = _fold(name)
    if _SIGNER_SHAPE.fullmatch(folded) is None or _forbidden_wording(folded) is not None:
        return ""
    lowered = folded.lower()
    return "" if any(stem in lowered for stem in _NAME_STEMS) else folded


def _forbidden_wording(text: str, small_numbers: bool = True) -> Optional[str]:
    """Name the first money, limit, approval or number wording in ``text``.

    ``small_numbers`` also refuses "one" to "ten" standing alone. Prose and
    names may not hold them; a lot or a mail domain may ("fleet-one").
    """
    lowered = unicodedata.normalize("NFKC", text).lower()
    for mark in _FORBIDDEN_MARKS + _NUMBER_STEMS:
        if mark in lowered:
            return mark
    for word in _WORDS.findall(lowered):
        if word in _FORBIDDEN_WORDS or (small_numbers and word in _NUMBER_WORDS):
            return word
    return None


def check_supplier_draft(
    draft: SupplierDraft, answer: Answer, facts: Facts, names: Mapping[str, str]
) -> None:
    """Raise :class:`DraftLeak` unless ``draft`` is safe to show a supplier.

    The draft must go to the agreement's desk and open with the exact hold
    words, in plain ASCII text. The lot and the desk must have a plain shape
    and carry no internal figure, identifier, name or approval wording. Beyond
    the lot code the text may hold no digit at all, which rules out every
    amount, rate, limit, time and identifier at once; it may not name anyone
    in ``names`` other than its own signer; and it may not use money, limit,
    approval or pause wording or repeat the VP's instruction. The error says
    what kind of thing was found, never the thing itself.
    """
    contract = _group(answer, _AGREEMENT)
    lot, desk = contract.get("lot"), contract.get("desk")
    if not isinstance(lot, str) or not lot or not isinstance(desk, str):
        raise DraftLeak("there is no agreement to check the draft against")
    _check_envelope(draft, lot, desk)
    _check_allow_list(lot, desk, answer, facts, names, draft.sender_name)
    residue = _residue(draft, lot)
    if _forbidden_wording(residue) or _forbidden_wording(draft.sender_name):
        raise DraftLeak("the draft uses money, limit or approval wording")
    _check_figures(residue, answer, facts)
    _check_private_text(residue, draft, answer, facts, names)


def _residue(draft: SupplierDraft, lot: str) -> str:
    """The draft's words without its signature and without the lot code.

    Those are the two allow-listed values a draft may repeat, and both are
    screened on their own, so what is left is checked in full. The lot is
    dropped only where it stands as a word of its own: removing it from
    inside other words could split a forbidden word in two and hide it.
    """
    text = _without_signature(f"{draft.subject}\n{draft.body}", draft.sender_name)
    return " ".join(word for word in text.split() if word != lot)


def _check_envelope(draft: SupplierDraft, lot: str, desk: str) -> None:
    if draft.status != DRAFT_STATUS:
        raise DraftLeak("the draft is not marked as unsent")
    if draft.to != desk:
        raise DraftLeak("the draft is not addressed to the agreement's booking desk")
    if not draft.body.startswith(rules.hold_prefix(lot)):
        raise DraftLeak("the draft does not open with the exact hold words")
    one_line = (draft.to, draft.subject, draft.sender_name, draft.status)
    if any(has_control(field) for field in one_line) or has_control(
        draft.body.replace("\n", " ")
    ):
        raise DraftLeak("the draft contains control characters")
    if not all(field.isascii() for field in one_line + (draft.body,)):
        raise DraftLeak("the draft contains characters outside plain text")
    if _plain_name(draft.sender_name) != draft.sender_name:
        raise DraftLeak("the signature is not a plain name")


def _check_allow_list(
    lot: str,
    desk: str,
    answer: Answer,
    facts: Facts,
    names: Mapping[str, str],
    signer: str,
) -> None:
    """Screen the lot and the desk, which the residue check never sees."""
    if _LOT_SHAPE.fullmatch(lot) is None:
        raise DraftLeak("the lot code is not a plain code")
    if len(desk) > _MAX_ADDRESS or _DESK_SHAPE.fullmatch(desk) is None:
        raise DraftLeak("the booking desk is not one plain address")
    if _internal_detail(lot, answer, facts, names, signer):
        raise DraftLeak("the lot code carries internal detail")
    if _internal_detail(desk, answer, facts, names, signer):
        raise DraftLeak("the booking desk carries internal detail")


def _internal_detail(
    value: str, answer: Answer, facts: Facts, names: Mapping[str, str], signer: str
) -> bool:
    """Whether a short allow-listed value holds anything that must stay internal.

    The supplier's own address is not internal: the desk may well share it.
    """
    lowered = value.lower()
    if _forbidden_wording(value, small_numbers=False) is not None:
        return True
    figures = _figures(answer, facts)
    if any(int(run) in figures for run in _DIGIT_RUN.findall(value)):
        return True
    supplier = _group(facts, _PRICE).get("supplier")
    for identifier in _private_identifiers(answer, facts):
        if identifier != supplier and len(identifier) >= _MIN_IDENTIFIER:
            if identifier.lower() in lowered:
                return True
    return _names_someone(set(_WORDS.findall(lowered)), lowered, names, signer)


def _names_someone(words: Set[str], lowered: str, names: Mapping[str, str], signer: str) -> bool:
    """Whether ``words`` name anyone in ``names`` other than ``signer``."""
    for name in names.values():
        person = _fold(name).lower()
        if not person or person == signer.lower():
            continue
        parts = [part for part in _WORDS.findall(person) if len(part) >= _MIN_WORD]
        if parts and (person in lowered or any(part in words for part in parts)):
            return True
    return False


def _without_signature(text: str, signature: str) -> str:
    """Drop the closing signature so a signer is never reported for their own name."""
    ending = f"\n{signature}"
    return text[: -len(ending)] if signature and text.endswith(ending) else text


def _numbers(value: Any) -> Iterator[int]:
    """Yield every whole number held anywhere inside ``value``."""
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _numbers(item)
    elif isinstance(value, int) and not isinstance(value, bool):
        yield value


def _figures(answer: Answer, facts: Facts) -> Set[int]:
    """Every number of the answer and its evidence big enough to mean something."""
    every = (abs(figure) for figure in chain(_numbers(answer), _numbers(facts)))
    return {figure for figure in every if figure >= _MIN_FIGURE}


def _check_figures(residue: str, answer: Answer, facts: Facts) -> None:
    for size in sorted(_figures(answer, facts)):
        spellings = (str(size), group_indian(size), group_western(size), percent(size))
        if any(spelling in residue for spelling in spellings):
            raise DraftLeak("the draft contains an internal figure")
    if _DIGIT.search(residue) is not None:
        raise DraftLeak("the draft contains digits outside the lot code")


def _private_identifiers(answer: Answer, facts: Facts) -> List[str]:
    """Every record and staff identifier the answer and its evidence name."""
    found: List[str] = []
    for source, fields in ((answer, _ANSWER_IDS), (facts, _FACT_IDS)):
        for group, name in fields:
            found.extend(_strings(_group(source, group).get(name)))
    return found


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _check_private_text(
    residue: str,
    draft: SupplierDraft,
    answer: Answer,
    facts: Facts,
    names: Mapping[str, str],
) -> None:
    lowered = " ".join(residue.lower().split())
    for identifier in _private_identifiers(answer, facts):
        if len(identifier) >= _MIN_IDENTIFIER and identifier.lower() in lowered:
            raise DraftLeak("the draft contains an internal identifier")
    if _names_someone(set(_WORDS.findall(lowered)), lowered, names, draft.sender_name):
        raise DraftLeak("the draft names someone other than its sender")
    instruction = _group(facts, _APPROVAL).get("instruction_text")
    quote = clean(instruction, _INSTRUCTION_SCAN).lower()
    if len(quote) >= _MIN_QUOTE and quote in lowered:
        raise DraftLeak("the draft repeats an internal instruction")


# --- internal note ---------------------------------------------------------


class _Case:
    """One answer with its evidence, read for the wording of an internal note."""

    __slots__ = ("answer", "facts", "now", "names")

    def __init__(
        self, answer: Answer, facts: Facts, now: int, names: Mapping[str, str]
    ) -> None:
        self.answer = answer
        self.facts = facts
        self.now = now
        self.names = names

    def get(self, group: str, name: str) -> Any:
        """A value of the answer, or of the evidence when the answer lacks it."""
        held = _group(self.answer, group)
        return held[name] if name in held else _group(self.facts, group).get(name)

    def who(self, staff_id: Optional[str]) -> str:
        return _who(self.names, staff_id)

    def when(self, stamp: Optional[str]) -> str:
        epoch = _epoch(stamp)
        return "an unknown time" if epoch is None else ist_when(epoch, self.now)

    def ident(self, group: str, name: str) -> str:
        return clean(self.get(group, name), _ID_LIMIT)

    def minutes_until(self, stamp: Optional[str]) -> Optional[int]:
        epoch = _epoch(stamp)
        return None if epoch is None else (epoch - self.now) // 60


def reminder_sentence(
    answer: Answer, facts: Facts, *, now: int, names: Mapping[str, str]
) -> str:
    """Say in one or two sentences what happens to the task's single reminder."""
    case = _Case(answer, facts, now, names)
    decision = case.get(_NEXT, "reminder")
    owner = case.who(case.get(_FOLLOWUP, "owner"))
    ledger = case.ident(_NEXT, "ledger")
    ring = case.when(case.get(_NEXT, "ring"))
    if decision == rules.CREATE:
        text = f"Create one reminder for {owner}, to ring at {ring}."
    elif decision == rules.KEEP:
        text = f"Keep reminder {ledger} for {owner} as it is; it rings at {ring}."
    elif decision == rules.REPLACE:
        old = case.who(case.get(_NEXT, "reminder_owner"))
        text = (
            f"Update reminder {ledger}, which is set for {old}, so that it is for "
            f"{owner} and rings at {ring}. There is still only one reminder."
        )
    elif decision == rules.CANCEL:
        return f"Cancel the open reminder {ledger}: it is no longer needed."
    else:
        closed = f" Reminder {ledger} is already closed." if ledger else ""
        return f"No reminder is needed.{closed}"
    if _surface_now(case):
        text += " That time has passed, so it is shown now and keeps its original time."
    return text


def _surface_now(case: _Case) -> bool:
    ring = _epoch(case.get(_NEXT, "ring"))
    return ring is not None and ring <= case.now


def internal_reminder(
    answer: Answer,
    facts: Facts,
    *,
    now: int,
    names: Mapping[str, str],
    task_title: str = "",
) -> InternalReminder:
    """Write the internal note for the person responsible now.

    ``answer`` must be an authorised answer (its groups are not ``None``),
    ``facts`` the evidence facts gathered with it, ``now`` the question
    instant and ``names`` a map of staff id to name. The note is internal and
    may cite figures; it is a draft and is never sent.
    """
    case = _Case(answer, facts, now, names)
    action = case.get(_NEXT, "action")
    owner = case.get(_FOLLOWUP, "owner")
    title = clean(task_title, _TITLE_LIMIT)
    subject = _SUBJECTS[action] + (f": {title}" if title else "")
    lines = _NOTES[action](case)
    lines.append("Reminder: " + reminder_sentence(answer, facts, now=now, names=names))
    lines.append(SIMULATED)
    return InternalReminder(
        to=case.who(owner),
        subject=subject,
        # Each part was cleaned where it was read; cleaning the finished lines
        # as well means no later wording can let a control character through.
        body="\n".join(clean(line, _LINE_LIMIT) for line in lines),
        status=DRAFT_STATUS,
        owner=clean(owner, _ID_LIMIT),
        ring=case.get(_NEXT, "ring"),
        action=case.get(_NEXT, "reminder"),
        next_action=action,
        surface_now=_surface_now(case),
    )


def _desk_line(case: _Case) -> str:
    """How much time is left, and what a request must look like to count."""
    if case.answer.get(_AGREEMENT) is None:
        return (
            "The task's signed agreement cannot be read, so the booking desk, "
            "the lot and the cut-off are unknown. Find the signed agreement first."
        )
    cutoff = case.get(_AGREEMENT, "cutoff")
    left = case.minutes_until(cutoff)
    remaining = "" if left is None or left < 0 else f" ({span(left)} left)"
    prefix = rules.hold_prefix(clean(case.get(_AGREEMENT, "lot"), _ID_LIMIT))
    return (
        f"To count, a request must be delivered to {clean(case.get(_AGREEMENT, 'desk'))} "
        f"before {case.when(cutoff)}{remaining}, start with \"{prefix}\", and come "
        "from the owner or the procurement lead."
    )


def _promise_line(case: _Case) -> str:
    due = case.get(_FOLLOWUP, "due")
    late = case.minutes_until(due)
    if late is not None and late < 0:
        return (
            f"The written request promised for {case.when(due)} has not reached "
            f"the booking desk. It is {span(late)} overdue."
        )
    return (
        f"The written request is promised for {case.when(due)} and has not "
        "reached the booking desk yet."
    )


def _price_line(case: _Case) -> str:
    """The offer in one sentence, with where it stands against policy."""
    if case.answer.get(_PRICE) is None:
        return "No valid offer is on file, so there is no price to agree."
    increase, bps = case.get(_PRICE, "increase"), case.get(_PRICE, "bps")
    change = (
        f"{inr(abs(increase))} ({percent(abs(bps))}) "
        f"{'less' if increase < 0 else 'more'} than is paid today"
    )
    text = (
        f"Offer revision {case.get(_PRICE, 'revision')} (quote {case.ident(_PRICE, 'quote')}) "
        f"is {inr(case.get(_PRICE, 'annual'))} a year, {change}; "
        f"year one is {inr(case.get(_PRICE, 'year_one'))}."
    )
    if case.get(_APPROVAL, "policy") is None:
        return text + " No policy is on file, so it cannot be cleared."
    limit = "over a policy limit" if case.get(_APPROVAL, "over_limit") else "within policy limits"
    state = "cleared" if case.get(_APPROVAL, "cleared") else "not cleared"
    return text + f" It is {limit} and {state}."


def _note_request_hold(case: _Case) -> List[str]:
    lines = [_promise_line(case), _desk_line(case)]
    if case.answer.get(_AGREEMENT) is not None:
        lines.append("A capacity-only draft is ready for your review. Nothing has been sent.")
    lines.append("Do not discuss price with the supplier. " + _price_line(case))
    return lines


def _note_review_price(case: _Case) -> List[str]:
    return [
        "Both required sign-offs are in place for the current offer: VP "
        f"{case.ident(_APPROVAL, 'vp_decision')} ({case.ident(_APPROVAL, 'vp')}), Finance "
        f"{case.ident(_APPROVAL, 'finance_decision')} ({case.ident(_APPROVAL, 'finance')}).",
        _price_line(case),
        "These figures are for human review. Nothing here authorises agreeing a price.",
        "The reservation is still open. " + _desk_line(case),
    ]


def _note_pause_contact(case: _Case) -> List[str]:
    return [
        f"The VP has paused supplier contact "
        f"({record_ref(CHAT_TABLE, case.ident(_APPROVAL, 'instruction'))}). "
        "No message goes to the supplier while the pause stands.",
        "Resolve the pause internally with the VP.",
        "The reservation is still open. " + _desk_line(case),
    ]


def _note_escalate(case: _Case) -> List[str]:
    return [
        f"The supplier cut-off passed at {case.when(case.get(_AGREEMENT, 'cutoff'))} "
        "without a valid reservation. The buses are not secured.",
        "Flag the missed window internally. Do not tell anyone the buses are held.",
        "Price stays a separate decision. " + _price_line(case),
    ]


def _note_closed(case: _Case) -> List[str]:
    state = case.get(_FOLLOWUP, "state")
    timing = (
        "by the promised time"
        if state == rules.KEPT
        else f"after the promised time of {case.when(case.get(_FOLLOWUP, 'due'))}"
    )
    received = _group(case.facts, _FOLLOWUP).get("receipt_at")
    return [
        f"The reservation is complete. Mail {case.ident(_FOLLOWUP, 'receipt')} reached "
        f"the booking desk at {case.when(received)}, {timing}.",
        "Price stays a separate decision. " + _price_line(case),
        "Nothing here authorises agreeing a price.",
    ]


_NOTES: Mapping[str, Callable[[_Case], List[str]]] = MappingProxyType(
    {
        rules.CLOSED: _note_closed,
        rules.ESCALATE: _note_escalate,
        rules.PAUSE_CONTACT: _note_pause_contact,
        rules.REVIEW_PRICE: _note_review_price,
        rules.REQUEST_HOLD: _note_request_hold,
    }
)
