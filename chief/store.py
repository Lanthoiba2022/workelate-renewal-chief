"""Loader and in-memory indexes for one data folder.

Records are filed under their organisation and room in lists kept sorted by
instant. A question then bisects to its own moment instead of filtering whole
tables, and a rule can only reach rows of the organisation and room it was
handed.

A folder is loaded leniently by default: a row that cannot be read is skipped
and counted in a :class:`LoadReport`, because one organisation's broken row
must not cost every other organisation its answers. Skipping never widens
access, though. An unreadable access row closes the room to its viewer, and an
unreadable task row makes its questions unanswerable (see
:meth:`Store._quarantine`). ``strict=True`` restores stopping at the first
unreadable row.

When two versions of one record disagree, the one recorded later wins, and on
the same instant the one whose content sorts higher (:func:`canonical`), so
every delivery order ends in the same state.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from sys import intern
from typing import Any, Dict, Hashable, Iterator, List, Mapping, Optional, Set, Tuple

from chief.records import (
    ACCESS_TABLE,
    DOCUMENT_TABLE,
    PARSERS,
    STAFF_TABLE,
    TABLES,
    TASK_TABLE,
    Access,
    DataError,
    Document,
    Slot,
    Staff,
    Task,
)
from chief.timeutil import parse_instant

__all__ = [
    "ADDED",
    "DUPLICATE",
    "REPLACED",
    "SUPERSEDED",
    "TABLES",
    "UNCHANGED",
    "UNREADABLE",
    "Change",
    "DataError",
    "LoadReport",
    "Room",
    "Store",
    "Timeline",
    "canonical",
    "read_jsonl",
    "text_digest",
]

ADDED, REPLACED, DUPLICATE = "added", "replaced", "duplicate"
# A version that lost to the one already held: it is kept nowhere and moves nothing.
SUPERSEDED = "superseded"
UNCHANGED = frozenset((DUPLICATE, SUPERSEDED))

# State of the stand-in access entry an unreadable access row leaves behind.
# It is not a grant, so it closes the room to that viewer like a revocation.
UNREADABLE = "unreadable"

# Only ASCII whitespace makes a line blank, as it did when lines were bytes.
_BLANK = " \t\r\n\x0b\x0c"
_BOM = "\ufeff"
# One decoder for every line, rather than the per-call setup of ``json.loads``.
_decode = json.JSONDecoder().decode

# A report keeps the first few problems in full and counts the rest; each note
# is cut short because it may quote record content.
_NOTES_KEPT = 20
_NOTE_LIMIT = 200

# A document keeps parsed lines, not its text, so a digest of the text stands
# in for it when two versions are ranked. These fields precede the parsed ones.
_DOCUMENT_PLAIN_FIELDS = Document._fields.index("lines")


def _printable(text: str) -> str:
    """``text`` on one line, without control characters, cut to ``_NOTE_LIMIT``."""
    flat = "".join(char if char.isprintable() else " " for char in text)
    flat = " ".join(flat.split())
    if len(flat) > _NOTE_LIMIT:
        flat = flat[:_NOTE_LIMIT] + "..."
    return flat


class LoadReport:
    """Rows a lenient load could not use: how many, and the first few, by file and line."""

    __slots__ = ("count", "notes")

    def __init__(self) -> None:
        self.count = 0
        self.notes: List[str] = []

    def add(self, where: str, reason: str) -> None:
        """Count one unreadable row; keep its description while there is room."""
        self.count += 1
        if len(self.notes) < _NOTES_KEPT:
            self.notes.append(_printable(f"{where}: {reason}"))

    def summary(self) -> Optional[str]:
        """One line for the operator, or ``None`` when every row was read."""
        if not self.count:
            return None
        noun = "row" if self.count == 1 else "rows"
        return f"skipped {self.count} unreadable {noun}; first: {self.notes[0]}"


def text_digest(text: Optional[str]) -> str:
    """A fixed-size stand-in for a document's text when versions are ranked."""
    # Lone surrogates can arrive through JSON escapes; they must still hash.
    return hashlib.sha256((text or "").encode("utf-8", "surrogatepass")).hexdigest()


def canonical(row: Any, digest: Optional[str] = None) -> str:
    """A stable text form of a record's content, used to rank two versions.

    It is the record's values in field order, with a document's parsed lines
    and terms replaced by ``digest``, the digest of its text. Plain strings,
    integers and ``None`` print the same way on every run and interpreter,
    unlike the sets a record may hold.
    """
    if isinstance(row, Document):
        return repr(tuple(row[:_DOCUMENT_PLAIN_FIELDS]) + (digest,))
    return repr(tuple(row))


@dataclass(frozen=True)
class Change:
    """Outcome of ingesting one record.

    ``room`` is ``None`` when the change is not confined to a single room: a
    staff record, or a record that moved between rooms. ``since`` is the
    earliest instant from which an answer may differ; ``None`` means every
    instant, which is the case for staff because they carry no timestamp.

    Because either field may be ``None``, callers should not compare them
    directly: ask :meth:`applies_at` about an instant and
    ``Engine.affected`` about the loaded questions.
    """

    status: str
    table: str
    record_id: str
    org: str
    room: Optional[str]
    since: Optional[int]

    def applies_at(self, instant: int) -> bool:
        """Whether an answer asked at ``instant`` may differ after this change.

        Never for a duplicate or a superseded version; otherwise from
        ``since`` onwards, or at every instant when the change carries no
        timestamp.
        """
        if self.status in UNCHANGED:
            return False
        return self.since is None or instant >= self.since


class Timeline:
    """Rows ordered by (instant, id), with the instants kept alongside.

    The parallel list of instants lets a question bisect straight to its own
    moment. Breaking ties on the id makes the order, and therefore every
    "latest" or "first" choice, independent of the order records arrived in.
    """

    __slots__ = ("ats", "rows")

    def __init__(self) -> None:
        self.ats: List[int] = []
        self.rows: List[Any] = []

    def __len__(self) -> int:
        return len(self.rows)

    def _position(self, row: Any) -> int:
        """Where ``row`` sits, or belongs: after earlier instants and lower ids."""
        low = bisect_left(self.ats, row.at)
        high = bisect_right(self.ats, row.at, low)
        # Bisect by hand among rows sharing the instant; a burst of records
        # stamped alike must not turn every insertion into a linear walk.
        while low < high:
            middle = (low + high) // 2
            if self.rows[middle].id < row.id:
                low = middle + 1
            else:
                high = middle
        return low

    def add(self, row: Any) -> None:
        """Insert ``row`` at its sorted position."""
        position = self._position(row)
        self.ats.insert(position, row.at)
        self.rows.insert(position, row)

    def remove(self, row: Any) -> None:
        """Remove a row previously added: that row, not a namesake.

        A stand-in access entry may share its instant and id with a real one,
        so the row itself is looked for among rows that sort alike.
        """
        position = self._position(row)
        while self.rows[position] != row:
            position += 1
        del self.ats[position]
        del self.rows[position]

    def visible(self, now: int) -> List[Any]:
        """Rows recorded at or before ``now``, oldest first."""
        return self.rows[: bisect_right(self.ats, now)]

    def between(self, after: Optional[int], until: int) -> List[Any]:
        """Rows recorded after ``after`` (from the start when ``None``) and by ``until``."""
        low = 0 if after is None else bisect_right(self.ats, after)
        return self.rows[low : bisect_right(self.ats, until, low)]

    def latest(self, now: int) -> Optional[Any]:
        """The most recent row recorded at or before ``now``."""
        count = bisect_right(self.ats, now)
        return self.rows[count - 1] if count else None

    def latest_tied(self, now: int) -> List[Any]:
        """Every row sharing the most recent instant at or before ``now``."""
        count = bisect_right(self.ats, now)
        if not count:
            return []
        return self.rows[bisect_left(self.ats, self.ats[count - 1], 0, count) : count]


class Room:
    """Every index of one room of one organisation, plus its change counter.

    ``denied`` holds viewers refused at every instant, because an access row
    for them could not be placed in time.
    """

    __slots__ = ("version", "denied", "_lines")

    def __init__(self) -> None:
        self.version = 0
        self.denied: Set[str] = set()
        self._lines: Dict[Slot, Timeline] = {}

    def timeline(self, index: str, key: Hashable = None) -> Optional[Timeline]:
        """Return the timeline filed under ``index`` and ``key``, if any."""
        return self._lines.get((index, key))

    def timelines(self, index: str) -> List[Timeline]:
        """Return every timeline filed under ``index``, whatever its key."""
        return [line for (name, _), line in self._lines.items() if name == index]

    def file(self, row: Any) -> None:
        """File ``row`` under each of its index slots."""
        for slot in row.slots():
            line = self._lines.get(slot)
            if line is None:
                line = self._lines[slot] = Timeline()
            line.add(row)

    def unfile(self, row: Any) -> None:
        """Take a previously filed ``row`` out of every index."""
        for slot in row.slots():
            line = self._lines[slot]
            line.remove(row)
            if not line:
                del self._lines[slot]


class _Org:
    """Everything one organisation holds. Nothing is shared between two."""

    __slots__ = ("version", "rooms", "tables", "emails", "digests", "unreadable_tasks")

    def __init__(self) -> None:
        self.version = 0
        self.rooms: Dict[str, Room] = {}
        self.tables: Dict[str, Dict[str, Any]] = {table: {} for table in TABLES}
        # Address -> lowest staff id holding it. Addresses are unique in
        # practice, so one id per address is kept rather than a list.
        self.emails: Dict[str, str] = {}
        # Document id -> digest of the held version's text, for ranking.
        self.digests: Dict[str, str] = {}
        # Tasks with a row that could not be read: their questions go unanswered.
        self.unreadable_tasks: Set[str] = set()


def _decode_line(line: str) -> Any:
    try:
        return _decode(line)
    except ValueError:
        # A byte-order mark is tolerated at the start of a line, as before.
        if line.startswith(_BOM):
            return _decode(line[1:])
        raise


def read_jsonl(
    path: Path, report: Optional[LoadReport] = None
) -> Iterator[Tuple[int, Dict[str, Any]]]:
    """Yield ``(line number, object)`` for each non-blank line of a file.

    The file is decoded as UTF-8 once, as a whole; a file that is not UTF-8 is
    refused outright, at the line holding the first bad byte. A line that is
    not a JSON object raises a :class:`DataError` naming the file and line,
    or, when a ``report`` is given, is counted there and skipped.
    """
    try:
        data = path.read_bytes()
    except OSError as error:
        raise DataError(f"cannot read {path}: {error.strerror or error}") from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        line_no = data.count(b"\n", 0, error.start) + 1
        raise DataError(f"{path.name}:{line_no}: not valid UTF-8") from None
    del data
    for line_no, line in enumerate(text.split("\n"), 1):
        if not line.strip(_BLANK):
            continue
        try:
            record = _decode_line(line)
        except (ValueError, RecursionError) as error:
            problem = f"invalid JSON ({error})"
        else:
            if type(record) is dict:
                yield line_no, record
                continue
            problem = "expected a JSON object"
        if report is None:
            raise DataError(f"{path.name}:{line_no}: {problem}")
        report.add(f"{path.name}:{line_no}", problem)


class Store:
    """All records of a data folder, indexed by organisation and room.

    Records are identified by table, organisation and id. Keeping the
    organisation in the key means a record from one organisation can never
    replace, or be mistaken for, a record of another that reuses the id.
    """

    __slots__ = ("_orgs", "report")

    def __init__(self) -> None:
        self._orgs: Dict[str, _Org] = {}
        # Rows a folder load skipped; empty for a store fed only by ``ingest``.
        self.report = LoadReport()

    @classmethod
    def from_folder(cls, folder: Path, strict: bool = False) -> "Store":
        """Load every table of ``folder``.

        A missing folder or table file, or a file that is not UTF-8, is a
        :class:`DataError`. So is any unreadable row when ``strict``;
        otherwise such a row is skipped and counted in ``report``.
        """
        folder = Path(folder)
        if not folder.is_dir():
            raise DataError(f"data folder not found: {folder}")
        store = cls()
        for table in TABLES:
            store._load(folder / f"{table}.jsonl", table, strict)
        return store

    def _load(self, path: Path, table: str, strict: bool) -> None:
        if not path.is_file():
            raise DataError(f"missing data file: {path}")
        parse = PARSERS[table]
        admit = self._admit
        report = None if strict else self.report
        documents = table == DOCUMENT_TABLE
        for line_no, record in read_jsonl(path, report):
            try:
                row = parse(record)
            except DataError as error:
                if report is None:
                    raise DataError(f"{path.name}:{line_no}: {error}") from None
                report.add(f"{path.name}:{line_no}", str(error))
                self._quarantine(table, record)
                continue
            # The bulk load wants no account of each row, so no Change is built.
            admit(table, row, text_digest(record.get("text")) if documents else None)

    def _quarantine(self, table: str, record: Mapping[str, Any]) -> None:
        """Make sure a skipped row cannot widen what any question may see.

        An unreadable access row may have been a revocation. When its
        organisation, room and viewer can be read, the viewer is refused in
        that room from the row's instant until a later readable entry says
        otherwise, exactly as a revocation would be; if the instant cannot be
        read either, the viewer is refused there at every instant. An
        unreadable task row may have been the task's only true version, so
        every question about that task goes unanswered.
        """
        if table == ACCESS_TABLE:
            org, room_id, viewer = (record.get(field) for field in ("org", "room", "viewer"))
            if not all(type(value) is str and value for value in (org, room_id, viewer)):
                return
            held = self._org(org)
            room = held.rooms.get(room_id)
            if room is None:
                room = held.rooms[room_id] = Room()
            try:
                at: Optional[int] = parse_instant(record.get("at"))
            except ValueError:
                at = None
            if at is None:
                room.denied.add(intern(viewer))
            else:
                # Filed in the room only: it is no record and nothing cites it.
                row_id = record.get("id")
                stand_in = Access(
                    intern(row_id) if type(row_id) is str else "",
                    intern(org),
                    intern(room_id),
                    at,
                    intern(viewer),
                    UNREADABLE,
                )
                room.file(stand_in)
            room.version += 1
        elif table == TASK_TABLE:
            org, task_id = record.get("org"), record.get("id")
            if type(org) is str and org and type(task_id) is str and task_id:
                held = self._org(org)
                held.unreadable_tasks.add(intern(task_id))
                held.version += 1

    def _org(self, org: str) -> _Org:
        held = self._orgs.get(org)
        if held is None:
            held = self._orgs[intern(org)] = _Org()
        return held

    def ingest(self, table: str, record: Mapping[str, Any]) -> Change:
        """Take in one record and say what it changed.

        A record whose table, organisation and id are already known is a
        ``duplicate`` when its content is the same once normalised, and then
        changes nothing. Normalised means reduced to the fields the engine
        keeps, so the same instant written with another offset, or a
        difference in a field no answer depends on, is the same content; a
        document's text must match too, since only it fixes the ranking below.

        Otherwise the two versions are ranked and only the winner is kept:
        the one recorded later, or on the same instant the one whose
        :func:`canonical` form sorts higher. Staff carry no instant, so their
        content alone decides. A winning newcomer is ``replaced``; a losing
        one is ``superseded`` and, like a duplicate, changes nothing. Arrival
        order therefore never decides which version counts.

        Malformed input raises :class:`DataError` and leaves the store as it
        was.
        """
        parse = PARSERS.get(table) if isinstance(table, str) else None
        if parse is None:
            raise DataError(f"unknown table: {table!r}")
        if not isinstance(record, Mapping):
            raise DataError(f"{table} record must be a JSON object")
        row = parse(record)
        digest = text_digest(record.get("text")) if table == DOCUMENT_TABLE else None
        held = self._orgs.get(row.org)
        old = None if held is None else held.tables[table].get(row.id)
        status = self._admit(table, row, digest)
        if isinstance(row, Staff):
            return Change(status, table, row.id, row.org, None, None)
        if status != REPLACED:
            return Change(status, table, row.id, row.org, row.room, row.at)
        moved = old.room != row.room
        return Change(
            REPLACED, table, row.id, row.org, None if moved else row.room, min(old.at, row.at)
        )

    def _admit(self, table: str, row: Any, digest: Optional[str] = None) -> str:
        """File ``row`` unless the version held outranks it; return the status."""
        org = self._orgs.get(row.org)
        if org is None:
            org = self._orgs[row.org] = _Org()
        rows = org.tables[table]
        old = rows.get(row.id)
        if isinstance(row, Staff):
            return self._admit_staff(org, table, row, old)
        if old is not None:
            held_digest = org.digests.get(row.id) if digest is not None else None
            if old == row and held_digest == digest:
                return DUPLICATE
            if (row.at, canonical(row, digest)) < (old.at, canonical(old, held_digest)):
                return SUPERSEDED
            org.rooms[old.room].unfile(old)
            if old.room != row.room:
                org.rooms[old.room].version += 1
        rows[row.id] = row
        if digest is not None:
            org.digests[row.id] = digest
        room = org.rooms.get(row.room)
        if room is None:
            room = org.rooms[row.room] = Room()
        room.file(row)
        room.version += 1
        return ADDED if old is None else REPLACED

    @staticmethod
    def _admit_staff(org: _Org, table: str, row: Staff, old: Optional[Staff]) -> str:
        if old is not None:
            if old == row:
                return DUPLICATE
            if canonical(row) < canonical(old):
                return SUPERSEDED
            if old.email is not None and org.emails.get(old.email) == old.id:
                # Rare: hand the address to whoever else holds it, if anyone.
                others = [
                    person.id
                    for person in org.tables[table].values()
                    if person.email == old.email and person.id != old.id
                ]
                if others:
                    org.emails[old.email] = min(others)
                else:
                    del org.emails[old.email]
        org.tables[table][row.id] = row
        if row.email is not None:
            holder = org.emails.get(row.email)
            if holder is None or row.id < holder:
                org.emails[row.email] = row.id
        # Staff resolve senders in every room, so the whole organisation moves.
        org.version += 1
        return ADDED if old is None else REPLACED

    def record(self, table: str, org: str, record_id: Optional[str]) -> Optional[Any]:
        """Return a record of ``org`` by table and id, or ``None``.

        A task with an unreadable row is withheld, as if it were unknown.
        """
        held = self._orgs.get(org)
        if held is None or record_id is None:
            return None
        if table == TASK_TABLE and record_id in held.unreadable_tasks:
            return None
        return held.tables[table].get(record_id)

    def task(self, org: str, task_id: str) -> Optional[Task]:
        """Return a task of ``org`` by id."""
        return self.record(TASK_TABLE, org, task_id)

    def staff(self, org: str, staff_id: str) -> Optional[Staff]:
        """Return a staff member of ``org`` by id."""
        return self.record(STAFF_TABLE, org, staff_id)

    def staff_by_email(self, org: str, email: str) -> Optional[Staff]:
        """Return the staff member of ``org`` who has this exact address.

        Should several share an address, the lowest id is returned so the
        result never depends on the order records arrived in.
        """
        held = self._orgs.get(org)
        if held is None:
            return None
        return held.tables[STAFF_TABLE].get(held.emails.get(email))

    def room(self, org: str, room: str) -> Optional[Room]:
        """Return the indexes of one room of ``org``, if it holds anything."""
        held = self._orgs.get(org)
        return held.rooms.get(room) if held is not None else None

    def version(self, org: str, room: str) -> int:
        """Return a counter that grows with every change that can affect a room.

        It moves on every non-duplicate change to the room itself and on every
        organisation-wide change, so an answer computed at one version stays
        valid for exactly as long as the version does.
        """
        held = self._orgs.get(org)
        if held is None:
            return 0
        found = held.rooms.get(room)
        return held.version + (found.version if found is not None else 0)

    def counts(self) -> Dict[str, int]:
        """Return the number of records held per table, across organisations."""
        return {
            table: sum(len(org.tables[table]) for org in self._orgs.values())
            for table in TABLES
        }

    def orgs(self) -> List[str]:
        """Return the organisation codes seen, sorted."""
        return sorted(self._orgs)

    def room_count(self) -> int:
        """Return the number of (organisation, room) pairs holding records."""
        return sum(len(org.rooms) for org in self._orgs.values())
