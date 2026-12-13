"""Advance the clock through one renewal and prove that replays are safe.

Three views of the same task, each a pure function returning plain data:

* :func:`timeline` walks the requests made about a task in time order. Each
  stop carries the answer, the records that became visible since the previous
  stop and, in plain words, what changed in responsibility, price, approval,
  delivery, next step and reminder.
* :func:`replay_twice` answers every request twice and shows that the second
  answer is byte-for-byte the first and that no second reminder appears.
* :func:`live` starts from what existed at the first request, delivers every
  later record twice and shows that the answers reached that way, in order or
  out of order, equal the answers from loading everything at once.

Every stop is built through the request's own answer and evidence, so a label
can only draw on the organisation, room and instant the answer was allowed to
see. A refused request is reported as refused and nothing else. Nothing here
writes to the input, and nothing is sent, booked, signed or scheduled.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from chief import rules
from chief.engine import GROUPS, Engine
from chief.records import (
    ACCESS_OF,
    ACCESS_TABLE,
    AMENDMENT,
    CHAT_TABLE,
    CHATS,
    DOCUMENT_TABLE,
    DOCUMENTS,
    HANDOFF_TABLE,
    HANDOFFS_OF,
    MAIL,
    MAIL_TABLE,
    POLICIES,
    POLICY_TABLE,
    QUOTATION,
    REMINDER_TABLE,
    REMINDERS_OF,
    SIGNOFF_TABLE,
    SIGNOFFS,
    TABLES,
    TASK_TABLE,
    TASKS,
)
from chief.simulator import (
    LABEL_LIMIT,
    Draft,
    Outbox,
    ReminderBook,
    VisibleReminder,
    clean,
)
from chief.store import DUPLICATE, DataError, Room, Store, read_jsonl
from chief.timeutil import IST_OFFSET_SECONDS, format_ist, parse_instant
from chief.trace import USED, Trace

__all__ = [
    "AREAS",
    "SIMULATED_NOTICE",
    "Selection",
    "add_parser",
    "answer_line",
    "build_report",
    "clock",
    "fingerprint",
    "live",
    "read_records",
    "render",
    "replay_twice",
    "requests",
    "run",
    "select",
    "timeline",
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

EXIT_OK, EXIT_FAILURE = 0, 1

_AGREEMENT, _PRICE, _APPROVAL, _FOLLOWUP, _NEXT = GROUPS
_NAME_LIMIT = 60
_EXCERPT_LIMIT = 60
_DIGEST_LENGTH = 16

# The index each table files every one of its rows under exactly once, which
# is what lets a room's records be listed without visiting any row twice.
_PRIMARY: Mapping[str, str] = MappingProxyType(
    {
        ACCESS_TABLE: ACCESS_OF,
        CHAT_TABLE: CHATS,
        DOCUMENT_TABLE: DOCUMENTS,
        HANDOFF_TABLE: HANDOFFS_OF,
        MAIL_TABLE: MAIL,
        POLICY_TABLE: POLICIES,
        REMINDER_TABLE: REMINDERS_OF,
        SIGNOFF_TABLE: SIGNOFFS,
        TASK_TABLE: TASKS,
    }
)


# --- plain-word formatting -------------------------------------------------

_EPOCH = datetime(1970, 1, 1)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _india(instant: int) -> datetime:
    return _EPOCH + timedelta(seconds=instant + IST_OFFSET_SECONDS)


def clock(instant: int, reference: Optional[int] = None) -> str:
    """Render an instant as India clock time, e.g. ``4:20 pm``.

    The date is added when ``reference`` falls on another India day, so a
    time from yesterday is never mistaken for one from today.
    """
    local = _india(instant)
    text = f"{local.hour % 12 or 12}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'}"
    if reference is None or _india(reference).date() == local.date():
        return text
    day = f"{local.day} {_MONTHS[local.month - 1]}"
    if _india(reference).year != local.year:
        day = f"{day} {local.year}"
    return f"{day}, {text}"


def _money(amount: int) -> str:
    return f"INR {amount:,}"


def _percent(bps: int) -> str:
    """Basis points as a percentage, by integer arithmetic: 409 -> ``4.09%``."""
    whole, part = divmod(abs(bps), 100)
    return f"{'-' if bps < 0 else ''}{whole}.{part:02d}%"


def _rate(bps: int) -> str:
    return f"{'decrease' if bps < 0 else 'increase'} {_percent(abs(bps))}"


# --- choosing what to replay -----------------------------------------------


class Selection(NamedTuple):
    """One task of one organisation, optionally seen through one viewer."""

    org: str
    task: str
    viewer: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        """Return the selection as plain data."""
        return {"org": self.org, "task": self.task, "viewer": self.viewer}


def _positions(
    engine: Engine, task: Optional[str], org: Optional[str]
) -> Dict[Tuple[str, str], List[int]]:
    """Positions of the loaded questions, grouped by organisation and task."""
    found: Dict[Tuple[str, str], List[int]] = {}
    for position, question in enumerate(engine.questions):
        if task is not None and question["task"] != task:
            continue
        if org is not None and question["org"] != org:
            continue
        found.setdefault((question["org"], question["task"]), []).append(position)
    return found


def select(
    engine: Engine,
    question: Optional[str] = None,
    task: Optional[str] = None,
    viewer: Optional[str] = None,
    org: Optional[str] = None,
) -> Selection:
    """Choose the task to replay.

    A question id selects its task as seen by the viewer who asked. A task id
    selects every request about that task. With neither, the task asked about
    most often is chosen; ties go to the earliest first question, then to
    file order. Only the loaded questions are consulted, so an unknown id is
    reported without saying anything about the records.
    """
    if question is not None and task is not None:
        raise DataError("give a question id or a task id, not both")
    if question is not None:
        for asked in engine.questions:
            if asked["id"] == question and (org is None or asked["org"] == org):
                return Selection(asked["org"], asked["task"], viewer or asked["viewer"])
        raise DataError(f"no loaded question has the id {clean(question)!r}")
    groups = _positions(engine, task, org)
    if not groups:
        if task is None:
            raise DataError("there are no loaded questions to replay")
        raise DataError(f"no loaded question asks about the task {clean(task)!r}")

    def rank(key: Tuple[str, str]) -> Tuple[int, int, int]:
        positions = groups[key]
        first = min(parse_instant(engine.questions[spot]["at"]) for spot in positions)
        return (-len(positions), first, positions[0])

    best = min(groups, key=rank)
    return Selection(best[0], best[1], viewer)


def requests(engine: Engine, selection: Selection) -> List[Question]:
    """Return the selection's requests in time order, then file order."""
    chosen = [
        (parse_instant(question["at"]), position, question)
        for position, question in enumerate(engine.questions)
        if question["org"] == selection.org
        and question["task"] == selection.task
        and (selection.viewer is None or question["viewer"] == selection.viewer)
    ]
    chosen.sort(key=lambda item: item[:2])
    return [question for _, _, question in chosen]


def _refused(groups: Answer) -> bool:
    return all(groups.get(group) is None for group in GROUPS)


# --- one granted request ---------------------------------------------------


class _Scene:
    """One granted request: its answer, the facts behind it and safe lookups.

    Lookups stay inside the answer's organisation and room and stop at the
    request's instant, so nothing said about a stop can draw on a record the
    answer itself could not see.
    """

    __slots__ = (
        "store", "question", "instant", "room_id", "groups", "facts", "roles",
        "shown_before", "shown", "effect",
    )  # fmt: skip

    def __init__(
        self, store: Store, question: Question, room_id: str, groups: Answer, trace: Trace
    ) -> None:
        self.store = store
        self.question = question
        self.instant = parse_instant(question["at"])
        self.room_id = room_id
        self.groups = groups
        self.facts = trace.facts
        self.roles = _roles(trace)
        self.shown_before: Optional[VisibleReminder] = None
        self.shown: Optional[VisibleReminder] = None
        self.effect = ""

    @property
    def org(self) -> str:
        return self.question["org"]

    def room(self) -> Optional[Room]:
        return self.store.room(self.org, self.room_id)

    def name(self, staff_id: Optional[str]) -> str:
        """A staff member's name within this organisation, else the id itself."""
        person = None if staff_id is None else self.store.staff(self.org, staff_id)
        named = "" if person is None else clean(person.name, _NAME_LIMIT)
        return named or clean(staff_id, _NAME_LIMIT) or "nobody"

    def row(self, table: str, record_id: Optional[str]) -> Optional[Any]:
        """A record by id, only if it is in this room and already recorded."""
        found = self.store.record(table, self.org, record_id)
        if found is None or getattr(found, "room", None) != self.room_id:
            return None
        return found if found.at <= self.instant else None

    def fact(self, group: str, name: str) -> Any:
        return self.facts.get(group, {}).get(name)

    def when(self, instant: Optional[int]) -> str:
        return "an unknown time" if instant is None else clock(instant, self.instant)

    def stamp(self, text: Optional[str]) -> str:
        """Clock time of one of the answer's own India-time stamps."""
        return self.when(_instant(text))

    def passed(self, text: Optional[str]) -> bool:
        """Whether one of the answer's own stamps is already behind the request."""
        instant = _instant(text)
        return instant is not None and instant < self.instant


def _instant(text: Any) -> Optional[int]:
    """The instant a stamp names, or ``None`` when it names none."""
    try:
        return parse_instant(text)
    except ValueError:
        return None


def _roles(trace: Trace) -> Dict[Tuple[str, str], List[Tuple[str, str, str]]]:
    """Every part each examined record played: (group, verdict, note), in order."""
    roles: Dict[Tuple[str, str], List[Tuple[str, str, str]]] = {}
    for item in trace.items:
        roles.setdefault((item.table, item.record_id), []).append(
            (item.group, item.verdict, item.note)
        )
    return roles


def _observe(engine: Engine, question: Question, book: ReminderBook) -> Optional[_Scene]:
    """Answer one request with its evidence; ``None`` when it is refused."""
    trace = Trace()
    groups = engine.answer(question, trace)
    task = engine.store.task(question["org"], question["task"])
    if _refused(groups) or task is None:
        return None
    scene = _Scene(engine.store, question, task.room, groups, trace)
    scene.shown_before = book.visible(scene.org, question["task"])
    scene.effect = book.apply(
        scene.org, question["task"], groups[_NEXT], groups[_FOLLOWUP]
    ).effect
    scene.shown = book.visible(scene.org, question["task"])
    return scene


def _walk(engine: Engine, selection: Selection) -> List[Tuple[Question, Optional[_Scene]]]:
    """Answer the selection's requests in order against one fresh reminder book."""
    book = ReminderBook()
    asked = requests(engine, selection)
    return [(question, _observe(engine, question, book)) for question in asked]


def _window(room: Optional[Room], after: Optional[int], until: int) -> List[Tuple[str, Any]]:
    """A room's records recorded after ``after`` and by ``until``, oldest first."""
    if room is None:
        return []
    found: List[Tuple[str, Any]] = []
    for table, index in _PRIMARY.items():
        for line in room.timelines(index):
            found.extend((table, row) for row in line.between(after, until))
    found.sort(key=lambda item: (item[1].at, item[0], item[1].id))
    return found


# --- short labels for records ----------------------------------------------

_ACCESS_WORDS: Mapping[str, str] = MappingProxyType(
    {rules.GRANT: "granted to", "revoke": "revoked for"}
)


def _elsewhere(scene: _Scene, task_id: str) -> str:
    return "" if task_id == scene.question["task"] else " (another task)"


def _label_access(scene: _Scene, row: Any) -> str:
    words = _ACCESS_WORDS.get(row.state, f"{row.state} for")
    return f"access {words} {scene.name(row.viewer)}"


def _label_chat(scene: _Scene, row: Any) -> str:
    where = "on this task" if row.link == scene.question["task"] else "linked elsewhere"
    return f'chat from {scene.name(row.writer)} {where}: "{clean(row.text, _EXCERPT_LIMIT)}"'


def _label_document(scene: _Scene, row: Any) -> str:
    if row.kind == QUOTATION:
        return f"quotation revision {row.revision} filed ({row.status}, lot {row.lot})"
    if row.kind == AMENDMENT:
        return f"amendment series {row.series} filed ({row.status})"
    return f"{row.kind} filed ({row.status}): {clean(row.title, _EXCERPT_LIMIT)}"


def _label_handoff(scene: _Scene, row: Any) -> str:
    return f"{row.status} handoff to {scene.name(row.to)}{_elsewhere(scene, row.task)}"


def _revisions(scene: _Scene, mail: Any) -> List[str]:
    """Revision numbers of the visible quotations a mail carries."""
    found = []
    for file_id in mail.files:
        doc = scene.row(DOCUMENT_TABLE, file_id)
        if doc is not None and doc.kind == QUOTATION and doc.revision is not None:
            found.append(str(doc.revision))
    return found


def _label_mail(scene: _Scene, row: Any) -> str:
    contract = scene.groups[_AGREEMENT]
    if row.body.startswith(rules.HOLD_WORD):
        at_desk = contract is not None and row.to == contract["desk"]
        return f"HOLD {row.delivery} to {'booking desk' if at_desk else 'another address'}"
    sender = clean(row.sender, _NAME_LIMIT) or "an unknown sender"
    revisions = _revisions(scene, row)
    if revisions:
        return f"quote revision {', '.join(revisions)} {row.delivery} from {sender}"
    return f"mail {row.delivery} from {sender}: {clean(row.subject, _EXCERPT_LIMIT)}"


def _label_policy(scene: _Scene, row: Any) -> str:
    return (
        f"room policy recorded: increase limit {_percent(row.max_bps)}, "
        f"year-one limit {_money(row.year_one_limit)}"
    )


def _label_reminder(scene: _Scene, row: Any) -> str:
    return (
        f"reminder ledger row {row.status} for {scene.name(row.owner)}, "
        f"ring {scene.when(row.due)}{_elsewhere(scene, row.task)}"
    )


def _label_signoff(scene: _Scene, row: Any) -> str:
    quote = scene.row(DOCUMENT_TABLE, row.quote)
    known = quote is not None and quote.revision is not None
    target = f" on revision {quote.revision}" if known else ""
    return f"sign-off: {row.decision} by {scene.name(row.by)}{target}"


def _label_task(scene: _Scene, row: Any) -> str:
    return f"task recorded: {clean(row.title, _EXCERPT_LIMIT)}"


_LABELS: Mapping[str, Callable[[_Scene, Any], str]] = MappingProxyType(
    {
        ACCESS_TABLE: _label_access,
        CHAT_TABLE: _label_chat,
        DOCUMENT_TABLE: _label_document,
        HANDOFF_TABLE: _label_handoff,
        MAIL_TABLE: _label_mail,
        POLICY_TABLE: _label_policy,
        REMINDER_TABLE: _label_reminder,
        SIGNOFF_TABLE: _label_signoff,
        TASK_TABLE: _label_task,
    }
)


def _label(scene: _Scene, table: str, row: Any) -> str:
    """A short, safe description of one record the scene can see."""
    return clean(_LABELS[table](scene, row), LABEL_LIMIT)


def _role(scene: _Scene, table: str, row: Any) -> Tuple[Optional[str], Optional[str]]:
    """The one part worth showing for a record: (verdict, note), or two ``None``.

    Supporting a claim wins over being set aside. A reservation attempt that
    was set aside is explained as a reservation, not as the carrier of a
    quote it merely happens to attach.
    """
    parts = scene.roles.get((table, row.id), [])
    used = [part for part in parts if part[1] == USED]
    if not used and table == MAIL_TABLE and row.body.startswith(rules.HOLD_WORD):
        parts = [part for part in parts if part[0] == _FOLLOWUP] or parts
    chosen = (used or parts)[:1]
    return (chosen[0][1], chosen[0][2]) if chosen else (None, None)


def _record(scene: _Scene, table: str, row: Any) -> Dict[str, Any]:
    verdict, note = _role(scene, table, row)
    return {
        "table": table,
        "id": row.id,
        "instant": format_ist(row.at),
        "clock": clock(row.at, scene.instant),
        "label": _label(scene, table, row),
        "verdict": verdict,
        "note": None if note is None else clean(note, LABEL_LIMIT),
    }


# --- the state of each area, in plain words --------------------------------


def _owner_basis(scene: _Scene) -> str:
    handoff = scene.row(HANDOFF_TABLE, scene.groups[_FOLLOWUP]["handoff"])
    if handoff is None:
        return "task owner; no accepted handoff"
    return f"handoff {handoff.id} accepted at {scene.when(handoff.at)}"


def _state_responsibility(scene: _Scene) -> List[str]:
    owner = scene.name(scene.groups[_FOLLOWUP]["owner"])
    return [f"{owner} owns the promise ({_owner_basis(scene)})"]


def _offer(scene: _Scene) -> str:
    offer = scene.groups[_PRICE]
    current = offer["annual"] - offer["increase"]
    return (
        f"revision {scene.fact(_PRICE, 'revision')}: yearly {_money(offer['annual'])}, "
        f"{_rate(offer['bps'])} ({_money(abs(offer['increase']))}) on the current "
        f"{_money(current)}; year one {_money(offer['year_one'])}"
    )


def _state_price(scene: _Scene) -> List[str]:
    if scene.groups[_AGREEMENT] is None:
        return ["No readable signed agreement, so there is no price to compare"]
    if scene.groups[_PRICE] is None:
        return ["No valid offer on file"]
    return [f"Valid offer is {_offer(scene)}"]


def _decision(scene: _Scene, officer: str) -> str:
    if scene.groups[_APPROVAL][officer] is None:
        return "no sign-off"
    return clean(scene.fact(_APPROVAL, f"{officer}_decision"), _NAME_LIMIT) or "unknown"


def _limit_words(scene: _Scene) -> str:
    if scene.groups[_PRICE] is None:
        return "No offer to judge"
    over = scene.groups[_APPROVAL]["over_limit"]
    return "Offer is over a policy limit" if over else "Offer is within both policy limits"


def _state_approval(scene: _Scene) -> List[str]:
    approval = scene.groups[_APPROVAL]
    if approval["policy"] is None:
        return ["No room policy on file, so no price can be cleared"]
    cleared = "both required approvals in place" if approval["cleared"] else "not cleared"
    pause = (
        f"supplier contact paused by the VP (instruction {approval['instruction']})"
        if approval["paused"]
        else "supplier contact not paused"
    )
    return [
        f"{_limit_words(scene)}; VP sign-off: {_decision(scene, 'vp')}; "
        f"Finance sign-off: {_decision(scene, 'finance')}; {cleared}; {pause}"
    ]


def _state_delivery(scene: _Scene) -> List[str]:
    follow, contract = scene.groups[_FOLLOWUP], scene.groups[_AGREEMENT]
    basis = clean(scene.fact(_FOLLOWUP, "state_basis"), LABEL_LIMIT)
    line = f"{follow['state']}: {basis}; promised for {scene.stamp(follow['due'])}"
    if contract is not None:
        line += f", supplier cut-off {scene.stamp(contract['cutoff'])}"
    if follow["receipt"] is not None:
        delivered = scene.stamp(scene.fact(_FOLLOWUP, "receipt_at"))
        line += f"; receipt {follow['receipt']} delivered at {delivered}"
    return [line]


def _state_next(scene: _Scene) -> List[str]:
    basis = clean(scene.fact(_NEXT, "basis"), LABEL_LIMIT)
    return [f"{scene.groups[_NEXT]['action']}: {basis}"]


def _ring(scene: _Scene, reminder: VisibleReminder) -> str:
    late = " (already passed: surface it now)" if scene.passed(reminder.ring) else ""
    return f"ring {scene.stamp(reminder.ring)}{late}"


def _state_reminder(scene: _Scene) -> List[str]:
    verb = scene.groups[_NEXT]["reminder"]
    if scene.shown is None:
        return [f"{verb}: no reminder is shown"]
    owner = scene.name(scene.shown.owner)
    return [f"{verb}: one reminder for {owner}, {_ring(scene, scene.shown)}"]


_STATE: Mapping[str, Callable[[_Scene], List[str]]] = MappingProxyType(
    {
        "responsibility": _state_responsibility,
        "price": _state_price,
        "approval": _state_approval,
        "delivery": _state_delivery,
        "next_step": _state_next,
        "reminder": _state_reminder,
    }
)


# --- what changed between two granted requests -----------------------------


def _change_responsibility(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_FOLLOWUP], cur.groups[_FOLLOWUP]
    if before["owner"] != after["owner"]:
        return [
            f"Owner changed from {prev.name(before['owner'])} to "
            f"{cur.name(after['owner'])} ({_owner_basis(cur)})"
        ]
    if before["handoff"] != after["handoff"]:
        return [f"{cur.name(after['owner'])} still owns the promise ({_owner_basis(cur)})"]
    return []


def _change_charge(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_AGREEMENT], cur.groups[_AGREEMENT]
    if before is None and after is not None:
        return [f"The signed agreement can now be read: {_money(after['current'])} a year today"]
    if before is not None and after is None:
        return ["The signed agreement can no longer be read, so there is no price to compare"]
    if before is not None and after is not None and before["current"] != after["current"]:
        return [
            f"Current yearly charge is now {_money(after['current'])} "
            f"(was {_money(before['current'])})"
        ]
    return []


def _change_offer(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_PRICE], cur.groups[_PRICE]
    if before == after:
        return []
    if after is None:
        return [f"No valid offer any more (was revision {prev.fact(_PRICE, 'revision')})"]
    if before is None:
        return [f"Valid offer is now {_offer(cur)}"]
    revision = cur.fact(_PRICE, "revision")
    if before["quote"] == after["quote"] and before["annual"] == after["annual"]:
        if before["bps"] == after["bps"]:
            return [f"Offer revision {revision} is now cited from letter {after['letter']}"]
        return [f"Offer revision {revision}: {_rate(after['bps'])} (was {_percent(before['bps'])})"]
    return [
        f"Valid offer is now revision {revision}: {_rate(after['bps'])} "
        f"(was {_percent(before['bps'])}); yearly {_money(after['annual'])} "
        f"(was {_money(before['annual'])}); year one {_money(after['year_one'])}"
    ]


def _change_price(prev: _Scene, cur: _Scene) -> List[str]:
    return _change_charge(prev, cur) + _change_offer(prev, cur)


def _change_signoffs(prev: _Scene, cur: _Scene) -> List[str]:
    lines = []
    before, after = prev.groups[_APPROVAL], cur.groups[_APPROVAL]
    # An earlier sign-off is only comparable when it was given on the same offer.
    same_offer = prev.groups[_PRICE] is not None and cur.groups[_PRICE] is not None and (
        prev.groups[_PRICE]["quote"] == cur.groups[_PRICE]["quote"]
    )
    for officer, title in (("vp", "VP"), ("finance", "Finance")):
        if before[officer] == after[officer]:
            continue
        if after[officer] is None:
            lines.append(f"No {title} sign-off on the current offer yet")
            continue
        known = same_offer and before[officer] is not None
        was = f"; was {_decision(prev, officer)}" if known else ""
        lines.append(
            f"{title} sign-off on the current offer: {_decision(cur, officer)} "
            f"({after[officer]}){was}"
        )
    return lines


def _change_pause(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_APPROVAL], cur.groups[_APPROVAL]
    if before["paused"] != after["paused"]:
        if after["paused"]:
            return [f"The VP paused supplier contact (instruction {after['instruction']})"]
        return ["The pause on supplier contact is lifted"]
    if before["instruction"] != after["instruction"] and after["instruction"] is not None:
        effect = "contact stays paused" if after["paused"] else "it does not pause contact"
        return [f"Latest VP instruction on this task is now {after['instruction']}; {effect}"]
    return []


def _change_approval(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_APPROVAL], cur.groups[_APPROVAL]
    lines = []
    if before["policy"] != after["policy"]:
        lines.append(
            "No room policy on file any more"
            if after["policy"] is None
            else f"Room policy is now {after['policy']}"
        )
    if before["over_limit"] != after["over_limit"]:
        was = "over a limit" if before["over_limit"] else "within both"
        lines.append(f"{_limit_words(cur)} (was {was})")
    lines.extend(_change_signoffs(prev, cur))
    if before["cleared"] != after["cleared"]:
        lines.append(
            "Price now has both required approvals"
            if after["cleared"]
            else "Price no longer has both required approvals"
        )
    return lines + _change_pause(prev, cur)


def _change_delivery(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_FOLLOWUP], cur.groups[_FOLLOWUP]
    lines = []
    if before["due"] != after["due"]:
        lines.append(
            f"Promised time is now {cur.stamp(after['due'])} (was {prev.stamp(before['due'])})"
        )
    if before["receipt"] != after["receipt"]:
        if after["receipt"] is None:
            lines.append(f"No valid reservation on record any more (was {before['receipt']})")
        else:
            kept = after["state"] == rules.KEPT
            held = "kept, within the promised time" if kept else "late but held"
            delivered = cur.stamp(cur.fact(_FOLLOWUP, "receipt_at"))
            lines.append(
                f"Reservation delivered at {delivered}: {held} (receipt {after['receipt']})"
            )
    elif before["state"] != after["state"]:
        basis = clean(cur.fact(_FOLLOWUP, "state_basis"), LABEL_LIMIT)
        lines.append(f"Promise is now {after['state']} (was {before['state']}): {basis}")
    return lines


def _change_next(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = prev.groups[_NEXT]["action"], cur.groups[_NEXT]["action"]
    if before == after:
        return []
    basis = clean(cur.fact(_NEXT, "basis"), LABEL_LIMIT)
    return [f"Next step changed from {before} to {after}: {basis}"]


def _why_withdrawn(scene: _Scene) -> str:
    follow = scene.groups[_FOLLOWUP]
    if follow["receipt"] is not None:
        return "the reservation is delivered"
    if follow["state"] == rules.EXPIRED:
        return "the supplier cut-off has passed"
    return "no reminder is proposed"


def _change_reminder(prev: _Scene, cur: _Scene) -> List[str]:
    before, after = cur.shown_before, cur.shown
    verb = cur.groups[_NEXT]["reminder"]
    if before == after:
        if prev.groups[_NEXT]["reminder"] == verb:
            return []
        count = "still one reminder" if after is not None else "still none shown"
        return [f"Reminder proposal is now {verb}; {count}"]
    if after is None:
        return [f"Reminder withdrawn ({verb}): {_why_withdrawn(cur)}; none is shown"]
    if before is None:
        return [f"Reminder shown for {cur.name(after.owner)} ({verb}), {_ring(cur, after)}"]
    if before.owner != after.owner:
        return [
            f"Reminder reassigned from {cur.name(before.owner)} to {cur.name(after.owner)} "
            f"({verb}): still one reminder, {_ring(cur, after)}"
        ]
    return [f"Reminder moved ({verb}): still one reminder, {_ring(cur, after)}"]


_CHANGES: Mapping[str, Callable[[_Scene, _Scene], List[str]]] = MappingProxyType(
    {
        "responsibility": _change_responsibility,
        "price": _change_price,
        "approval": _change_approval,
        "delivery": _change_delivery,
        "next_step": _change_next,
        "reminder": _change_reminder,
    }
)


# --- does the viewer still need to act? ------------------------------------


def _deadline(scene: _Scene) -> str:
    contract = scene.groups[_AGREEMENT]
    return "" if contract is None else f" before the {scene.stamp(contract['cutoff'])} cut-off"


def _act_closed(scene: _Scene) -> Tuple[bool, str]:
    receipt = scene.groups[_FOLLOWUP]["receipt"]
    return False, (
        f"a valid reservation reached the booking desk (receipt {receipt}); "
        "price remains a separate decision"
    )


def _act_escalate(scene: _Scene) -> Tuple[bool, str]:
    return True, (
        "the supplier cut-off passed with no valid reservation: flag the missed "
        "window internally and do not treat the capacity as secured"
    )


def _act_pause(scene: _Scene) -> Tuple[bool, str]:
    owner = scene.name(scene.groups[_FOLLOWUP]["owner"])
    return True, (
        f"the VP has paused supplier contact: ask {owner} to resolve the pause "
        f"internally{_deadline(scene)}"
    )


def _act_review(scene: _Scene) -> Tuple[bool, str]:
    return True, (
        "both approvals are in place: review the approved figures; the reservation is "
        f"still open and a valid request must still reach the booking desk{_deadline(scene)}"
    )


def _act_hold(scene: _Scene) -> Tuple[bool, str]:
    owner = scene.name(scene.groups[_FOLLOWUP]["owner"])
    return True, (
        f"no valid reservation has reached the booking desk: {owner} should review "
        f"and send a capacity-only request{_deadline(scene)}"
    )


_ACT: Mapping[str, Callable[[_Scene], Tuple[bool, str]]] = MappingProxyType(
    {
        rules.CLOSED: _act_closed,
        rules.ESCALATE: _act_escalate,
        rules.PAUSE_CONTACT: _act_pause,
        rules.REVIEW_PRICE: _act_review,
        rules.REQUEST_HOLD: _act_hold,
    }
)


def _needs_action(scene: _Scene) -> Dict[str, Any]:
    """Whether the person asking still has something to do, and why."""
    decide = _ACT.get(scene.groups[_NEXT]["action"])
    answer, reason = (True, "review the proposed next step") if decide is None else decide(scene)
    viewer = scene.question["viewer"]
    return {
        "viewer": viewer,
        "viewer_name": scene.name(viewer),
        "answer": answer,
        "reason": clean(reason, 2 * LABEL_LIMIT),
    }


# --- the timeline ----------------------------------------------------------


def _shell(question: Question) -> Dict[str, Any]:
    """A stop that says only what the request itself said: the refused form."""
    instant = parse_instant(question["at"])
    return {
        "instant": format_ist(instant),
        "clock": clock(instant),
        "question": question["id"],
        "viewer": question["viewer"],
        "refused": True,
        "viewer_name": None,
        "task_title": None,
        "groups": dict.fromkeys(GROUPS),
        "baseline": False,
        "records_on_file": None,
        "new_records": [],
        "state": {area: [] for area in AREAS},
        "changes": {area: [] for area in AREAS},
        "changed": False,
        "still_needs_to_act": None,
        "reminder": None,
    }


def _reminder_view(scene: _Scene) -> Dict[str, Any]:
    step, shown = scene.groups[_NEXT], scene.shown
    return {
        "simulated": True,
        "proposal": step["reminder"],
        "ring": step["ring"],
        "ledger": step["ledger"],
        "effect": scene.effect,
        "visible": 0 if shown is None else 1,
        "owner": None if shown is None else shown.owner,
        "owner_name": None if shown is None else scene.name(shown.owner),
        "surface_now": shown is not None and scene.passed(shown.ring),
    }


def _granted(scene: _Scene, previous: Optional[_Scene]) -> Dict[str, Any]:
    stop = _shell(scene.question)
    task = scene.store.task(scene.org, scene.question["task"])
    since = None if previous is None else previous.instant
    changes = (
        {area: [] for area in AREAS}
        if previous is None
        else {area: _CHANGES[area](previous, scene) for area in AREAS}
    )
    stop.update(
        refused=False,
        viewer_name=scene.name(scene.question["viewer"]),
        task_title=None if task is None else clean(task.title, LABEL_LIMIT),
        groups=copy.deepcopy(dict(scene.groups)),
        baseline=previous is None,
        records_on_file=len(_window(scene.room(), None, scene.instant)),
        new_records=[]
        if previous is None
        else [_record(scene, *item) for item in _window(scene.room(), since, scene.instant)],
        state={area: _STATE[area](scene) for area in AREAS},
        changes=changes,
        changed=any(changes.values()),
        still_needs_to_act=_needs_action(scene),
        reminder=_reminder_view(scene),
    )
    return stop


def timeline(engine: Engine, selection: Selection) -> List[Dict[str, Any]]:
    """Return one stop per request about the selected task, in time order.

    A granted stop holds the five groups, the records that became visible in
    the room since the previous granted stop, the state of each area in plain
    words, what changed in each since that stop and whether the viewer still
    needs to act. The first granted stop is the baseline and lists no new
    records. A refused stop repeats only what the request itself said.
    """
    stops: List[Dict[str, Any]] = []
    previous: Optional[_Scene] = None
    for question, scene in _walk(engine, selection):
        if scene is None:
            stops.append(_shell(question))
            continue
        stops.append(_granted(scene, previous))
        previous = scene
    return stops


# --- answering every request twice -----------------------------------------


def answer_line(question_id: str, groups: Answer) -> bytes:
    """The bytes of one answer exactly as the answer file would hold them."""
    return json.dumps({"q": question_id, **groups}, separators=(",", ":")).encode("utf-8")


def _recompute(engine: Engine, question: Question) -> Answer:
    """Work an answer out from the records again, bypassing anything remembered."""
    task = engine.store.task(question["org"], question["task"])
    snapshot = rules.open_snapshot(
        engine.store, task, question["viewer"], parse_instant(question["at"])
    )
    if snapshot is None:
        return dict.fromkeys(GROUPS)
    return rules.decide(snapshot).shape()


def _effect(
    question: Question,
    groups: Answer,
    book: ReminderBook,
    outbox: Outbox,
    drafter: Optional[Drafter],
) -> str:
    """Apply one answer's proposal to the simulated book and outbox."""
    org, task = question["org"], question["task"]
    change = book.apply(org, task, groups[_NEXT], groups[_FOLLOWUP])
    if drafter is not None and not _refused(groups):
        outbox.settle(org, task, drafter(question, groups))
    return change.effect


def _prove(
    engine: Engine,
    question: Question,
    book: ReminderBook,
    outbox: Outbox,
    drafter: Optional[Drafter],
) -> Dict[str, Any]:
    """Answer one request twice and record what the second answer changed."""
    org, task = question["org"], question["task"]
    first = engine.answer(question)
    first_effect = _effect(question, first, book, outbox, drafter)
    second = engine.answer(question)
    second_effect = _effect(question, second, book, outbox, drafter)
    line = answer_line(question["id"], first)
    again = answer_line(question["id"], second)
    fresh = answer_line(question["id"], _recompute(engine, question))
    instant = parse_instant(question["at"])
    refused = _refused(first)
    return {
        "question": question["id"],
        "instant": format_ist(instant),
        "clock": clock(instant),
        "refused": refused,
        "identical": line == again == fresh,
        "served_from_memory": second is first,
        "bytes": len(line),
        "sha256": hashlib.sha256(line).hexdigest()[:_DIGEST_LENGTH],
        "reminders_visible": None if refused else book.visible_count(org, task),
        "reminder_effects": None if refused else [first_effect, second_effect],
        "drafts_held": None if refused or drafter is None else outbox.held_count(org, task),
    }


def _store_state(engine: Engine, selection: Selection) -> Tuple[Any, ...]:
    """What a write to the store would disturb: record counts and the room version."""
    task = engine.store.task(selection.org, selection.task)
    version = 0 if task is None else engine.store.version(task.org, task.room)
    return (sorted(engine.store.counts().items()), version)


def replay_twice(
    engine: Engine, selection: Selection, drafter: Optional[Drafter] = None
) -> Dict[str, Any]:
    """Answer every request of the selection twice and report what that proves.

    Each proof compares three renderings of the answer: the first, the replay
    and one worked out from the records again. Both passes are applied to one
    simulated reminder book, and to one outbox when ``drafter`` supplies the
    drafts an answer calls for, so a second reminder or draft would show.
    """
    book, outbox = ReminderBook(), Outbox()
    before = _store_state(engine, selection)
    proofs = [
        _prove(engine, question, book, outbox, drafter)
        for question in requests(engine, selection)
    ]
    return {
        "simulated": True,
        "requests": len(proofs),
        "all_identical": all(proof["identical"] for proof in proofs),
        "at_most_one_reminder": all((proof["reminders_visible"] or 0) <= 1 for proof in proofs),
        "reminder_log": [change.to_dict() for change in book.log],
        "repeats_ignored": book.repeats,
        "reminders_visible_at_end": book.visible_count(selection.org, selection.task),
        "drafts_held_at_end": None if drafter is None else outbox.held_count(),
        "drafts_sent": outbox.sent_count,
        "store_unchanged": before == _store_state(engine, selection),
        "proofs": proofs,
    }


# --- live records, delivered twice and out of order ------------------------


def read_records(folder: Path) -> List[Event]:
    """Read every table of a folder as ``(table, record)`` pairs.

    Should an id be repeated within a table and organisation, only its last
    copy is kept, which is the state a full load ends in. Delivery order can
    then be changed freely without changing which copy counts.
    """
    final: Dict[Tuple[str, str, str], Event] = {}
    for table in TABLES:
        path = Path(folder) / f"{table}.jsonl"
        if not path.is_file():
            raise DataError(f"missing data file: {path}")
        for _, record in read_jsonl(path):
            key = (table, repr(record.get("org")), repr(record.get("id")))
            final.pop(key, None)
            final[key] = (table, record)
    return list(final.values())


def _arrives_later(record: Mapping[str, Any], org: str, room_id: str, start: int) -> bool:
    if record.get("org") != org or record.get("room") != room_id:
        return False
    instant = _instant(record.get("at"))
    return instant is not None and instant > start


def _event_order(event: Event) -> Tuple[int, str, str]:
    table, record = event
    return (parse_instant(record["at"]), table, str(record.get("id")))


def _split(
    records: Iterable[Event], org: str, room_id: str, start: int
) -> Tuple[List[Event], List[Event]]:
    """Separate what existed at ``start`` from the room's later records."""
    base: List[Event] = []
    later: List[Event] = []
    for event in records:
        (later if _arrives_later(event[1], org, room_id, start) else base).append(event)
    later.sort(key=_event_order)
    return base, later


def _publish(engine: Engine) -> Dict[str, bytes]:
    return {
        question["id"]: answer_line(question["id"], engine.answer(question))
        for question in engine.questions
    }


def _digest(published: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for question_id in sorted(published):
        digest.update(published[question_id] + b"\n")
    return digest.hexdigest()[:_DIGEST_LENGTH]


def _deliver_twice(engine: Engine, event: Event, published: Dict[str, bytes]) -> Dict[str, Any]:
    """Deliver one record twice, re-answering only what the engine says it affects."""
    first = engine.apply(*event)
    affected = engine.affected(first)
    changed = 0
    for question in affected:
        fresh = answer_line(question["id"], engine.answer(question))
        if fresh != published[question["id"]]:
            published[question["id"]] = fresh
            changed += 1
    second = engine.apply(*event)
    return {
        "first": first.status,
        "replay": second.status,
        "re_answered": len(affected),
        "answers_changed": changed,
        "re_answered_on_replay": len(engine.affected(second)),
    }


def _feed(
    base: Iterable[Event], events: Iterable[Event], questions: Iterable[Question]
) -> Tuple[List[Dict[str, Any]], Dict[str, bytes]]:
    """Build an engine from ``base``, deliver ``events`` and return what it publishes.

    The published answers are only ever updated for the questions the engine
    reports as affected. That they still equal a full load at the end is what
    shows nothing stale was left behind.
    """
    store = Store()
    for table, record in base:
        store.ingest(table, record)
    engine = Engine(store, questions)
    published = _publish(engine)
    deliveries = [_deliver_twice(engine, event, published) for event in events]
    return deliveries, published


def _reorderings(events: List[Event]) -> List[Tuple[str, List[Event]]]:
    orders: List[Tuple[str, List[Event]]] = []
    if len(events) >= 2:
        swapped = list(events)
        swapped[0], swapped[-1] = swapped[-1], swapped[0]
        orders.append(("first and last record swapped", swapped))
    if len(events) >= 3:
        orders.append(("all records in reverse order", events[::-1]))
    return orders


def _out_of_order(
    base: List[Event],
    events: List[Event],
    questions: Iterable[Question],
    full: Mapping[str, bytes],
) -> List[Dict[str, Any]]:
    """Deliver the same records in other orders and compare each result with a full load."""
    proofs = []
    for order, shuffled in _reorderings(events):
        _, reached = _feed(base, shuffled, questions)
        proofs.append(
            {"order": order, "matches_full_load": reached == full, "sha256": _digest(reached)}
        )
    return proofs


def _event_rows(
    scenes: List[_Scene], events: List[Event], deliveries: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Describe the deliveries a granted request could see; only count the rest."""
    shown: List[Dict[str, Any]] = []
    unseen = {"count": 0, "re_answered": 0, "answers_changed": 0}
    for (table, record), delivery in zip(events, deliveries):
        record_id = record.get("id")
        scene = next((s for s in scenes if s.row(table, record_id) is not None), None)
        if scene is None:
            unseen["count"] += 1
            unseen["re_answered"] += delivery["re_answered"]
            unseen["answers_changed"] += delivery["answers_changed"]
            continue
        row = scene.row(table, record_id)
        shown.append(
            {
                "sequence": len(shown) + 1,
                "table": table,
                "id": row.id,
                "instant": format_ist(row.at),
                "clock": clock(row.at, scene.instant),
                "label": _label(scene, table, row),
                **delivery,
            }
        )
    return shown, unseen


_LIVE_KEYS = (
    "simulated", "available", "starts_at", "starts_clock", "events", "events_not_shown",
    "deliveries", "duplicates_ignored", "re_answered_total", "re_answered_on_replay_total",
    "answers_compared", "matches_full_load", "sha256", "full_load_sha256", "out_of_order",
)  # fmt: skip


def _no_live() -> Dict[str, Any]:
    """The live report for a selection with no granted request: nothing at all."""
    report: Dict[str, Any] = dict.fromkeys(_LIVE_KEYS)
    report.update(
        simulated=True, available=False, events=[], out_of_order=[], matches_full_load=True
    )
    return report


def live(engine: Engine, selection: Selection, records: Iterable[Event]) -> Dict[str, Any]:
    """Deliver the room's later records one by one and compare with a full load.

    ``engine`` holds the full load and ``records`` the raw records of the same
    folder (see :func:`read_records`). A second engine starts from everything
    except the selected room's records after the first request, then takes
    each of those in time order, twice. Deliveries no granted request could
    see are still made, but only counted. With no granted request at all the
    report says nothing.
    """
    walk = _walk(engine, selection)
    scenes = [scene for _, scene in walk if scene is not None]
    if not scenes:
        return _no_live()
    start = parse_instant(walk[0][0]["at"])
    base, events = _split(list(records), selection.org, scenes[0].room_id, start)
    full = _publish(engine)
    deliveries, published = _feed(base, events, engine.questions)
    shown, unseen = _event_rows(scenes, events, deliveries)
    return {
        "simulated": True,
        "available": True,
        "starts_at": format_ist(start),
        "starts_clock": clock(start),
        "events": shown,
        "events_not_shown": unseen,
        "deliveries": 2 * len(events),
        "duplicates_ignored": sum(1 for item in deliveries if item["replay"] == DUPLICATE),
        "re_answered_total": sum(item["re_answered"] for item in deliveries),
        "re_answered_on_replay_total": sum(item["re_answered_on_replay"] for item in deliveries),
        "answers_compared": len(full),
        "matches_full_load": published == full,
        "sha256": _digest(published),
        "full_load_sha256": _digest(full),
        "out_of_order": _out_of_order(base, events, engine.questions, full),
    }


# --- the whole report ------------------------------------------------------


def fingerprint(folder: Path) -> Dict[str, Any]:
    """Digest every data file of a folder, to show a run left the input alone."""
    digest = hashlib.sha256()
    count = 0
    for path in sorted(Path(folder).glob("*.jsonl")):
        digest.update(path.name.encode("utf-8") + b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        digest.update(b"\0")
        count += 1
    return {"files": count, "sha256": digest.hexdigest()}


def _proved(report: Mapping[str, Any]) -> bool:
    twice, feed = report.get("twice"), report.get("live")
    if twice is not None and not (
        twice["all_identical"] and twice["at_most_one_reminder"] and twice["store_unchanged"]
    ):
        return False
    if feed is not None and not (
        feed["matches_full_load"]
        and all(item["matches_full_load"] for item in feed.get("out_of_order", ()))
    ):
        return False
    return True


def build_report(
    engine: Engine,
    selection: Selection,
    twice: bool = False,
    records: Optional[Iterable[Event]] = None,
    drafter: Optional[Drafter] = None,
) -> Dict[str, Any]:
    """Assemble the timeline and, on request, the replay and live proofs.

    ``ok`` is false as soon as any proof fails. The task title appears only
    when at least one request was granted.
    """
    stops = timeline(engine, selection)
    title = next((stop["task_title"] for stop in stops if stop["task_title"]), None)
    report: Dict[str, Any] = {
        "simulated": True,
        "notice": SIMULATED_NOTICE,
        "selection": dict(selection.to_dict(), requests=len(stops), task_title=title),
        "stops": stops,
    }
    if twice:
        report["twice"] = replay_twice(engine, selection, drafter)
    if records is not None:
        report["live"] = live(engine, selection, records)
    report["ok"] = _proved(report)
    return report


# --- text rendering --------------------------------------------------------

_WIDTH = 100
_MAX_LISTED = 12
_MAX_EVENTS = 24
_BOLD, _DIM, _RED, _GREEN, _YELLOW, _CYAN = "1", "2", "31", "32", "33", "36"
_AREA_TITLES: Mapping[str, str] = MappingProxyType(
    {
        "responsibility": "Responsibility",
        "price": "Price",
        "approval": "Approval",
        "delivery": "Delivery",
        "next_step": "Next step",
        "reminder": "Reminder",
    }
)
_PAD = max(len(title) for title in _AREA_TITLES.values()) + 2
# One bounded class and a literal: linear time.
_CLOCK_GAP = re.compile(r"([0-9]) (am|pm)\b")


class _Paint:
    """Wraps text in a colour only when colour is wanted."""

    __slots__ = ("enabled",)

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text


def _safe(value: Any) -> str:
    """Identifiers and names are data too: clean them before they are printed."""
    return clean(value, LABEL_LIMIT)


def _verdict(passed: bool, paint: _Paint) -> str:
    return paint(_GREEN, "OK") if passed else paint(_RED, "FAILED")


def _wrap(text: str, width: int) -> List[str]:
    """Wrap ``text`` without parting a clock time from its am or pm."""
    glued = _CLOCK_GAP.sub("\\1\u00a0\\2", text)
    parts = textwrap.wrap(glued, max(20, width), break_on_hyphens=False)
    return [part.replace("\u00a0", " ") for part in parts] or [""]


def _block(lead: str, text: str, indent: int, shown: Optional[str] = None) -> List[str]:
    """Wrap ``text`` after ``lead``, aligning continuation lines under the text.

    ``shown`` replaces the lead in the output while the lead keeps deciding
    the widths, so a coloured or blanked lead does not disturb the layout.
    """
    parts = _wrap(text, _WIDTH - indent - len(lead))
    pad = " " * indent
    first = pad + (lead if shown is None else shown) + parts[0]
    return [first] + [pad + " " * len(lead) + part for part in parts[1:]]


def _area_lines(areas: Mapping[str, List[str]], paint: _Paint) -> List[str]:
    lines: List[str] = []
    for area in AREAS:
        lead = f"{_AREA_TITLES[area]:<{_PAD}}"
        for position, text in enumerate(areas.get(area, ())):
            shown = " " * len(lead) if position else paint(_CYAN, lead)
            tag = " [simulated]" if area == "reminder" else ""
            lines.extend(_block(lead, _safe_long(text) + tag, 4, shown))
    return lines


def _para(text: str) -> List[str]:
    return _block("", text, 4)


def _safe_long(value: Any) -> str:
    return clean(value, 4 * LABEL_LIMIT)


def _record_lines(records: List[Mapping[str, Any]], paint: _Paint) -> List[str]:
    if not records:
        return ["    No new records in this room."]
    lines = [f"    New records in this room ({len(records)}):"]
    for record in records[:_MAX_LISTED]:
        lead = f"{_safe(record['clock']):>8}  {_safe(record['table']):<9} {_safe(record['id'])}  "
        lines.extend(_block(lead, _safe(record["label"]), 6))
        if record["verdict"] is not None:
            word = "used" if record["verdict"] == USED else "set aside"
            note = _block("-> ", f"{word}: {_safe(record['note'])}", 6 + len(lead))
            lines.extend(paint(_DIM, line) for line in note)
    if len(records) > _MAX_LISTED:
        more = len(records) - _MAX_LISTED
        lines.append(f"      ... and {more} more (all are listed with --json)")
    return lines


def _act_lines(needs: Mapping[str, Any], paint: _Paint) -> List[str]:
    word = paint(_YELLOW, "YES") if needs["answer"] else paint(_GREEN, "NO")
    question = f"Does {_safe(needs['viewer_name'])} still need to act?"
    return [f"    {paint(_BOLD, question)} {word}"] + _block("", _safe_long(needs["reason"]), 6)


def _proof_line(proof: Mapping[str, Any], paint: _Paint) -> str:
    """The one-line proof for a stop; kept on one line so it can be grepped."""
    lead = f"    Replay: {_verdict(proof['identical'], paint)} - "
    if not proof["identical"]:
        return lead + "the answers differ"
    if proof["refused"]:
        return lead + "the second answer is the same refusal; nothing is shown"
    first, second = proof["reminder_effects"]
    drafts = "" if proof["drafts_held"] is None else f"; drafts held {proof['drafts_held']}, sent 0"
    return (
        f"{lead}same {proof['bytes']} bytes (sha256 {proof['sha256']}); "
        f"reminders visible: {proof['reminders_visible']} ({first}, then {second}){drafts}"
    )


def _stop_lines(
    number: int, stop: Mapping[str, Any], proof: Optional[Mapping[str, Any]], paint: _Paint
) -> List[str]:
    who = _safe(stop["viewer"] if stop["refused"] else stop["viewer_name"])
    head = f"[{number}] {_safe(stop['clock'])}  request {_safe(stop['question'])}  {who}"
    lines = ["", paint(_BOLD, head)]
    if stop["refused"]:
        lines.append("    Refused: this viewer holds no current grant. Nothing is shown.")
    elif stop["baseline"]:
        lines.append(f"    Starting point: {stop['records_on_file']} records on file in this room.")
        lines.extend(_area_lines(stop["state"], paint))
    else:
        lines.extend(_record_lines(stop["new_records"], paint))
        if stop["changed"]:
            lines.extend(_area_lines(stop["changes"], paint))
        else:
            lines.append("    No change since the previous request: the answer is the same.")
    if not stop["refused"]:
        lines.extend(_act_lines(stop["still_needs_to_act"], paint))
    if proof is not None:
        lines.append(_proof_line(proof, paint))
    return lines


def _twice_lines(twice: Mapping[str, Any], paint: _Paint) -> List[str]:
    same = sum(1 for proof in twice["proofs"] if proof["identical"])
    passed = twice["all_identical"] and twice["at_most_one_reminder"] and twice["store_unchanged"]
    lines = ["", paint(_BOLD, "Replay proof ") + _verdict(passed, paint)]
    lines += _para(
        f"Requests answered twice: {twice['requests']}. Identical both times and when "
        f"recomputed from the records: {same}."
    )
    lines += _para(
        f"Reminders: {'never' if twice['at_most_one_reminder'] else 'AT SOME POINT'} more "
        f"than one visible; {len(twice['reminder_log'])} effective changes logged, "
        f"{twice['repeats_ignored']} repeats ignored; "
        f"{twice['reminders_visible_at_end']} visible at the end."
    )
    if twice["drafts_held_at_end"] is not None:
        lines += _para(f"Drafts: {twice['drafts_held_at_end']} held for review, 0 sent.")
    state = "unchanged" if twice["store_unchanged"] else "CHANGED"
    return lines + _para(f"Records in memory: {state}. No answer wrote anything back.")


def _event_lines(feed: Mapping[str, Any]) -> List[str]:
    lines = ["     #      time  table     id             1st    2nd        re-answered  changed"]
    for event in feed["events"][:_MAX_EVENTS]:
        lead = (
            f"    {event['sequence']:>2}  {_safe(event['clock']):>8}  {_safe(event['table']):<9} "
            f"{_safe(event['id']):<14} {event['first']:<6} {event['replay']:<10} "
            f"{event['re_answered']:>11}  {event['answers_changed']:>7}"
        )
        lines.append(lead)
        lines.extend(_block("", _safe(event["label"]), 8))
    if len(feed["events"]) > _MAX_EVENTS:
        more = len(feed["events"]) - _MAX_EVENTS
        lines.append(f"    ... and {more} more deliveries (all are listed with --json)")
    unseen = feed["events_not_shown"]
    if unseen["count"]:
        lines += _para(
            f"+ {unseen['count']} later record(s) delivered twice but not shown, because no "
            f"granted request could see them: {unseen['re_answered']} re-answered, "
            f"{unseen['answers_changed']} changed"
        )
    return lines


def _live_lines(feed: Mapping[str, Any], paint: _Paint) -> List[str]:
    if not feed["available"]:
        return ["", paint(_BOLD, "Live feed"), "    Nothing to show for this viewer."]
    passed = feed["matches_full_load"] and all(
        item["matches_full_load"] for item in feed["out_of_order"]
    )
    lines = ["", paint(_BOLD, "Live feed ") + _verdict(passed, paint)]
    lines += _para(
        f"Start: only what existed at {_safe(feed['starts_clock'])}. Each later record of "
        "the room is then delivered twice, in time order."
    )
    lines.extend(_event_lines(feed))
    lines += _para(
        f"Duplicates: {feed['duplicates_ignored']} of {feed['deliveries']} deliveries were "
        f"repeats; they caused {feed['re_answered_on_replay_total']} re-answers."
    )
    lines += _para(
        f"Incremental updates re-answered {feed['re_answered_total']} answers in all. "
        f"All {feed['answers_compared']} answers then compared with a full load "
        f"(sha256 {feed['sha256']} vs {feed['full_load_sha256']}):"
    )
    lines[-1] += " " + _verdict(feed["matches_full_load"], paint)
    for item in feed["out_of_order"]:
        lines.append(
            f"    Out of order, {item['order']} (sha256 {item['sha256']}): "
            + _verdict(item["matches_full_load"], paint)
        )
    return lines


def _input_lines(source: Mapping[str, Any], paint: _Paint) -> List[str]:
    state = _verdict(source["unchanged"], paint)
    return [
        "",
        f"Input files after the run: {state} - {source['files']} files unchanged, "
        f"sha256 {source['sha256'][:_DIGEST_LENGTH]}"
        if source["unchanged"]
        else f"Input files after the run: {state} - the folder was modified",
    ]


def render(report: Mapping[str, Any], color: bool = False) -> str:
    """Render a report from :func:`build_report` as text for a terminal."""
    paint = _Paint(color)
    chosen = report["selection"]
    head = (
        f"Replay of one renewal - organisation {_safe(chosen['org'])}, "
        f"task {_safe(chosen['task'])}"
    )
    if chosen["task_title"]:
        head += f": {_safe(chosen['task_title'])}"
    scope = "" if chosen["viewer"] is None else f" by viewer {_safe(chosen['viewer'])}"
    lines = [
        paint(_BOLD, head),
        f"Requests: {chosen['requests']}{scope}, in time order.",
        report["notice"],
    ]
    proofs = {proof["question"]: proof for proof in report.get("twice", {}).get("proofs", ())}
    for number, stop in enumerate(report["stops"], 1):
        lines.extend(_stop_lines(number, stop, proofs.get(stop["question"]), paint))
    if "twice" in report:
        lines.extend(_twice_lines(report["twice"], paint))
    if "live" in report:
        lines.extend(_live_lines(report["live"], paint))
    if "input" in report:
        lines.extend(_input_lines(report["input"], paint))
    return "\n".join(lines)


# --- command line ----------------------------------------------------------


def _wants_color(args: argparse.Namespace) -> bool:
    if args.no_color or args.json or "NO_COLOR" in os.environ:
        return False
    return sys.stdout.isatty()


def run(args: argparse.Namespace) -> int:
    """Replay one renewal of a folder; exit status 1 when a proof fails."""
    folder = Path(args.folder)
    before = fingerprint(folder)
    engine = Engine.from_folder(folder)
    selection = select(engine, question=args.question, task=args.task, viewer=args.viewer)
    records = read_records(folder) if args.live else None
    report = build_report(engine, selection, twice=args.twice, records=records)
    after = fingerprint(folder)
    report["input"] = dict(before, unchanged=before == after)
    report["ok"] = report["ok"] and before == after
    text = json.dumps(report, indent=2) if args.json else render(report, _wants_color(args))
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    return EXIT_OK if report["ok"] else EXIT_FAILURE


def add_parser(commands: Any) -> None:
    """Register the ``replay`` subcommand on a subparsers object."""
    parser = commands.add_parser(
        "replay",
        help="advance the clock through one renewal and prove replays are safe",
        description=(
            "Walk the requests made about one task in time order, showing what "
            "changed at each. Everything is simulated: nothing is sent, booked, "
            "signed or scheduled."
        ),
    )
    parser.add_argument("folder", type=Path, help="folder holding the questions and table files")
    chosen = parser.add_mutually_exclusive_group()
    chosen.add_argument(
        "--question", metavar="ID", help="replay this question's task, as its viewer sees it"
    )
    chosen.add_argument(
        "--task", metavar="ID", help="replay this task (default: the most asked-about task)"
    )
    parser.add_argument("--viewer", metavar="ID", help="only this viewer's requests")
    parser.add_argument(
        "--twice", action="store_true", help="answer every request twice and compare the bytes"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="deliver the room's later records one by one, twice and out of order",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--no-color", action="store_true", help="never colour the output")
    parser.set_defaults(handler=run)
