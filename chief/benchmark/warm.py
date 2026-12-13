"""Measurements taken inside this process, on an engine that is already running.

Every timed update is checked: the answers it leaves behind must equal those
of a fresh full load of the same folder, question by question.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from time import perf_counter_ns
from typing import AbstractSet, Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from chief.benchmark.results import (
    ROOM_TABLES,
    BenchError,
    RecordRef,
    SampleCost,
    StaffCost,
    TableCost,
    UpdateCost,
    WarmCost,
    median,
    micro,
)
from chief.benchmark.selection import (
    scan_records,
    scan_staff,
    select_sample,
    select_staff_record,
    select_update_record,
    split_rounds,
)
from chief.engine import Engine, answer_line
from chief.records import TABLES
from chief.store import Store, read_jsonl

__all__ = [
    "DEFAULT_RUNS",
    "Loaded",
    "load",
    "measure_sample",
    "measure_staff",
    "measure_update",
    "measure_warm",
    "update_cost",
]

DEFAULT_RUNS = 5

Key = Tuple[str, str, str]


class Loaded(NamedTuple):
    """One folder fully loaded and answered: the reference for every check."""

    folder: Path
    engine: Engine
    expected: Dict[str, Any]
    refs: List[RecordRef]
    staff: List[RecordRef]
    room_sizes: Dict[Tuple[str, str], int]
    records: int
    load_ns: int
    answer_ns: int


def load(folder: Path) -> Loaded:
    """Load and answer a folder in full, timing the two halves."""
    folder = Path(folder).resolve()
    start = perf_counter_ns()
    engine = Engine.from_folder(folder)
    loaded = perf_counter_ns()
    expected = dict(engine.answer_all())
    answered = perf_counter_ns()
    refs = scan_records(folder)
    sizes = Counter((ref.org, ref.room) for ref in refs)
    records = sum(engine.store.counts().values())
    return Loaded(
        folder,
        engine,
        expected,
        refs,
        scan_staff(folder),
        dict(sizes),
        records,
        loaded - start,
        answered - loaded,
    )


def _key(table: str, record: Mapping[str, Any]) -> Optional[Key]:
    org, record_id = record.get("org"), record.get("id")
    if type(org) is str and type(record_id) is str:
        return (table, org, record_id)
    return None


def _load_without(
    loaded: Loaded, withheld: AbstractSet[Key]
) -> Tuple[Engine, Dict[Key, Dict[str, Any]]]:
    """Load the folder minus some records; return the engine and those records."""
    store = Store()
    held: Dict[Key, Dict[str, Any]] = {}
    for table in TABLES:
        for _, record in read_jsonl(loaded.folder / f"{table}.jsonl"):
            key = _key(table, record)
            if key is not None and key in withheld:
                held[key] = record
            else:
                store.ingest(table, record)
    return Engine(store, loaded.engine.questions), held


def _timed_update(
    engine: Engine, table: str, record: Mapping[str, Any]
) -> Tuple[int, List[Tuple[str, Any]]]:
    """Apply one record and bring every affected answer up to date, timed."""
    start = perf_counter_ns()
    change = engine.apply(table, record)
    answers = [(question["id"], engine.answer(question)) for question in engine.affected(change)]
    # Rendering is timed too: an update is not finished until its lines exist.
    rendered = "".join(answer_line(question_id, groups) for question_id, groups in answers)
    elapsed = perf_counter_ns() - start
    del rendered
    return elapsed, answers


class _Step(NamedTuple):
    """One measured update, with what it touched and whether it checked out."""

    ref: RecordRef
    nanoseconds: int
    reanswered: int
    changed: int
    verified: bool


def _apply_round(loaded: Loaded, batch: Sequence[RecordRef]) -> List[_Step]:
    """Withhold a round's records, then apply them one at a time, timed."""
    keys = {(ref.table, ref.org, ref.record_id): ref for ref in batch}
    engine, held = _load_without(loaded, keys.keys())
    if len(held) != len(keys):
        raise BenchError("the data folder changed while it was being measured")
    current = dict(engine.answer_all())
    steps: List[_Step] = []
    for key, ref in keys.items():
        elapsed, answers = _timed_update(engine, ref.table, held[key])
        changed = sum(1 for question_id, groups in answers if current[question_id] != groups)
        current.update(answers)
        fresh = all(loaded.expected[question_id] == groups for question_id, groups in answers)
        steps.append(_Step(ref, elapsed, len(answers), changed, fresh))
    # Only the affected answers were refreshed above, so comparing the whole
    # set also proves that no unaffected answer needed refreshing.
    complete = current == loaded.expected
    return [step._replace(verified=step.verified and complete) for step in steps]


def _repeat(loaded: Loaded, ref: RecordRef, runs: int) -> List[_Step]:
    """Time the arrival of one record, once per run on a fresh load."""
    if runs < 1:
        raise BenchError("at least one run is needed")
    return [_apply_round(loaded, [ref])[0] for _ in range(runs)]


def _times(steps: Sequence[_Step]) -> Dict[str, Any]:
    """The timing fields shared by every single-record cost."""
    times = [step.nanoseconds for step in steps]
    return {
        "runs": len(steps),
        "microseconds_median": micro(median(times)),
        "microseconds_min": micro(min(times)),
        "microseconds_runs": tuple(micro(time) for time in times),
        "questions_reanswered": steps[0].reanswered,
        "questions_changed": steps[0].changed,
        "matches_full_load": all(step.verified for step in steps),
    }


def measure_update(folder: Path, runs: int = DEFAULT_RUNS) -> UpdateCost:
    """Measure, in this process, what one arriving room record costs the engine.

    The record is the one :func:`select_update_record` picks. Each run loads
    the folder without it, answers everything, then times taking the record
    in and re-answering the questions it affects.
    """
    if runs < 1:
        raise BenchError("at least one run is needed")
    return update_cost(load(folder), runs)


def update_cost(loaded: Loaded, runs: int) -> UpdateCost:
    """Time the arrival of the chosen room record on an already loaded folder."""
    ref = select_update_record(loaded.refs, loaded.engine.questions)
    return UpdateCost(
        table=ref.table,
        record_id=ref.record_id,
        questions_total=len(loaded.engine.questions),
        room_records=loaded.room_sizes[(ref.org, ref.room)],
        dataset_records=loaded.records,
        **_times(_repeat(loaded, ref, runs)),
    )


def measure_staff(loaded: Loaded, runs: int) -> Optional[StaffCost]:
    """Time the arrival of one staff record: every room of its organisation moves.

    ``None`` when the folder holds no staff record that can be withheld.
    """
    ref = select_staff_record(loaded.staff, loaded.engine.questions)
    if ref is None:
        return None
    rooms = [room for org, room in loaded.room_sizes if org == ref.org]
    return StaffCost(
        org=ref.org,
        record_id=ref.record_id,
        questions_total=len(loaded.engine.questions),
        org_rooms=len(rooms),
        org_records=sum(loaded.room_sizes[(ref.org, room)] for room in rooms),
        dataset_records=loaded.records,
        **_times(_repeat(loaded, ref, runs)),
    )


def _table_costs(steps: Sequence[_Step]) -> Tuple[TableCost, ...]:
    costs = []
    for table in ROOM_TABLES:
        own = [step for step in steps if step.ref.table == table]
        if own:
            costs.append(
                TableCost(
                    table=table,
                    records=len(own),
                    microseconds_median=micro(median([step.nanoseconds for step in own])),
                    questions_reanswered_median=median([step.reanswered for step in own]),
                )
            )
    return tuple(costs)


def measure_sample(loaded: Loaded) -> SampleCost:
    """Time the arrival of each sampled room record, a round of rooms at a time."""
    steps = [
        step
        for batch in split_rounds(select_sample(loaded.refs))
        for step in _apply_round(loaded, batch)
    ]
    if not steps:
        raise BenchError("the data folder holds no room record to sample")
    sizes = [loaded.room_sizes[(step.ref.org, step.ref.room)] for step in steps]
    return SampleCost(
        records=len(steps),
        microseconds_median=micro(median([step.nanoseconds for step in steps])),
        microseconds_max=micro(max(step.nanoseconds for step in steps)),
        questions_reanswered_median=median([step.reanswered for step in steps]),
        questions_reanswered_max=max(step.reanswered for step in steps),
        room_records_median=median(sizes),
        matches_full_load=all(step.verified for step in steps),
        by_table=_table_costs(steps),
    )


def measure_warm(loaded: Loaded, runs: int) -> WarmCost:
    """Time answering every question again on the engine that already has."""
    engine, questions = loaded.engine, loaded.engine.questions
    times: List[int] = []
    for _ in range(runs):
        start = perf_counter_ns()
        for question in questions:
            engine.answer(question)
        times.append(perf_counter_ns() - start)
    replay = median(times)
    return WarmCost(
        load_seconds=round(loaded.load_ns / 1e9, 6),
        answer_seconds=round(loaded.answer_ns / 1e9, 6),
        replay_runs=runs,
        replay_microseconds_median=micro(replay),
        replay_nanoseconds_per_question=round(replay / max(1, len(questions)), 1),
    )
