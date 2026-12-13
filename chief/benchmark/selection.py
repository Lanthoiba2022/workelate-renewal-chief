"""Choosing, by rule and never by file order, the records whose arrival is timed."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from chief.benchmark.results import ROOM_TABLES, BenchError, RecordRef
from chief.records import MAIL_TABLE, PARSERS, STAFF_TABLE, TASK_TABLE
from chief.store import DataError, read_jsonl

__all__ = [
    "SAMPLE_SIZE",
    "scan_records",
    "scan_staff",
    "select_sample",
    "select_staff_record",
    "select_update_record",
    "split_rounds",
]

SAMPLE_SIZE = 50


def _scan(folder: Path, table: str) -> List[RecordRef]:
    parse = PARSERS[table]
    path = Path(folder) / f"{table}.jsonl"
    refs: List[RecordRef] = []
    for line_no, record in read_jsonl(path):
        try:
            row = parse(record)
        except DataError as error:
            raise DataError(f"{path.name}:{line_no}: {error}") from None
        # Staff carry neither a room nor an instant.
        room, at = getattr(row, "room", ""), getattr(row, "at", 0)
        refs.append(RecordRef(table, row.org, room, row.id, at))
    return refs


def scan_records(folder: Path) -> List[RecordRef]:
    """List every room record of a folder, in table order then file order."""
    return [ref for table in ROOM_TABLES for ref in _scan(folder, table)]


def scan_staff(folder: Path) -> List[RecordRef]:
    """List every staff record of a folder, in file order."""
    return _scan(folder, STAFF_TABLE)


def _single_copies(refs: Sequence[RecordRef]) -> List[RecordRef]:
    """Keep the records that occur once in their file.

    Withholding a record that the folder also replays or replaces would not
    remove it, so such records cannot stand in for "one new record".
    """
    copies = Counter((ref.table, ref.org, ref.record_id) for ref in refs)
    return [ref for ref in refs if copies[(ref.table, ref.org, ref.record_id)] == 1]


def _newest(refs: Sequence[RecordRef]) -> RecordRef:
    return max(refs, key=lambda ref: (ref.at, ref.record_id, ref.table))


def select_update_record(
    refs: Sequence[RecordRef], questions: Sequence[Mapping[str, Any]]
) -> RecordRef:
    """Choose the one room record whose arrival is timed.

    It is the latest mail in the room of the task with the most questions.
    Ties go to the lower organisation and task, then to the higher record id,
    so the choice never depends on file order. A task whose room holds no mail
    is passed over; if no asked-about room holds mail, the latest record of
    any kind is taken instead.
    """
    asked = Counter((question["org"], question["task"]) for question in questions)
    rooms = {(ref.org, ref.record_id): ref.room for ref in refs if ref.table == TASK_TABLE}
    filed: Dict[Tuple[str, str], List[RecordRef]] = {}
    for ref in _single_copies(refs):
        filed.setdefault((ref.org, ref.room), []).append(ref)
    ranked = sorted(asked, key=lambda key: (-asked[key], key))
    for mail_only in (True, False):
        for org, task in ranked:
            found = [
                ref
                for ref in filed.get((org, rooms.get((org, task), "")), ())
                if ref.table == MAIL_TABLE or not mail_only
            ]
            if found:
                return _newest(found)
    raise BenchError("no room record belongs to a task that is asked about")


def select_staff_record(
    staff: Sequence[RecordRef], questions: Sequence[Mapping[str, Any]]
) -> Optional[RecordRef]:
    """Choose the staff record whose arrival is timed as the worst case.

    A staff change re-answers every question of its organisation, so the
    organisation with the most questions is taken (ties to the lower name).
    Within it, the person who views the most questions, so that the answers
    really change; ties, or nobody viewing, go to the lower id. ``None`` when
    no staff record of an asked-about organisation occurs exactly once.
    """
    per_org = Counter(question["org"] for question in questions)
    viewers = Counter((question["org"], question["viewer"]) for question in questions)
    usable = [ref for ref in _single_copies(staff) if per_org[ref.org]]
    if not usable:
        return None
    def rank(ref: RecordRef) -> Tuple[int, str, int, str]:
        return (-per_org[ref.org], ref.org, -viewers[(ref.org, ref.record_id)], ref.record_id)

    return min(usable, key=rank)


def select_sample(refs: Sequence[RecordRef], size: int = SAMPLE_SIZE) -> List[RecordRef]:
    """Draw about ``size`` records, the same number from every room table.

    Within a table the records are ordered by instant and taken at even
    spacing, so early and late records, and every kind of record, are all
    represented. The result does not depend on file order.
    """
    quota = max(1, -(-size // len(ROOM_TABLES)))
    usable = _single_copies(refs)
    sample: List[RecordRef] = []
    for table in ROOM_TABLES:
        rows = sorted(
            (ref for ref in usable if ref.table == table),
            key=lambda ref: (ref.at, ref.org, ref.record_id),
        )
        count = min(quota, len(rows))
        sample.extend(rows[(2 * step + 1) * len(rows) // (2 * count)] for step in range(count))
    return sample


def split_rounds(sample: Sequence[RecordRef]) -> List[List[RecordRef]]:
    """Split a sample so that no round holds two records of one room.

    With a single record withheld per room, the room is complete the moment
    that record is applied, and its answers can be checked against the full
    load at once rather than only after the whole round.
    """
    rounds: List[List[RecordRef]] = []
    taken: List[Set[Tuple[str, str]]] = []
    for ref in sample:
        room = (ref.org, ref.room)
        for batch, rooms in zip(rounds, taken):
            if room not in rooms:
                batch.append(ref)
                rooms.add(room)
                break
        else:
            rounds.append([ref])
            taken.append({room})
    return rounds
