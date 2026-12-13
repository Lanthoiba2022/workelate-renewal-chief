"""Typed records, and where each one is filed.

Every row of the dataset is reduced, as it is read, to a compact immutable
tuple. It keeps the fields the rules decide on and the short labels (names,
titles, subjects) a person needs in order to recognise a record; everything
else is dropped. Instants become integers, and document text is parsed here,
once, into priced lines and contract terms and then let go, so nothing
downstream touches raw input again. Unknown extra fields are ignored.
"""

from __future__ import annotations

from sys import intern
from types import MappingProxyType
from typing import Any, Callable, FrozenSet, Hashable, List, Mapping, NamedTuple, Optional, Tuple

from chief.terms import AgreementTerms, PricedLine, parse_agreement, parse_charges
from chief.timeutil import parse_instant

__all__ = [
    "ACCEPTED",
    "ACCEPTED_OF",
    "ACCESS_OF",
    "ACCESS_TABLE",
    "AGREEMENT",
    "AMENDMENT",
    "AMENDMENTS_OF",
    "CARRIERS_OF",
    "CHATS",
    "CHATS_BY",
    "CHAT_TABLE",
    "DELIVERED",
    "DELIVERED_TO",
    "DOCUMENTS",
    "DOCUMENT_TABLE",
    "HANDOFFS_OF",
    "HANDOFF_TABLE",
    "MAIL",
    "MAIL_TABLE",
    "PARSERS",
    "POLICIES",
    "POLICY_TABLE",
    "QUOTATION",
    "QUOTATIONS_OF",
    "REMINDERS_OF",
    "REMINDER_TABLE",
    "SIGNOFFS",
    "SIGNOFFS_BY",
    "SIGNOFF_TABLE",
    "STAFF_TABLE",
    "TABLES",
    "TASKS",
    "TASK_TABLE",
    "Access",
    "Chat",
    "DataError",
    "Document",
    "Handoff",
    "Mail",
    "Policy",
    "Reminder",
    "Signoff",
    "Slot",
    "Staff",
    "Task",
]

# Table names, as the data files and live records spell them.
ACCESS_TABLE = "access"
CHAT_TABLE = "chat"
DOCUMENT_TABLE = "documents"
HANDOFF_TABLE = "handoffs"
MAIL_TABLE = "mail"
POLICY_TABLE = "policy"
REMINDER_TABLE = "reminders"
SIGNOFF_TABLE = "signoffs"
STAFF_TABLE = "staff"
TASK_TABLE = "tasks"

TABLES = (
    ACCESS_TABLE,
    CHAT_TABLE,
    DOCUMENT_TABLE,
    HANDOFF_TABLE,
    MAIL_TABLE,
    POLICY_TABLE,
    REMINDER_TABLE,
    SIGNOFF_TABLE,
    STAFF_TABLE,
    TASK_TABLE,
)

# Vocabulary that decides where a row is filed.
AGREEMENT, AMENDMENT, QUOTATION = "agreement", "amendment", "quotation"
DELIVERED = "delivered"
ACCEPTED = "accepted"

# Names of the per-room indexes. The comment gives the key each one takes.
ACCESS_OF = "access"  # viewer
CHATS = "chat"  # None
CHATS_BY = "chat-by"  # (link, writer)
DOCUMENTS = "documents"  # None
AMENDMENTS_OF = "amendments-of"  # parent document
QUOTATIONS_OF = "quotations-of"  # parent document
HANDOFFS_OF = "handoffs-of"  # task
ACCEPTED_OF = "accepted-of"  # task; accepted handoffs only
MAIL = "mail"  # None
DELIVERED_TO = "delivered-to"  # recipient address
CARRIERS_OF = "carriers-of"  # attached document
POLICIES = "policy"  # None
REMINDERS_OF = "reminders-of"  # task
SIGNOFFS = "signoffs"  # None
SIGNOFFS_BY = "signoff-by"  # (quote, signer)
TASKS = "tasks"  # None

Slot = Tuple[str, Hashable]


class DataError(ValueError):
    """Input that cannot be used, described in one line for the operator."""


# --- field readers ---------------------------------------------------------
# Identifiers and vocabulary repeat across thousands of rows, so they are
# interned: one shared string each, and identity-fast dictionary lookups.


def _ident(record: Mapping[str, Any], field: str) -> str:
    value = record.get(field)
    if type(value) is not str or not value:
        raise DataError(f"field '{field}' must be a non-empty string")
    return intern(value)


def _opt_ident(record: Mapping[str, Any], field: str) -> Optional[str]:
    value = record.get(field)
    if value is None:
        return None
    if type(value) is not str:
        raise DataError(f"field '{field}' must be a string or null")
    return intern(value)


def _prose(record: Mapping[str, Any], field: str) -> str:
    value = record.get(field)
    if value is None:
        return ""
    if type(value) is not str:
        raise DataError(f"field '{field}' must be a string or null")
    return value


def _when(record: Mapping[str, Any], field: str) -> int:
    try:
        return parse_instant(record.get(field))
    except ValueError as error:
        raise DataError(f"field '{field}': {error}") from None


def _opt_when(record: Mapping[str, Any], field: str) -> Optional[int]:
    return None if record.get(field) is None else _when(record, field)


def _whole(record: Mapping[str, Any], field: str) -> int:
    value = record.get(field)
    if type(value) is int:
        return value
    # Limits written as 600.0 are still exact; anything else would need
    # floating-point money, which the rules never use.
    if type(value) is float and value.is_integer():
        return int(value)
    raise DataError(f"field '{field}' must be a whole number")


def _opt_whole(record: Mapping[str, Any], field: str) -> Optional[int]:
    return None if record.get(field) is None else _whole(record, field)


def _idents(record: Mapping[str, Any], field: str) -> Tuple[str, ...]:
    value = record.get(field)
    if value is None:
        return ()
    if type(value) is not list or any(type(item) is not str for item in value):
        raise DataError(f"field '{field}' must be a list of strings")
    # A repeated attachment is still one attachment.
    return tuple(dict.fromkeys(intern(item) for item in value))


# --- records ---------------------------------------------------------------


class Access(NamedTuple):
    """A grant or revocation of one viewer's access to a room."""

    id: str
    org: str
    room: str
    at: int
    viewer: str
    state: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Access":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "viewer"),
            _ident(record, "state"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((ACCESS_OF, self.viewer),)


class Chat(NamedTuple):
    """A chat message, linked to a task or to something else."""

    id: str
    org: str
    room: str
    at: int
    writer: str
    link: Optional[str]
    text: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Chat":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "writer"),
            _opt_ident(record, "link"),
            _prose(record, "text"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((CHATS, None), (CHATS_BY, (self.link, self.writer)))


class Document(NamedTuple):
    """One version of a contract, amendment or quotation.

    The text is parsed exactly once, here, into ``lines`` and ``terms``, and
    is not kept: no rule reads the prose again. ``terms`` is ``None`` for
    anything but a contract whose clauses could all be read.
    """

    id: str
    org: str
    room: str
    at: int
    kind: str
    status: str
    title: str
    parent: Optional[str]
    effective: Optional[int]
    series: Optional[str]
    revision: Optional[int]
    lot: Optional[str]
    access_ends: Optional[int]
    lines: Tuple[PricedLine, ...]
    terms: Optional[AgreementTerms]
    unreadable: FrozenSet[str] = frozenset()

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Document":
        """Build the record from one decoded JSON object."""
        kind = _ident(record, "kind")
        text = _prose(record, "text")
        lines, unreadable = parse_charges(text)
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            kind,
            _ident(record, "status"),
            intern(_prose(record, "title")),
            _opt_ident(record, "parent"),
            _opt_when(record, "effective"),
            _opt_ident(record, "series"),
            _opt_whole(record, "revision"),
            _opt_ident(record, "lot"),
            _opt_when(record, "access_ends"),
            lines,
            parse_agreement(text) if kind == AGREEMENT else None,
            unreadable,
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        if self.kind == AMENDMENT:
            return ((DOCUMENTS, None), (AMENDMENTS_OF, self.parent))
        if self.kind == QUOTATION:
            return ((DOCUMENTS, None), (QUOTATIONS_OF, self.parent))
        return ((DOCUMENTS, None),)


class Handoff(NamedTuple):
    """A proposed or accepted transfer of a task to another person."""

    id: str
    org: str
    room: str
    at: int
    task: str
    to: str
    status: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Handoff":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "task"),
            _ident(record, "to"),
            _ident(record, "status"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under.

        Accepted handoffs are filed a second time on their own, so finding
        the owner at some instant is one bisection, however many proposals
        the task has collected.
        """
        if self.status == ACCEPTED:
            return ((HANDOFFS_OF, self.task), (ACCEPTED_OF, self.task))
        return ((HANDOFFS_OF, self.task),)


class Mail(NamedTuple):
    """One email, with the delivery outcome the mail system recorded."""

    id: str
    org: str
    room: str
    at: int
    delivery: str
    sender: Optional[str]
    to: Optional[str]
    subject: str
    body: str
    files: Tuple[str, ...]

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Mail":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "delivery"),
            _opt_ident(record, "sender"),
            _opt_ident(record, "to"),
            intern(_prose(record, "subject")),
            _prose(record, "body"),
            _idents(record, "files"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        slots: List[Slot] = [(MAIL, None)]
        if self.delivery == DELIVERED and self.to is not None:
            slots.append((DELIVERED_TO, self.to))
        slots.extend((CARRIERS_OF, file) for file in self.files)
        return tuple(slots)


class Policy(NamedTuple):
    """Spending limits and the officers who may approve within a room."""

    id: str
    org: str
    room: str
    at: int
    vp: Optional[str]
    finance: Optional[str]
    max_bps: int
    year_one_limit: int
    note: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Policy":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _opt_ident(record, "vp"),
            _opt_ident(record, "finance"),
            _whole(record, "max_bps"),
            _whole(record, "year_one_limit"),
            intern(_prose(record, "note")),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((POLICIES, None),)


class Reminder(NamedTuple):
    """A row of the reminder ledger for a task."""

    id: str
    org: str
    room: str
    at: int
    task: str
    owner: str
    due: int
    status: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Reminder":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "task"),
            _ident(record, "owner"),
            _when(record, "due"),
            _ident(record, "status"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((REMINDERS_OF, self.task),)


class Signoff(NamedTuple):
    """One officer's decision on one quotation."""

    id: str
    org: str
    room: str
    at: int
    quote: str
    by: str
    decision: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Signoff":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _ident(record, "quote"),
            _ident(record, "by"),
            _ident(record, "decision"),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((SIGNOFFS, None), (SIGNOFFS_BY, (self.quote, self.by)))


class Staff(NamedTuple):
    """A member of an organisation. Staff belong to no room and no instant."""

    id: str
    org: str
    name: str
    email: Optional[str]

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Staff":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            intern(_prose(record, "name")),
            _opt_ident(record, "email"),
        )


class Task(NamedTuple):
    """A promise someone made, tied to a source document and a room."""

    id: str
    org: str
    room: str
    at: int
    source: Optional[str]
    owner: str
    due: int
    title: str
    summary: str

    @classmethod
    def parse(cls, record: Mapping[str, Any]) -> "Task":
        """Build the record from one decoded JSON object."""
        return cls(
            _ident(record, "id"),
            _ident(record, "org"),
            _ident(record, "room"),
            _when(record, "at"),
            _opt_ident(record, "source"),
            _ident(record, "owner"),
            _when(record, "due"),
            intern(_prose(record, "title")),
            intern(_prose(record, "summary")),
        )

    def slots(self) -> Tuple[Slot, ...]:
        """Return the room indexes this row is filed under."""
        return ((TASKS, None),)


PARSERS: Mapping[str, Callable[[Mapping[str, Any]], Any]] = MappingProxyType(
    {
        ACCESS_TABLE: Access.parse,
        CHAT_TABLE: Chat.parse,
        DOCUMENT_TABLE: Document.parse,
        HANDOFF_TABLE: Handoff.parse,
        MAIL_TABLE: Mail.parse,
        POLICY_TABLE: Policy.parse,
        REMINDER_TABLE: Reminder.parse,
        SIGNOFF_TABLE: Signoff.parse,
        STAFF_TABLE: Staff.parse,
        TASK_TABLE: Task.parse,
    }
)
