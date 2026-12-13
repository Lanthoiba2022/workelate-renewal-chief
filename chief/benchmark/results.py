"""Result types of the benchmark, and the units they are expressed in.

Results are immutable named tuples rather than dataclasses: they cost a
fraction as much to define, and they turn into plain JSON with one helper.
"""

from __future__ import annotations

import sys
from typing import Any, Dict, NamedTuple, Optional, Sequence, Tuple

from chief.records import STAFF_TABLE, TABLES
from chief.store import DataError

__all__ = [
    "BASELINE",
    "ENTRY",
    "FULL_RERUN",
    "INCREMENTAL",
    "NOT_MEASURED",
    "PATH_LIMIT",
    "ROOM_TABLES",
    "TEXT_LIMIT",
    "ApproachResult",
    "BenchError",
    "CheckerResult",
    "DatasetResult",
    "Environment",
    "OutputGuard",
    "RecordRef",
    "Report",
    "SampleCost",
    "StaffCost",
    "TableCost",
    "Timing",
    "UpdateCost",
    "WarmCost",
    "maxrss_to_bytes",
    "median",
    "micro",
    "to_mib",
]

BASELINE, ENTRY = "baseline", "entry"
FULL_RERUN, INCREMENTAL = "full_rerun", "incremental"
NOT_MEASURED = "not measured"

# Every table whose records belong to a room; staff belong to an organisation.
ROOM_TABLES: Tuple[str, ...] = tuple(table for table in TABLES if table != STAFF_TABLE)

# Longest identifier, and longest path or message, that a report repeats.
TEXT_LIMIT = 80
PATH_LIMIT = 200

_MIB = 1024 * 1024


class BenchError(DataError):
    """A measurement that could not be taken, described in one line."""


class RecordRef(NamedTuple):
    """Where one record is filed: identifiers and instant, never content.

    A staff record belongs to no room and carries no instant; its ``room`` is
    empty and its ``at`` is zero.
    """

    table: str
    org: str
    room: str
    record_id: str
    at: int


def _plain(value: Any) -> Any:
    """Turn nested results into dictionaries and lists that serialise as JSON."""
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return {name: _plain(item) for name, item in zip(value._fields, value)}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {name: _plain(item) for name, item in value.items()}
    return value


def _to_dict(self: Any) -> Dict[str, Any]:
    """Return the result as plain dictionaries and lists."""
    return _plain(self)


class Environment(NamedTuple):
    """The machine and interpreter the figures were taken on."""

    label: str
    platform: str
    machine: str
    cpu_count: int
    memory_gib: Optional[float]
    python: str

    to_dict = _to_dict


class Timing(NamedTuple):
    """Wall time and peak memory of repeated cold runs of one command."""

    runs: int
    seconds_median: float
    seconds_min: float
    seconds_runs: Tuple[float, ...]
    peak_mib: Optional[float]

    to_dict = _to_dict


class CheckerResult(NamedTuple):
    """What the organisers' checker said about one output file."""

    measured: bool
    points: Optional[float]
    out_of: Optional[float]
    correct_groups: Optional[int]
    total_groups: Optional[int]
    passed: Optional[bool]
    note: str

    to_dict = _to_dict


class ApproachResult(NamedTuple):
    """One row of the results table.

    ``update_*`` describe the arrival of one room record; ``staff_update_*``
    the worst case, the arrival of one staff record.
    """

    approach: str
    label: str
    command: str
    total: Timing
    net_peak_mib: Optional[float]
    output_bytes: int
    update_method: str
    update_seconds: float
    update_questions: int
    update_records_reread: int
    staff_update_seconds: Optional[float]
    staff_update_questions: Optional[int]
    checker: CheckerResult

    to_dict = _to_dict


class OutputGuard(NamedTuple):
    """Whether the two approaches gave the same answer to every question."""

    identical: bool
    byte_identical: bool
    questions_compared: int
    differing_questions: Tuple[str, ...]

    to_dict = _to_dict


class UpdateCost(NamedTuple):
    """Cost of bringing every answer up to date after one chosen room record."""

    table: str
    record_id: str
    runs: int
    microseconds_median: float
    microseconds_min: float
    microseconds_runs: Tuple[float, ...]
    questions_reanswered: int
    questions_changed: int
    questions_total: int
    room_records: int
    dataset_records: int
    matches_full_load: bool

    to_dict = _to_dict


class StaffCost(NamedTuple):
    """Cost of one staff record arriving: the worst case for a single update.

    Staff resolve senders in every room, so the change moves every room of
    the organisation and every question of that organisation is re-answered.
    """

    org: str
    record_id: str
    runs: int
    microseconds_median: float
    microseconds_min: float
    microseconds_runs: Tuple[float, ...]
    questions_reanswered: int
    questions_changed: int
    questions_total: int
    org_rooms: int
    org_records: int
    dataset_records: int
    matches_full_load: bool

    to_dict = _to_dict


class TableCost(NamedTuple):
    """Sampled update cost for the records of one table."""

    table: str
    records: int
    microseconds_median: float
    questions_reanswered_median: float

    to_dict = _to_dict


class SampleCost(NamedTuple):
    """Update cost over a deterministic sample spread across the room tables."""

    records: int
    microseconds_median: float
    microseconds_max: float
    questions_reanswered_median: float
    questions_reanswered_max: int
    room_records_median: float
    matches_full_load: bool
    by_table: Tuple[TableCost, ...]

    to_dict = _to_dict


class WarmCost(NamedTuple):
    """In-process figures for the engine: first pass, then a memoised replay."""

    load_seconds: float
    answer_seconds: float
    replay_runs: int
    replay_microseconds_median: float
    replay_nanoseconds_per_question: float

    to_dict = _to_dict


class DatasetResult(NamedTuple):
    """Everything measured for one data folder.

    ``update_staff`` is ``None`` only when the folder holds no staff record
    that can be withheld; the reports then say it was not measured.
    """

    folder: str
    people: int
    records: int
    questions: int
    approaches: Tuple[ApproachResult, ...]
    outputs: OutputGuard
    update: UpdateCost
    update_staff: Optional[StaffCost]
    update_sample: SampleCost
    warm: WarmCost
    speedup_total: Optional[float]
    speedup_update: Optional[float]
    speedup_staff_update: Optional[float]

    to_dict = _to_dict

    @property
    def passed(self) -> bool:
        """Whether every correctness guard of this folder held."""
        staff = self.update_staff
        return (
            self.outputs.identical
            and self.update.matches_full_load
            and self.update_sample.matches_full_load
            and (staff is None or staff.matches_full_load)
        )


class Report(NamedTuple):
    """A complete benchmark: environment, method, floor and one result per folder."""

    environment: Environment
    runs: int
    method: Dict[str, str]
    interpreter_floor: Timing
    datasets: Tuple[DatasetResult, ...]
    guards_passed: bool

    to_dict = _to_dict


def maxrss_to_bytes(value: int, platform: Optional[str] = None) -> int:
    """Convert a ``ru_maxrss`` reading to bytes.

    macOS reports bytes; Linux and the BSDs report kibibytes.
    """
    name = sys.platform if platform is None else platform
    return int(value) if name == "darwin" else int(value) * 1024


def to_mib(size: int) -> float:
    """Express a byte count in mebibytes."""
    return size / _MIB


def median(values: Sequence[float]) -> float:
    """Middle value, or the mean of the two middle values."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def micro(nanoseconds: float) -> float:
    """Nanoseconds as microseconds, to the nanosecond."""
    return round(nanoseconds / 1000, 3)
