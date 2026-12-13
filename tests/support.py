"""Synthetic one-room datasets for the regression suite.

The shipped data never lands a record exactly on a boundary (a question at
the due time, a rider effective at the question instant, a rate exactly on a
limit). These builders write a small, fully understood dataset to a folder so
a test can move one record onto a boundary and state the exact answer.

Everything here is invented: the organisation, the people, the addresses and
the amounts belong to no real dataset. A test names only what it varies; the
rest comes from the defaults below, whose answer is :func:`expected`.
"""

from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple
from unittest import mock

from chief import rules
from chief.engine import Engine

__all__ = [
    "AGREEMENT",
    "ANALYST",
    "BACKUP",
    "CUTOFF",
    "DAY",
    "DESK",
    "DUE",
    "FINANCE",
    "GRANT",
    "GROUPS",
    "LEAD",
    "LETTER",
    "LOT",
    "OLD_VP",
    "ORG",
    "OTHER_ORG",
    "OWNER",
    "POLICY",
    "QUOTE",
    "REPO",
    "ROOM",
    "SUPPLIER",
    "TABLES",
    "TASK",
    "VP",
    "access",
    "agreement",
    "agreement_text",
    "answer",
    "ask",
    "chat",
    "each_table",
    "email_of",
    "expected",
    "expected_answer",
    "handoff",
    "hold",
    "inr",
    "ist",
    "letter",
    "load",
    "mail",
    "policy",
    "priced",
    "question",
    "quote",
    "recalled",
    "served",
    "quote_lines",
    "reminder",
    "rider",
    "signoff",
    "staff",
    "tables",
    "task",
    "utc",
    "write_dataset",
    "write_tables",
]

REPO = Path(__file__).resolve().parent.parent

TABLES = (
    "access",
    "chat",
    "documents",
    "handoffs",
    "mail",
    "policy",
    "reminders",
    "signoffs",
    "staff",
    "tasks",
)
GROUPS = ("agreement", "price", "approval", "followup", "next")

ORG, OTHER_ORG = "AC", "ZQ"
ROOM = "room-main"
DAY = "2026-12-14"

LEAD, OWNER, BACKUP = "s-lead", "s-owner", "s-backup"
VP, FINANCE, OLD_VP, ANALYST = "s-vp", "s-finance", "s-old-vp", "s-analyst"
_PEOPLE = (LEAD, OWNER, BACKUP, VP, FINANCE, OLD_VP, ANALYST)

TASK = "t-reserve"
AGREEMENT = "d-agreement"
QUOTE, LETTER = "d-quote-1", "m-letter-1"
POLICY, GRANT = "p-current", "a-grant"

LOT = "LT-7"
SUPPLIER = "offers@supplier.example"
DESK = "capacity@supplier.example"

Row = Dict[str, Any]
Line = Tuple[str, int, str]


# --- instants --------------------------------------------------------------


def ist(clock: str, day: str = DAY) -> str:
    """Spell an India-time stamp: ``ist("15:30")`` or ``ist("15:30:01")``."""
    return f"{day}T{clock}+05:30"


def utc(clock: str, day: str = DAY) -> str:
    """Spell the same kind of stamp with a zero offset, as part of the data does."""
    return f"{day}T{clock}+00:00"


CREATED = ist("22:00", "2026-12-11")
DUE = ist("15:30")
CUTOFF = ist("17:00")
RING = ist("15:15")
LONG_AGO = ist("09:00", "2026-12-01")


# --- document text ---------------------------------------------------------


def inr(amount: int) -> str:
    """Render an amount the way the documents print it: ``INR 4,00,000``."""
    digits = str(amount)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "INR " + ",".join(groups + [tail])


def priced(label: str, amount: int, term: str) -> str:
    """One priced line: ``Fleet | INR 4,00,000 | month``."""
    return f"{label} | {inr(amount)} | {term}"


def agreement_text(
    lot: str = LOT,
    supplier: str = SUPPLIER,
    desk: str = DESK,
    cutoff: str = CUTOFF,
    lines: Sequence[Line] = (("Fleet", 400000, "month"), ("Refundable deposit", 125000, "once")),
) -> str:
    """Contract prose in the clause format of the signed agreements."""
    return "\n".join(
        [
            "Northfield / Example Coaches / Night shift renewal",
            f"Schedule {lot}. Service for the night shift. Signed by both parties.",
            *(priced(*line) for line in lines),
            "Ten scheduled vehicles. Standby capacity is priced in the signed riders.",
            f"Only offers from {supplier} count.",
            f"Write to {desk} before {cutoff} to keep 12 buses available until "
            "2026-12-15T17:00+05:30. Only the assigned buyer or procurement lead can "
            "exercise this option. Use HOLD followed by the schedule code. This only "
            "reserves capacity. A price change requires separate signatures. A draft "
            "or delivery failure has no effect.",
        ]
    )


def quote_lines(
    fleet: Line = ("Fleet", 420000, "month"),
    dispatch: Line = ("Dispatch", 5000, "month"),
    mobilisation: Line = ("Mobilisation", 100000, "once"),
) -> List[Line]:
    """Priced lines of a quotation, with the optional and refundable decoys."""
    return [
        ("Optional GPS", 9500, "month"),
        fleet,
        ("Refundable deposit", 180000, "once"),
        dispatch,
        mobilisation,
    ]


def _text(preamble: str, lines: Iterable[Line]) -> str:
    return "\n".join([preamble, *(priced(*line) for line in lines)])


# --- rows ------------------------------------------------------------------


def _row(row_id: str, at: str, fields: Mapping[str, Any], extra: Mapping[str, Any]) -> Row:
    row: Row = {"id": row_id, "org": ORG, "room": ROOM, "at": at}
    row.update(fields)
    row.update(extra)
    return row


def email_of(staff_id: str) -> str:
    """The address the default staff member with this id writes from."""
    return f"{staff_id}@buyer.example"


def staff(staff_id: str, **extra: Any) -> Row:
    """A staff member; staff carry neither a room nor an instant."""
    row: Row = {
        "id": staff_id,
        "org": ORG,
        "name": staff_id.replace("-", " ").title(),
        "email": email_of(staff_id),
        "role": "staff",
        "active": True,
    }
    row.update(extra)
    return row


def task(task_id: str = TASK, **extra: Any) -> Row:
    """The promise: get a written reservation to the supplier desk by ``due``."""
    fields = {
        "source": AGREEMENT,
        "origin": None,
        "owner": OWNER,
        "due": DUE,
        "title": "Confirm the bus reservation",
        "summary": "Written reservation request to the supplier desk by the due time.",
    }
    return _row(task_id, extra.pop("at", CREATED), fields, extra)


def agreement(doc_id: str = AGREEMENT, **extra: Any) -> Row:
    """The signed contract. ``text`` defaults to :func:`agreement_text`."""
    fields = {
        "kind": "agreement",
        "title": "Night shift renewal SIGNED",
        "author": OWNER,
        "docket": "file-1",
        "parent": None,
        "status": "signed",
        "effective": LONG_AGO,
        "text": agreement_text(),
    }
    return _row(doc_id, extra.pop("at", LONG_AGO), fields, extra)


def rider(
    doc_id: str,
    lines: Sequence[Line] = (("Standby vehicles", 40000, "month"),),
    **extra: Any,
) -> Row:
    """A signed amendment of series B, recorded and effective before the day."""
    fields = {
        "kind": "amendment",
        "title": "Night shift renewal / Rider",
        "author": OWNER,
        "docket": "file-1",
        "parent": AGREEMENT,
        "status": "signed",
        "effective": ist("07:20", "2026-12-13"),
        "text": _text(
            "Change. Replace earlier copies of this rider.",
            [*lines, ("One-time fit-out", 45000, "once")],
        ),
        "series": "B",
    }
    return _row(doc_id, extra.pop("at", ist("22:00", "2026-12-12")), fields, extra)


def quote(
    doc_id: str = QUOTE,
    revision: int = 1,
    lines: Optional[Sequence[Line]] = None,
    **extra: Any,
) -> Row:
    """An issued quotation on the contract and lot, effective when recorded."""
    at = extra.pop("at", ist("12:50"))
    fields = {
        "kind": "quotation",
        "title": f"Renewal FINAL r{revision}",
        "author": None,
        "docket": "file-1",
        "parent": AGREEMENT,
        "status": "issued",
        "effective": at,
        "text": _text(
            f"Tariff letter {LOT}. Prices exclude taxes.",
            quote_lines() if lines is None else lines,
        ),
        "revision": revision,
        "lot": LOT,
        "access_ends": None,
    }
    return _row(doc_id, at, fields, extra)


def mail(mail_id: str, **extra: Any) -> Row:
    """An ordinary received mail from the supplier sender to the lead."""
    fields = {
        "thread": f"thread-{mail_id}",
        "sender": SUPPLIER,
        "to": email_of(LEAD),
        "subject": "Night shift renewal",
        "body": "Please read the attached fee schedule.",
        "delivery": "received",
        "files": [],
    }
    return _row(mail_id, extra.pop("at", ist("12:55")), fields, extra)


def letter(mail_id: str = LETTER, quote_id: str = QUOTE, **extra: Any) -> Row:
    """The supplier's mail carrying a quotation."""
    return mail(mail_id, files=[quote_id], **extra)


def hold(mail_id: str, at: str, **extra: Any) -> Row:
    """A delivered reservation request from the task owner to the desk."""
    fields = {
        "sender": email_of(OWNER),
        "to": DESK,
        "subject": "Re: Please confirm",
        "body": f"HOLD {LOT} / Monday night shift\nPlease see the attached reference.",
        "delivery": "delivered",
    }
    fields.update(extra)
    return mail(mail_id, at=at, **fields)


def policy(policy_id: str = POLICY, **extra: Any) -> Row:
    """Room limits and the two officers who may approve."""
    fields = {
        "vp": VP,
        "finance": FINANCE,
        "max_bps": 800,
        "year_one_limit": 5500000,
        "note": "Route any increase above either limit to the VP.",
    }
    return _row(policy_id, extra.pop("at", ist("04:20", "2026-12-10")), fields, extra)


def signoff(signoff_id: str, by: str, decision: str, at: str, **extra: Any) -> Row:
    """One officer's decision, on the default quotation unless ``quote`` says otherwise."""
    return _row(signoff_id, at, {"quote": QUOTE, "by": by, "decision": decision}, extra)


def chat(chat_id: str, text: str, at: str, **extra: Any) -> Row:
    """A chat message, from the VP about the task unless stated otherwise."""
    return _row(chat_id, at, {"writer": VP, "text": text, "link": TASK}, extra)


def handoff(handoff_id: str, at: str, **extra: Any) -> Row:
    """An accepted transfer of the task to the backup buyer."""
    return _row(handoff_id, at, {"task": TASK, "to": BACKUP, "status": "accepted"}, extra)


def reminder(reminder_id: str, at: str, **extra: Any) -> Row:
    """An open reminder for the owner, fifteen minutes before the promise."""
    fields = {"task": TASK, "owner": OWNER, "due": RING, "status": "open"}
    return _row(reminder_id, at, fields, extra)


def access(access_id: str = GRANT, state: str = "grant", **extra: Any) -> Row:
    """A grant (or revocation) for the lead in the room."""
    fields = {"viewer": LEAD, "state": state}
    return _row(access_id, extra.pop("at", ist("18:00", "2026-12-07")), fields, extra)


def question(at: str, question_id: str = "q-1", **extra: Any) -> Row:
    """A question from the lead about the task. Questions carry no room."""
    row: Row = {
        "id": question_id,
        "org": ORG,
        "viewer": LEAD,
        "task": TASK,
        "at": at,
        "text": "Has anyone secured the buses?",
    }
    row.update(extra)
    return row


# --- datasets --------------------------------------------------------------

# The dataset builder takes ``task`` and ``agreement`` as keywords, which hide
# the row factories of the same name inside it.
_task_row, _agreement_row = task, agreement

_LISTS = {
    "staff": "staff",
    "riders": "documents",
    "quotes": "documents",
    "mails": "mail",
    "policies": "policy",
    "signoffs": "signoffs",
    "chats": "chat",
    "handoffs": "handoffs",
    "reminders": "reminders",
    "access": "access",
}


def _defaults() -> Dict[str, List[Row]]:
    return {
        "staff": [staff(person) for person in _PEOPLE],
        "riders": [],
        "quotes": [quote()],
        "mails": [letter()],
        "policies": [policy()],
        "signoffs": [],
        "chats": [],
        "handoffs": [],
        "reminders": [],
        "access": [access()],
    }


def tables(
    task: Optional[Mapping[str, Any]] = None,
    agreement: Optional[Mapping[str, Any]] = None,
    questions: Sequence[Row] = (),
    more: Optional[Mapping[str, Sequence[Row]]] = None,
    **lists: Sequence[Row],
) -> Dict[str, List[Row]]:
    """Return the rows of a one-room dataset, per table, plus ``questions``.

    ``task`` and ``agreement`` override fields of the one task and its signed
    source. Each of ``staff``, ``riders``, ``quotes``, ``mails``, ``policies``,
    ``signoffs``, ``chats``, ``handoffs``, ``reminders`` and ``access``
    replaces that default list outright. ``more`` appends rows to any table,
    which is how a test adds a second room or another organisation.
    """
    unknown = set(lists) - set(_LISTS)
    if unknown:
        raise TypeError(f"unknown dataset part: {sorted(unknown)}")
    parts = _defaults()
    parts.update({name: list(rows) for name, rows in lists.items()})
    built: Dict[str, List[Row]] = {table: [] for table in TABLES}
    built["tasks"].append(_task_row(**dict(task or {})))
    built["documents"].append(_agreement_row(**dict(agreement or {})))
    for name, table in _LISTS.items():
        built[table].extend(parts[name])
    for table, rows in (more or {}).items():
        built[table].extend(rows)
    built["questions"] = list(questions)
    return copy.deepcopy(built)


def write_tables(folder: Path, built: Mapping[str, Sequence[Row]]) -> Path:
    """Write one ``<table>.jsonl`` per entry of ``built`` into ``folder``."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for table, rows in built.items():
        with open(folder / f"{table}.jsonl", "w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return folder


def write_dataset(folder: Path, **overrides: Any) -> Path:
    """Write the dataset :func:`tables` describes into ``folder`` and return it."""
    return write_tables(folder, tables(**overrides))


def load(**overrides: Any) -> Engine:
    """Write a dataset to a temporary folder and load an engine from it."""
    with tempfile.TemporaryDirectory(prefix="chief-test-") as folder:
        return Engine.from_folder(write_dataset(Path(folder), **overrides))


def ask(engine: Engine, at: str, **fields: Any) -> Dict[str, Any]:
    """Answer the lead's question about the task at ``at`` on a loaded engine."""
    return engine.answer(question(at, **fields))


def served(engine: Engine, asked: Mapping[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Answer ``asked``; also say whether the answer came from the engine's memory.

    An answer worked out afresh always passes the access gate, so a request
    that never reaches it was served from what the engine remembered.
    """
    gate = rules.open_snapshot
    calls: List[Any] = []

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return gate(*args, **kwargs)

    with mock.patch.object(rules, "open_snapshot", counted):
        got = engine.answer(asked)
    return got, not calls


def recalled(engine: Engine, at: str, **fields: Any) -> Tuple[Dict[str, Any], bool]:
    """Ask like :func:`ask`; also say whether the answer came from memory."""
    return served(engine, question(at, **fields))


def answer(at: str, viewer: str = LEAD, **overrides: Any) -> Dict[str, Any]:
    """Build a dataset, load it from disk and answer one question at ``at``."""
    return ask(load(**overrides), at, viewer=viewer)


# --- the default answer ----------------------------------------------------

_EXPECTED: Mapping[str, Mapping[str, Any]] = {
    "agreement": {
        "source": AGREEMENT,
        "riders": [],
        "lot": LOT,
        "desk": DESK,
        "cutoff": CUTOFF,
        "original": 4800000,
        "current": 4800000,
    },
    "price": {
        "quote": QUOTE,
        "letter": LETTER,
        "annual": 5100000,
        "increase": 300000,
        "bps": 625,
        "year_one": 5200000,
    },
    "approval": {
        "instruction": None,
        "paused": False,
        "policy": POLICY,
        "vp": None,
        "finance": None,
        "over_limit": False,
        "cleared": False,
    },
    "followup": {
        "owner": OWNER,
        "handoff": None,
        "due": DUE,
        "state": "open",
        "receipt": None,
    },
    "next": {
        "action": "request_hold",
        "reminder": "create",
        "ring": RING,
        "ledger": None,
    },
}


def expected(group: str, **changes: Any) -> Dict[str, Any]:
    """The default dataset's answer for ``group`` before the promise is due.

    ``changes`` replaces individual fields, so a test spells out only what
    its variation is meant to move while still comparing the whole group.
    """
    unknown = set(changes) - set(_EXPECTED[group])
    if unknown:
        raise TypeError(f"{group} has no field {sorted(unknown)}")
    return dict(copy.deepcopy(dict(_EXPECTED[group])), **changes)


def expected_answer(**groups: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The whole default answer, with per-group field changes."""
    return {group: expected(group, **dict(groups.get(group, {}))) for group in GROUPS}


def each_table(built: Mapping[str, Sequence[Row]]) -> Iterator[Tuple[str, Row]]:
    """Yield ``(table, row)`` for every record row, questions excluded."""
    for table in TABLES:
        for row in built.get(table, ()):
            yield table, row
