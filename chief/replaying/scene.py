"""Choosing what to replay, answering one request, and labels for records.

A :class:`Scene` is one granted request: its answer, the evidence behind it
and lookups that stay inside the answer's organisation and room and stop at
the request's instant. Everything said about a stop, including the short
label of each record, goes through a scene, so nothing can draw on a record
the answer itself could not see.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

from chief import rules, textsafe
from chief.engine import Engine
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
    TASK_TABLE,
    TASKS,
)
from chief.replaying.common import (
    AGREEMENT,
    EXCERPT_LIMIT,
    FOLLOWUP,
    LABEL_LIMIT,
    NAME_LIMIT,
    NEXT,
    REQUEST_LIMIT,
    Answer,
    Question,
    instant_of,
    refused,
    when,
)
from chief.simulator import ReminderBook, VisibleReminder, clean
from chief.store import DataError, Room, Store
from chief.timeutil import format_ist, parse_instant
from chief.trace import USED, Trace

__all__ = [
    "Scene",
    "Selection",
    "label",
    "on_file",
    "record_entry",
    "replayed",
    "requests",
    "select",
    "walk",
    "window",
]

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


def _by_question(
    engine: Engine, question: str, viewer: Optional[str], org: Optional[str]
) -> Selection:
    for asked in engine.questions:
        if asked["id"] == question and (org is None or asked["org"] == org):
            return Selection(asked["org"], asked["task"], viewer or asked["viewer"])
    raise DataError(f"no loaded question has the id {clean(question)!r}")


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
        return _by_question(engine, question, viewer, org)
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


def replayed(engine: Engine, selection: Selection) -> List[Question]:
    """The requests actually walked: the first :data:`REQUEST_LIMIT` in time order."""
    return requests(engine, selection)[:REQUEST_LIMIT]


# --- one granted request ---------------------------------------------------


class Scene:
    """One granted request: its answer, the facts behind it and safe lookups."""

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
        named = "" if person is None else clean(person.name, NAME_LIMIT)
        return named or clean(staff_id, NAME_LIMIT) or "nobody"

    def row(self, table: str, record_id: Optional[str]) -> Optional[Any]:
        """A record by id, only if it is in this room and already recorded."""
        found = self.store.record(table, self.org, record_id)
        if found is None or getattr(found, "room", None) != self.room_id:
            return None
        return found if found.at <= self.instant else None

    def fact(self, group: str, name: str) -> Any:
        return self.facts.get(group, {}).get(name)

    def when(self, instant: Optional[int]) -> str:
        """India time of an instant, with the day only when it is another day."""
        return when(instant, self.instant)

    def stamp(self, text: Optional[str]) -> str:
        """India time of one of the answer's own stamps."""
        return self.when(instant_of(text))

    def passed(self, text: Optional[str]) -> bool:
        """Whether one of the answer's own stamps is already behind the request."""
        instant = instant_of(text)
        return instant is not None and instant < self.instant


def _roles(trace: Trace) -> Dict[Tuple[str, str], List[Tuple[str, str, str]]]:
    """Every part each examined record played: (group, verdict, note), in order."""
    roles: Dict[Tuple[str, str], List[Tuple[str, str, str]]] = {}
    for item in trace.items:
        roles.setdefault((item.table, item.record_id), []).append(
            (item.group, item.verdict, item.note)
        )
    return roles


def _observe(engine: Engine, question: Question, book: ReminderBook) -> Optional[Scene]:
    """Answer one request with its evidence; ``None`` when it is refused."""
    trace = Trace()
    groups = engine.answer(question, trace)
    task = engine.store.task(question["org"], question["task"])
    if refused(groups) or task is None:
        return None
    scene = Scene(engine.store, question, task.room, groups, trace)
    scene.shown_before = book.visible(scene.org, question["task"])
    scene.effect = book.apply(scene.org, question["task"], groups[NEXT], groups[FOLLOWUP]).effect
    scene.shown = book.visible(scene.org, question["task"])
    return scene


def walk(engine: Engine, selection: Selection) -> List[Tuple[Question, Optional[Scene]]]:
    """Answer the replayed requests in order against one fresh reminder book."""
    book = ReminderBook()
    asked = replayed(engine, selection)
    return [(question, _observe(engine, question, book)) for question in asked]


def window(room: Optional[Room], after: Optional[int], until: int) -> List[Tuple[str, Any]]:
    """A room's records recorded after ``after`` and by ``until``, oldest first."""
    if room is None:
        return []
    found: List[Tuple[str, Any]] = []
    for table, index in _PRIMARY.items():
        for line in room.timelines(index):
            found.extend((table, row) for row in line.between(after, until))
    found.sort(key=lambda item: (item[1].at, item[0], item[1].id))
    return found


def on_file(room: Optional[Room], until: int) -> int:
    """How many of a room's records were recorded by ``until``."""
    if room is None:
        return 0
    lines = [line for index in _PRIMARY.values() for line in room.timelines(index)]
    return sum(len(line.between(None, until)) for line in lines)


# --- short labels for records ----------------------------------------------

_ACCESS_WORDS: Mapping[str, str] = MappingProxyType(
    {rules.GRANT: "granted to", "revoke": "revoked for"}
)


def _elsewhere(scene: Scene, task_id: str) -> str:
    return "" if task_id == scene.question["task"] else " (another task)"


def _label_access(scene: Scene, row: Any) -> str:
    words = _ACCESS_WORDS.get(row.state, f"{row.state} for")
    return f"access {words} {scene.name(row.viewer)}"


def _label_chat(scene: Scene, row: Any) -> str:
    where = "on this task" if row.link == scene.question["task"] else "linked elsewhere"
    return f'chat from {scene.name(row.writer)} {where}: "{clean(row.text, EXCERPT_LIMIT)}"'


def _label_document(scene: Scene, row: Any) -> str:
    if row.kind == QUOTATION:
        return f"quotation revision {row.revision} filed ({row.status}, lot {row.lot})"
    if row.kind == AMENDMENT:
        return f"amendment series {row.series} filed ({row.status})"
    return f"{row.kind} filed ({row.status}): {clean(row.title, EXCERPT_LIMIT)}"


def _label_handoff(scene: Scene, row: Any) -> str:
    return f"{row.status} handoff to {scene.name(row.to)}{_elsewhere(scene, row.task)}"


def _revisions(scene: Scene, mail: Any) -> List[str]:
    """Revision numbers of the visible quotations a mail carries."""
    found = []
    for file_id in mail.files:
        doc = scene.row(DOCUMENT_TABLE, file_id)
        if doc is not None and doc.kind == QUOTATION and doc.revision is not None:
            found.append(str(doc.revision))
    return found


def _label_mail(scene: Scene, row: Any) -> str:
    contract = scene.groups[AGREEMENT]
    if row.body.startswith(rules.HOLD_WORD):
        at_desk = contract is not None and row.to == contract["desk"]
        return f"HOLD {row.delivery} to {'booking desk' if at_desk else 'another address'}"
    sender = clean(row.sender, NAME_LIMIT) or "an unknown sender"
    revisions = _revisions(scene, row)
    if revisions:
        return f"quote revision {', '.join(revisions)} {row.delivery} from {sender}"
    return f"mail {row.delivery} from {sender}: {clean(row.subject, EXCERPT_LIMIT)}"


def _label_policy(scene: Scene, row: Any) -> str:
    return (
        f"room policy recorded: increase limit {textsafe.percent(row.max_bps)}, "
        f"year-one limit {textsafe.inr(row.year_one_limit)}"
    )


def _label_reminder(scene: Scene, row: Any) -> str:
    return (
        f"reminder ledger row {row.status} for {scene.name(row.owner)}, "
        f"ring {scene.when(row.due)}{_elsewhere(scene, row.task)}"
    )


def _label_signoff(scene: Scene, row: Any) -> str:
    quote = scene.row(DOCUMENT_TABLE, row.quote)
    known = quote is not None and quote.revision is not None
    target = f" on revision {quote.revision}" if known else ""
    return f"sign-off: {row.decision} by {scene.name(row.by)}{target}"


def _label_task(scene: Scene, row: Any) -> str:
    return f"task recorded: {clean(row.title, EXCERPT_LIMIT)}"


_LABELS: Mapping[str, Callable[[Scene, Any], str]] = MappingProxyType(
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


def label(scene: Scene, table: str, row: Any) -> str:
    """A short, safe description of one record the scene can see."""
    return clean(_LABELS[table](scene, row), LABEL_LIMIT)


def _role(scene: Scene, table: str, row: Any) -> Tuple[Optional[str], Optional[str]]:
    """The one part worth showing for a record: (verdict, note), or two ``None``.

    Supporting a claim wins over being set aside. A reservation attempt that
    was set aside is explained as a reservation, not as the carrier of a
    quote it merely happens to attach.
    """
    parts = scene.roles.get((table, row.id), [])
    used = [part for part in parts if part[1] == USED]
    if not used and table == MAIL_TABLE and row.body.startswith(rules.HOLD_WORD):
        parts = [part for part in parts if part[0] == FOLLOWUP] or parts
    chosen = (used or parts)[:1]
    return (chosen[0][1], chosen[0][2]) if chosen else (None, None)


def record_entry(scene: Scene, table: str, row: Any) -> Dict[str, Any]:
    """One record as a stop lists it: where it came from and the part it played."""
    verdict, note = _role(scene, table, row)
    return {
        "table": table,
        "id": row.id,
        "instant": format_ist(row.at),
        "clock": scene.when(row.at),
        "label": label(scene, table, row),
        "verdict": verdict,
        "note": None if note is None else clean(note, LABEL_LIMIT),
    }
