"""Streaming loader and in-memory indexes for one data folder.

Records are filed under their organisation and room in lists kept sorted by
instant. A question then bisects to its own moment instead of filtering whole
tables, and a rule can only reach rows of the organisation and room it was
handed.
"""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Hashable, Iterator, List, Mapping, Optional, Tuple

from chief.records import (
    PARSERS,
    STAFF_TABLE,
    TABLES,
    TASK_TABLE,
    DataError,
    Slot,
    Staff,
    Task,
)

__all__ = [
    "ADDED",
    "DUPLICATE",
    "REPLACED",
    "TABLES",
    "Change",
    "DataError",
    "Room",
    "Store",
    "Timeline",
    "read_jsonl",
]

ADDED, REPLACED, DUPLICATE = "added", "replaced", "duplicate"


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

        Never for a duplicate; otherwise from ``since`` onwards, or at every
        instant when the change carries no timestamp.
        """
        if self.status == DUPLICATE:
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
        """Remove a row previously added."""
        position = self._position(row)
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
    """Every index of one room of one organisation, plus its change counter."""

    __slots__ = ("version", "_lines")

    def __init__(self) -> None:
        self.version = 0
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

    __slots__ = ("version", "rooms", "tables", "emails")

    def __init__(self) -> None:
        self.version = 0
        self.rooms: Dict[str, Room] = {}
        self.tables: Dict[str, Dict[str, Any]] = {table: {} for table in TABLES}
        # Address -> lowest staff id holding it. Addresses are unique in
        # practice, so one id per address is kept rather than a list.
        self.emails: Dict[str, str] = {}


def read_jsonl(path: Path) -> Iterator[Tuple[int, Dict[str, Any]]]:
    """Yield ``(line number, object)`` for each non-blank line of a file.

    The file is streamed, never read whole. Any problem is raised as a
    :class:`DataError` naming the file and, where one applies, the line.
    """
    try:
        # Bytes, so that a badly encoded line is reported at its own number
        # instead of wherever a text decoder's read-ahead happened to stop.
        handle = path.open("rb")
    except OSError as error:
        raise DataError(f"cannot read {path}: {error.strerror or error}") from None
    with handle:
        for line_no, line in enumerate(handle, 1):
            if not line or line.isspace():
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError) as error:
                raise DataError(f"{path.name}:{line_no}: invalid JSON ({error})") from None
            if type(record) is not dict:
                raise DataError(f"{path.name}:{line_no}: expected a JSON object")
            yield line_no, record


class Store:
    """All records of a data folder, indexed by organisation and room.

    Records are identified by table, organisation and id. Keeping the
    organisation in the key means a record from one organisation can never
    replace, or be mistaken for, a record of another that reuses the id.
    """

    __slots__ = ("_orgs",)

    def __init__(self) -> None:
        self._orgs: Dict[str, _Org] = {}

    @classmethod
    def from_folder(cls, folder: Path) -> "Store":
        """Load every table of ``folder``, streaming each file once."""
        folder = Path(folder)
        if not folder.is_dir():
            raise DataError(f"data folder not found: {folder}")
        store = cls()
        for table in TABLES:
            store._load(folder / f"{table}.jsonl", table)
        return store

    def _load(self, path: Path, table: str) -> None:
        if not path.is_file():
            raise DataError(f"missing data file: {path}")
        parse = PARSERS[table]
        for line_no, record in read_jsonl(path):
            try:
                row = parse(record)
            except DataError as error:
                raise DataError(f"{path.name}:{line_no}: {error}") from None
            self._admit(table, row)

    def ingest(self, table: str, record: Mapping[str, Any]) -> Change:
        """Take in one record and say what it changed.

        A record whose table, organisation and id are already known is a
        ``duplicate`` when its content is the same once normalised, and then
        changes nothing. Normalised means reduced to the fields the engine
        keeps, so the same instant written with another offset, or a
        difference in a field no answer depends on, is the same content.
        With different content the record replaces the earlier copy.
        Malformed input raises :class:`DataError` and leaves the store as it
        was.
        """
        parse = PARSERS.get(table) if isinstance(table, str) else None
        if parse is None:
            raise DataError(f"unknown table: {table!r}")
        if not isinstance(record, Mapping):
            raise DataError(f"{table} record must be a JSON object")
        return self._admit(table, parse(record))

    def _admit(self, table: str, row: Any) -> Change:
        org = self._orgs.get(row.org)
        if org is None:
            org = self._orgs[row.org] = _Org()
        rows = org.tables[table]
        old = rows.get(row.id)
        if isinstance(row, Staff):
            return self._admit_staff(org, table, row, old)
        if old is not None:
            if old == row:
                return Change(DUPLICATE, table, row.id, row.org, row.room, row.at)
            org.rooms[old.room].unfile(old)
        rows[row.id] = row
        room = org.rooms.get(row.room)
        if room is None:
            room = org.rooms[row.room] = Room()
        room.file(row)
        room.version += 1
        if old is None:
            return Change(ADDED, table, row.id, row.org, row.room, row.at)
        moved = old.room != row.room
        if moved:
            org.rooms[old.room].version += 1
        return Change(
            REPLACED,
            table,
            row.id,
            row.org,
            None if moved else row.room,
            min(old.at, row.at),
        )

    @staticmethod
    def _admit_staff(org: _Org, table: str, row: Staff, old: Optional[Staff]) -> Change:
        if old is not None:
            if old == row:
                return Change(DUPLICATE, table, row.id, row.org, None, None)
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
        return Change(ADDED if old is None else REPLACED, table, row.id, row.org, None, None)

    def record(self, table: str, org: str, record_id: Optional[str]) -> Optional[Any]:
        """Return a record of ``org`` by table and id, or ``None``."""
        held = self._orgs.get(org)
        if held is None or record_id is None:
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
