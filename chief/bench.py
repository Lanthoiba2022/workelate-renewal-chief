"""Benchmark harness: the indexed engine measured against the unindexed baseline.

Each approach answers the same questions of the same folder in a fresh child
process that writes its complete output to a file, so the figures cover
interpreter start, input loading, answering and output. Peak memory is the
child's own resident-set high-water mark as the operating system reports it
when the child is reaped. The cost of one update is measured on a warm engine
and checked against a fresh full load, and the two approaches' outputs are
compared question by question before any figure is trusted.

The report carries identifiers and counts only, never the content of a
record. Nothing here writes to the data folder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter_ns
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from chief.engine import Engine
from chief.records import MAIL_TABLE, PARSERS, STAFF_TABLE, TABLES, TASK_TABLE
from chief.store import DataError, Store, read_jsonl

# The modules a measurement needs to spawn and describe processes (subprocess,
# tempfile, threading, platform) are imported inside the functions that use
# them: the command line imports this module for every subcommand, and a plain
# ``run`` should not pay their start-up cost.

__all__ = [
    "BASELINE",
    "ENTRY",
    "ROOM_TABLES",
    "ApproachResult",
    "BenchError",
    "CheckerResult",
    "DatasetResult",
    "Environment",
    "OutputGuard",
    "RecordRef",
    "Report",
    "SampleCost",
    "TableCost",
    "Timing",
    "UpdateCost",
    "WarmCost",
    "add_parser",
    "describe_environment",
    "grade",
    "maxrss_to_bytes",
    "measure_folder",
    "measure_update",
    "render_markdown",
    "render_text",
    "run_benchmark",
    "scan_records",
    "select_sample",
    "select_update_record",
    "to_mib",
]

BASELINE, ENTRY = "baseline", "entry"
FULL_RERUN, INCREMENTAL = "full_rerun", "incremental"

# Every table whose records belong to a room; staff belong to an organisation.
ROOM_TABLES: Tuple[str, ...] = tuple(table for table in TABLES if table != STAFF_TABLE)

DEFAULT_RUNS = 5
SAMPLE_SIZE = 50

EXIT_OK, EXIT_FAILURE = 0, 1

# name, label in the results table, interpreter arguments before the folder.
_APPROACHES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    (BASELINE, "Baseline", ("-m", "chief.baseline")),
    (ENTRY, "Entry", ("-m", "chief", "run")),
)
_FLOOR_ARGUMENTS: Tuple[str, ...] = ("-c", "pass")

# Children are started from the folder that holds the package, so that ``-m``
# finds it whatever directory the benchmark itself was started from.
_ROOT = Path(__file__).resolve().parent.parent

_CHILD_TIMEOUT_SECONDS = 900.0
_CHECKER_TIMEOUT_SECONDS = 120.0
_CHECKS_FILE = "checks.jsonl"
_CHECKER_FILE = "check.py"
# The published answer format leaves the order of this one list free.
_ORDER_FREE_FIELD = "riders"
_SHOWN_DIFFERENCES = 5
_TEXT_LIMIT = 80
_MIB = 1024 * 1024
NOT_MEASURED = "not measured"

# Disjoint character classes in sequence, nothing nested: matching is linear.
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# Every quantifier is bounded, so matching is linear.
_SCORE = re.compile(
    r"Correct groups ([0-9]{1,12})/([0-9]{1,12}) \| "
    r"([0-9]{1,6}(?:\.[0-9]{1,6})?)/([0-9]{1,6})"
)

_METHOD: Mapping[str, str] = {
    "total_seconds": (
        "wall time from starting a fresh child process to reaping it, the child "
        "loading the folder, answering every question and writing all answers to "
        "a file; a new process every time, the data files already in the "
        "operating system's file cache; median of the runs, the two approaches "
        "run alternately"
    ),
    "peak_memory": (
        "ru_maxrss of each child from os.wait4 (resident-set high-water mark of "
        "that process alone; bytes on macOS, kibibytes on Linux), largest run, "
        "in MiB; the bare-interpreter floor is the same reading for a child "
        "that runs nothing"
    ),
    "update_entry": (
        "one record is withheld, the rest loaded and every question answered; "
        "then Engine.apply of that record, re-answering Engine.affected and "
        "rendering those lines is timed with time.perf_counter_ns, and the "
        "answers are compared with a fresh full load; this needs the engine to "
        "be running already, and a restart instead costs its total seconds"
    ),
    "update_baseline": (
        "the baseline has no incremental path, so its cost after an update is "
        "a complete rerun: the total seconds again"
    ),
    "replay": "answering every question a second time on the warm engine",
}

Key = Tuple[str, str, str]
Progress = Callable[[str], None]


class BenchError(DataError):
    """A measurement that could not be taken, described in one line."""


class RecordRef(NamedTuple):
    """Where one room record is filed: identifiers and instant, never content."""

    table: str
    org: str
    room: str
    record_id: str
    at: int


# --- results -----------------------------------------------------------------


# Results are immutable named tuples rather than dataclasses: they cost a
# fraction as much to define, and this module is imported on every start of
# the command line.


def _plain(value: Any) -> Any:
    """Turn nested results into dictionaries and lists that serialise as JSON."""
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return {name: _plain(item) for name, item in zip(value._fields, value)}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {name: _plain(item) for name, item in value.items()}
    return value


class Environment(NamedTuple):
    """The machine and interpreter the figures were taken on."""

    label: str
    platform: str
    machine: str
    cpu_count: int
    memory_gib: Optional[float]
    python: str

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class Timing(NamedTuple):
    """Wall time and peak memory of repeated cold runs of one command."""

    runs: int
    seconds_median: float
    seconds_min: float
    seconds_runs: Tuple[float, ...]
    peak_mib: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class CheckerResult(NamedTuple):
    """What the organisers' checker said about one output file."""

    measured: bool
    points: Optional[float]
    out_of: Optional[float]
    correct_groups: Optional[int]
    total_groups: Optional[int]
    passed: Optional[bool]
    note: str

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class ApproachResult(NamedTuple):
    """One row of the results table."""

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
    checker: CheckerResult

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class OutputGuard(NamedTuple):
    """Whether the two approaches gave the same answer to every question."""

    identical: bool
    byte_identical: bool
    questions_compared: int
    differing_questions: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class UpdateCost(NamedTuple):
    """Cost of bringing every answer up to date after one chosen record."""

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

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class TableCost(NamedTuple):
    """Sampled update cost for the records of one table."""

    table: str
    records: int
    microseconds_median: float
    questions_reanswered_median: float

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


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

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class WarmCost(NamedTuple):
    """In-process figures for the engine: first pass, then a memoised replay."""

    load_seconds: float
    answer_seconds: float
    replay_runs: int
    replay_microseconds_median: float
    replay_nanoseconds_per_question: float

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


class DatasetResult(NamedTuple):
    """Everything measured for one data folder."""

    folder: str
    people: int
    records: int
    questions: int
    approaches: Tuple[ApproachResult, ...]
    outputs: OutputGuard
    update: UpdateCost
    update_sample: SampleCost
    warm: WarmCost
    speedup_total: Optional[float]
    speedup_update: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)

    @property
    def passed(self) -> bool:
        """Whether every correctness guard of this folder held."""
        return (
            self.outputs.identical
            and self.update.matches_full_load
            and self.update_sample.matches_full_load
        )


class Report(NamedTuple):
    """A complete benchmark: environment, method, floor and one result per folder."""

    environment: Environment
    runs: int
    method: Dict[str, str]
    interpreter_floor: Timing
    datasets: Tuple[DatasetResult, ...]
    guards_passed: bool

    def to_dict(self) -> Dict[str, Any]:
        """Return the result as plain dictionaries and lists."""
        return _plain(self)


# --- small helpers -----------------------------------------------------------


def maxrss_to_bytes(value: int, platform: Optional[str] = None) -> int:
    """Convert a ``ru_maxrss`` reading to bytes.

    macOS reports bytes; Linux and the BSDs report kibibytes.
    """
    name = sys.platform if platform is None else platform
    return int(value) if name == "darwin" else int(value) * 1024


def to_mib(size: int) -> float:
    """Express a byte count in mebibytes."""
    return size / _MIB


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def _micro(nanoseconds: float) -> float:
    return round(nanoseconds / 1000, 3)


def _clean(text: Any, limit: int = _TEXT_LIMIT) -> str:
    """Make record-derived text safe to print: no escapes, no controls, capped."""
    plain = _ANSI.sub("", str(text))
    plain = "".join(character for character in plain if character.isprintable())
    return plain if len(plain) <= limit else plain[: limit - 1] + "…"


def _line(question_id: str, groups: Mapping[str, Any]) -> str:
    """Render one answer exactly as the ``run`` command writes it."""
    return json.dumps({"q": question_id, **groups}, separators=(",", ":")) + "\n"


def _noop(message: str) -> None:
    """Default progress sink: say nothing."""


# --- choosing the records to update ------------------------------------------


def scan_records(folder: Path) -> List[RecordRef]:
    """List every room record of a folder, in table order then file order."""
    refs: List[RecordRef] = []
    for table in ROOM_TABLES:
        parse = PARSERS[table]
        path = Path(folder) / f"{table}.jsonl"
        for line_no, record in read_jsonl(path):
            try:
                row = parse(record)
            except DataError as error:
                raise DataError(f"{path.name}:{line_no}: {error}") from None
            refs.append(RecordRef(table, row.org, row.room, row.id, row.at))
    return refs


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
    """Choose the one record whose arrival is timed.

    It is the latest mail in the room of the task with the most questions.
    Ties go to the lower organisation and task, then to the higher record id,
    so the choice never depends on file order. A task whose room holds no mail
    is passed over; if no asked-about room holds mail, the latest record of
    any kind is taken instead.
    """
    asked = Counter((question["org"], question["task"]) for question in questions)
    usable = _single_copies(refs)
    rooms = {(ref.org, ref.record_id): ref.room for ref in refs if ref.table == TASK_TABLE}
    filed: Dict[Tuple[str, str], List[RecordRef]] = {}
    for ref in usable:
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


def _rounds(sample: Sequence[RecordRef]) -> List[List[RecordRef]]:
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


# --- the update, measured in a warm process ----------------------------------


class _Loaded(NamedTuple):
    """One folder fully loaded and answered: the reference for every check."""

    folder: Path
    engine: Engine
    expected: Dict[str, Any]
    refs: List[RecordRef]
    room_sizes: Dict[Tuple[str, str], int]
    records: int
    load_ns: int
    answer_ns: int


def _load(folder: Path) -> _Loaded:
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
    return _Loaded(
        folder, engine, expected, refs, dict(sizes), records, loaded - start, answered - loaded
    )


def _key(table: str, record: Mapping[str, Any]) -> Optional[Key]:
    org, record_id = record.get("org"), record.get("id")
    if type(org) is str and type(record_id) is str:
        return (table, org, record_id)
    return None


def _load_without(
    loaded: _Loaded, withheld: AbstractSet[Key]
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
    rendered = "".join(_line(question_id, groups) for question_id, groups in answers)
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


def _apply_round(loaded: _Loaded, batch: Sequence[RecordRef]) -> List[_Step]:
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


def measure_update(folder: Path, runs: int = DEFAULT_RUNS) -> UpdateCost:
    """Measure, in this process, what one arriving record costs the engine.

    The record is the one :func:`select_update_record` picks. Each run loads
    the folder without it, answers everything, then times taking the record
    in and re-answering the questions it affects.
    """
    if runs < 1:
        raise BenchError("at least one run is needed")
    return _measure_update(_load(folder), runs)


def _measure_update(loaded: _Loaded, runs: int) -> UpdateCost:
    """Time the arrival of the chosen record, once per run on a fresh load."""
    ref = select_update_record(loaded.refs, loaded.engine.questions)
    steps = [_apply_round(loaded, [ref])[0] for _ in range(runs)]
    times = [step.nanoseconds for step in steps]
    return UpdateCost(
        table=ref.table,
        record_id=ref.record_id,
        runs=runs,
        microseconds_median=_micro(_median(times)),
        microseconds_min=_micro(min(times)),
        microseconds_runs=tuple(_micro(time) for time in times),
        questions_reanswered=steps[0].reanswered,
        questions_changed=steps[0].changed,
        questions_total=len(loaded.engine.questions),
        room_records=loaded.room_sizes[(ref.org, ref.room)],
        dataset_records=loaded.records,
        matches_full_load=all(step.verified for step in steps),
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
                    microseconds_median=_micro(_median([step.nanoseconds for step in own])),
                    questions_reanswered_median=_median([step.reanswered for step in own]),
                )
            )
    return tuple(costs)


def _measure_sample(loaded: _Loaded) -> SampleCost:
    """Time the arrival of each sampled record, a round of rooms at a time."""
    steps = [
        step
        for batch in _rounds(select_sample(loaded.refs))
        for step in _apply_round(loaded, batch)
    ]
    if not steps:
        raise BenchError("the data folder holds no room record to sample")
    sizes = [loaded.room_sizes[(step.ref.org, step.ref.room)] for step in steps]
    return SampleCost(
        records=len(steps),
        microseconds_median=_micro(_median([step.nanoseconds for step in steps])),
        microseconds_max=_micro(max(step.nanoseconds for step in steps)),
        questions_reanswered_median=_median([step.reanswered for step in steps]),
        questions_reanswered_max=max(step.reanswered for step in steps),
        room_records_median=_median(sizes),
        matches_full_load=all(step.verified for step in steps),
        by_table=_table_costs(steps),
    )


def _measure_warm(loaded: _Loaded, runs: int) -> WarmCost:
    """Time answering every question again on the engine that already has."""
    engine, questions = loaded.engine, loaded.engine.questions
    times: List[int] = []
    for _ in range(runs):
        start = perf_counter_ns()
        for question in questions:
            engine.answer(question)
        times.append(perf_counter_ns() - start)
    replay = _median(times)
    return WarmCost(
        load_seconds=round(loaded.load_ns / 1e9, 6),
        answer_seconds=round(loaded.answer_ns / 1e9, 6),
        replay_runs=runs,
        replay_microseconds_median=_micro(replay),
        replay_nanoseconds_per_question=round(replay / max(1, len(questions)), 1),
    )


# --- cold runs in child processes --------------------------------------------


def _command(arguments: Sequence[str], folder: Optional[Path] = None) -> List[str]:
    if not sys.executable:
        raise BenchError("cannot locate the Python interpreter to start a child process")
    tail = [] if folder is None else [str(folder)]
    return [sys.executable, *arguments, *tail]


def _stop(running: Sequence[Any], expired: Optional[List[bool]] = None) -> None:
    """Kill whichever child is still running; note it when the watchdog asks."""
    for process in running:
        if process.returncode is None:
            if expired is not None:
                expired.append(True)
            process.kill()


def _reap(process: Any) -> Tuple[int, Optional[int]]:
    """Wait for a child; return its exit status and peak resident set in bytes."""
    if not hasattr(os, "wait4"):
        return process.wait(), None
    try:
        _, status, usage = os.wait4(process.pid, 0)
    except ChildProcessError:
        # Already collected, which only happens once the watchdog has fired.
        return process.wait(), None
    # Recorded on the handle so that it does not try to collect the child again.
    process.returncode = os.waitstatus_to_exitcode(status)
    return process.returncode, maxrss_to_bytes(usage.ru_maxrss)


def _first_line(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return _clean(handle.readline().strip(), 200)
    except OSError:
        return ""


def _run_child(command: Sequence[str], output: Path, name: str) -> Tuple[int, Optional[int]]:
    """Run one command to completion, its output in a file; return (ns, peak bytes)."""
    import subprocess
    import threading

    running: List[Any] = []
    expired: List[bool] = []
    # Started before the clock so the timed span holds only the child itself.
    watchdog = threading.Timer(_CHILD_TIMEOUT_SECONDS, _stop, (running, expired))
    errors = output.with_suffix(".err")
    with output.open("wb") as out, errors.open("wb") as err:
        watchdog.start()
        try:
            start = perf_counter_ns()
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(_ROOT)
            )
            running.append(process)
            status, peak = _reap(process)
            elapsed = perf_counter_ns() - start
        finally:
            watchdog.cancel()
            _stop(running)
            for process in running:
                process.wait()
    if expired:
        raise BenchError(f"{name} did not finish within {_CHILD_TIMEOUT_SECONDS:.0f} seconds")
    if status != 0:
        detail = _first_line(errors)
        raise BenchError(f"{name} exited with status {status}" + (f": {detail}" if detail else ""))
    return elapsed, peak


def _timing(samples: Sequence[Tuple[int, Optional[int]]]) -> Timing:
    seconds = [elapsed / 1e9 for elapsed, _ in samples]
    peaks = [peak for _, peak in samples if peak is not None]
    return Timing(
        runs=len(samples),
        seconds_median=round(_median(seconds), 6),
        seconds_min=round(min(seconds), 6),
        seconds_runs=tuple(round(value, 6) for value in seconds),
        peak_mib=round(to_mib(max(peaks)), 2) if len(peaks) == len(samples) else None,
    )


def _measure_floor(runs: int, workdir: Path) -> Timing:
    """Time an interpreter that starts and does nothing, the same way."""
    command = _command(_FLOOR_ARGUMENTS)
    output = workdir / "floor.out"
    return _timing([_run_child(command, output, "the bare interpreter") for _ in range(runs)])


def _measure_cold(folder: Path, runs: int, workdir: Path, progress: Progress) -> Dict[str, Timing]:
    """Run both approaches ``runs`` times, alternately so drift is shared."""
    samples: Dict[str, List[Tuple[int, Optional[int]]]] = {name: [] for name, _, _ in _APPROACHES}
    for index in range(runs):
        for name, label, arguments in _APPROACHES:
            progress(f"{label.lower()} run {index + 1} of {runs}")
            output = workdir / f"{name}.jsonl"
            samples[name].append(_run_child(_command(arguments, folder), output, label))
    return {name: _timing(taken) for name, taken in samples.items()}


# --- correctness guards ------------------------------------------------------


def _read_answers(path: Path) -> Dict[str, Any]:
    """Read an output file into ``{question id: groups}`` with rider order fixed."""
    answers: Dict[str, Any] = {}
    for _, row in read_jsonl(path):
        question_id = row.pop("q", None)
        for group in row.values():
            if isinstance(group, dict) and isinstance(group.get(_ORDER_FREE_FIELD), list):
                group[_ORDER_FREE_FIELD] = sorted(group[_ORDER_FREE_FIELD], key=str)
        answers[str(question_id)] = row
    return answers


def _compare_outputs(first: Path, second: Path) -> OutputGuard:
    """Compare two output files question by question."""
    ours, theirs = _read_answers(first), _read_answers(second)
    differing = sorted(
        question_id
        for question_id in ours.keys() | theirs.keys()
        if question_id not in ours
        or question_id not in theirs
        or ours[question_id] != theirs[question_id]
    )
    return OutputGuard(
        identical=not differing,
        byte_identical=first.read_bytes() == second.read_bytes(),
        questions_compared=len(ours.keys() | theirs.keys()),
        differing_questions=tuple(_clean(item) for item in differing[:_SHOWN_DIFFERENCES]),
    )


def _unmeasured(note: str) -> CheckerResult:
    return CheckerResult(False, None, None, None, None, None, note)


def _locate_checker(folder: Path) -> Optional[Path]:
    """Find the checker for a ``<base>/data/<size>/<track>`` folder, if it has one."""
    if not (folder / _CHECKS_FILE).is_file():
        return None
    for base in (folder.parent.parent.parent, _ROOT):
        candidate = base / _CHECKER_FILE
        if candidate.is_file():
            return candidate
    return None


def grade(folder: Path, output: Path) -> CheckerResult:
    """Score an output file with the checker shipped next to the data.

    The checker runs as a child process and is only ever given the folder's
    own fingerprints. Without fingerprints or a checker, or when the checker
    cannot grade this folder, the result says "not measured" and why.
    """
    import subprocess

    folder, output = Path(folder).resolve(), Path(output).resolve()
    checker = _locate_checker(folder)
    if checker is None:
        return _unmeasured(f"no {_CHECKS_FILE} with a {_CHECKER_FILE} next to the data")
    command = _command(
        (str(checker), folder.name, folder.parent.name, str(output)),
    ) + ["--data", str(folder.parent.parent)]
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_CHECKER_TIMEOUT_SECONDS,
            cwd=str(output.parent),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _unmeasured("the checker did not finish in time")
    match = _SCORE.search(done.stdout.decode("utf-8", "replace"))
    if match is None:
        return _unmeasured(f"the checker gave no score (exit status {done.returncode})")
    correct, total, points, out_of = match.groups()
    return CheckerResult(
        True, float(points), float(out_of), int(correct), int(total), done.returncode == 0, ""
    )


# --- one folder, then all of them --------------------------------------------


def _approach_rows(
    loaded: _Loaded,
    cold: Mapping[str, Timing],
    floor: Timing,
    update: UpdateCost,
    workdir: Path,
) -> Tuple[ApproachResult, ...]:
    rows = []
    for name, label, arguments in _APPROACHES:
        total, output = cold[name], workdir / f"{name}.jsonl"
        net = None
        if total.peak_mib is not None and floor.peak_mib is not None:
            net = round(total.peak_mib - floor.peak_mib, 2)
        incremental = name == ENTRY
        rows.append(
            ApproachResult(
                approach=name,
                label=label,
                command=" ".join(("python", *arguments, "FOLDER")),
                total=total,
                net_peak_mib=net,
                output_bytes=output.stat().st_size,
                update_method=INCREMENTAL if incremental else FULL_RERUN,
                update_seconds=(
                    round(update.microseconds_median / 1e6, 9)
                    if incremental
                    else total.seconds_median
                ),
                update_questions=(
                    update.questions_reanswered if incremental else update.questions_total
                ),
                update_records_reread=(
                    update.room_records if incremental else update.dataset_records
                ),
                checker=grade(loaded.folder, output),
            )
        )
    return tuple(rows)


def _ratio(numerator: float, denominator: float) -> Optional[float]:
    return round(numerator / denominator, 1) if denominator > 0 else None


def measure_folder(
    folder: Path,
    runs: int,
    floor: Timing,
    workdir: Path,
    progress: Progress = _noop,
    shown: Optional[str] = None,
) -> DatasetResult:
    """Measure both approaches on one data folder.

    ``workdir`` receives the output files and must be a scratch directory;
    ``shown`` is the folder name to put in the report (the path as the
    operator typed it, rather than the resolved one).
    """
    loaded = _load(folder)
    folder = loaded.folder
    if not loaded.engine.questions:
        raise BenchError(f"no questions to answer in {folder}")
    cold = _measure_cold(folder, runs, workdir, progress)
    progress("one update, the update sample and the replay")
    update = _measure_update(loaded, runs)
    rows = _approach_rows(loaded, cold, floor, update, workdir)
    by_name = {row.approach: row for row in rows}
    return DatasetResult(
        folder=_clean(shown if shown is not None else str(folder), 200),
        people=loaded.engine.store.counts()[STAFF_TABLE],
        records=loaded.records,
        questions=len(loaded.engine.questions),
        approaches=rows,
        outputs=_compare_outputs(workdir / f"{BASELINE}.jsonl", workdir / f"{ENTRY}.jsonl"),
        update=update,
        update_sample=_measure_sample(loaded),
        warm=_measure_warm(loaded, runs),
        speedup_total=_ratio(cold[BASELINE].seconds_median, cold[ENTRY].seconds_median),
        speedup_update=_ratio(by_name[BASELINE].update_seconds, by_name[ENTRY].update_seconds),
    )


def _memory_gib() -> Optional[float]:
    try:
        size = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        return None
    return round(size / (1024 * _MIB), 1) if size > 0 else None


def describe_environment(label: str = "") -> Environment:
    """Describe the machine and interpreter, without naming the host or user."""
    import platform

    return Environment(
        label=_clean(label),
        platform=_clean(platform.platform()),
        machine=_clean(platform.machine()),
        cpu_count=os.cpu_count() or 0,
        memory_gib=_memory_gib(),
        python=_clean(f"{platform.python_implementation()} {platform.python_version()}"),
    )


def _check_request(folders: Sequence[Path], runs: int) -> None:
    """Refuse an unusable request before anything is timed."""
    if runs < 1:
        raise BenchError("at least one run is needed")
    if not folders:
        raise BenchError("at least one data folder is needed")
    for folder in folders:
        if not Path(folder).is_dir():
            raise BenchError(f"data folder not found: {folder}")


def _prefixed(progress: Progress, prefix: str) -> Progress:
    return lambda message: progress(f"{prefix}: {message}")


def run_benchmark(
    folders: Sequence[Path],
    runs: int = DEFAULT_RUNS,
    machine: str = "",
    progress: Progress = _noop,
) -> Report:
    """Measure every folder and return the complete report.

    Output files live in a temporary directory that is removed before this
    returns, whether or not a measurement fails.
    """
    import tempfile

    _check_request(folders, runs)
    with tempfile.TemporaryDirectory(prefix="chief-bench-") as scratch:
        workdir = Path(scratch)
        progress("bare interpreter floor")
        floor = _measure_floor(runs, workdir)
        datasets = [
            measure_folder(
                folder, runs, floor, workdir, _prefixed(progress, _clean(folder, 200)), str(folder)
            )
            for folder in folders
        ]
    return Report(
        environment=describe_environment(machine),
        runs=runs,
        method=dict(_METHOD),
        interpreter_floor=floor,
        datasets=tuple(datasets),
        guards_passed=all(dataset.passed for dataset in datasets),
    )


# --- presentation ------------------------------------------------------------


def _duration(seconds: float) -> str:
    """Format a span in the unit a reader would use for its size."""
    if seconds < 0.001:
        return f"{seconds * 1e6:,.0f} µs"
    if seconds < 1:
        return f"{seconds * 1e3:.1f} ms"
    return f"{seconds:.3f} s"


def _mib_text(value: Optional[float]) -> str:
    return NOT_MEASURED if value is None else f"{value:.1f}"


def _points_text(checker: CheckerResult) -> str:
    if not checker.measured:
        return NOT_MEASURED
    return f"{checker.points:.2f}/{checker.out_of:g}"


def _update_text(row: ApproachResult) -> str:
    how = "full rerun" if row.update_method == FULL_RERUN else "incremental"
    return f"{_duration(row.update_seconds)} ({how})"


def _yes(flag: bool) -> str:
    return "yes" if flag else "NO"


def _machine_text(environment: Environment) -> str:
    memory = "" if environment.memory_gib is None else f", {environment.memory_gib:g} GiB RAM"
    named = f"{environment.label}; " if environment.label else ""
    return (
        f"{named}{environment.platform} ({environment.machine}), "
        f"{environment.cpu_count} CPUs{memory}; {environment.python}"
    )


def _floor_text(floor: Timing) -> str:
    return (
        f"{floor.seconds_median:.3f} s and {_mib_text(floor.peak_mib)} MiB "
        "for an interpreter that starts and runs nothing"
    )


def _table(rows: Sequence[Sequence[str]], right: AbstractSet[int]) -> List[str]:
    """Align columns of text; the columns listed in ``right`` are right-aligned."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = [
            cell.rjust(width) if column in right else cell.ljust(width)
            for column, (cell, width) in enumerate(zip(row, widths))
        ]
        lines.append("  " + "  ".join(cells).rstrip())
    return lines


def _approach_table(dataset: DatasetResult) -> List[str]:
    rows: List[Sequence[str]] = [
        ("Approach", "Total s", "Min s", "Peak MiB", "Net MiB", "After one update", "Checker")
    ]
    for row in dataset.approaches:
        rows.append(
            (
                row.label,
                f"{row.total.seconds_median:.3f}",
                f"{row.total.seconds_min:.3f}",
                _mib_text(row.total.peak_mib),
                _mib_text(row.net_peak_mib),
                _update_text(row),
                _points_text(row.checker),
            )
        )
    return _table(rows, {1, 2, 3, 4})


def _update_lines(dataset: DatasetResult) -> List[str]:
    update, sample, warm = dataset.update, dataset.update_sample, dataset.warm
    return [
        f"  One update ({update.table} record {_clean(update.record_id, 40)}): "
        f"{update.microseconds_median:,.0f} µs median, {update.microseconds_min:,.0f} µs "
        f"best of {update.runs}; {update.questions_reanswered} of {update.questions_total:,} "
        f"questions re-answered, {update.questions_changed} changed.",
        f"  Records re-read: at most the {update.room_records:,} filed in that room, "
        f"of {update.dataset_records:,} in the dataset. "
        f"Equal to a fresh full load: {_yes(update.matches_full_load)}.",
        f"  Sample of {sample.records} single-record updates across {len(sample.by_table)} "
        f"tables: {sample.microseconds_median:,.0f} µs median, "
        f"{sample.microseconds_max:,.0f} µs worst; "
        f"{sample.questions_reanswered_median:g} questions re-answered (median), "
        f"{sample.questions_reanswered_max} at most. "
        f"All equal to a fresh full load: {_yes(sample.matches_full_load)}.",
        f"  Replay of all {dataset.questions:,} questions on the warm engine: "
        f"{warm.replay_microseconds_median:,.0f} µs "
        f"({warm.replay_nanoseconds_per_question:,.0f} ns a question).",
    ]


def _guard_line(guard: OutputGuard) -> str:
    if guard.identical:
        exact = ", byte for byte" if guard.byte_identical else ""
        return f"  Outputs: identical for all {guard.questions_compared:,} questions{exact}."
    shown = ", ".join(guard.differing_questions)
    return f"  Outputs DIFFER, for example on: {shown}."


def _speedup_line(dataset: DatasetResult) -> str:
    if dataset.speedup_total is None or dataset.speedup_update is None:
        return "  Speed-up: not measured."
    return (
        f"  Entry against baseline: {dataset.speedup_total:,.1f}x on the full run, "
        f"{dataset.speedup_update:,.0f}x after one update."
    )


def render_text(report: Report) -> str:
    """Render the report for a terminal."""
    lines = [
        f"Benchmark: {report.runs} cold {'run' if report.runs == 1 else 'runs'} of each "
        "approach, each a fresh child process writing every answer to a file.",
        f"Machine: {_machine_text(report.environment)}",
        f"Floor: {_floor_text(report.interpreter_floor)}.",
    ]
    for dataset in report.datasets:
        lines.append("")
        lines.append(
            f"{dataset.folder}: {dataset.people:,} people, {dataset.records:,} records, "
            f"{dataset.questions:,} questions"
        )
        lines.extend(_approach_table(dataset))
        lines.append(_guard_line(dataset.outputs))
        lines.extend(_update_lines(dataset))
        lines.append(_speedup_line(dataset))
    lines.append("")
    lines.append(
        "All guards held." if report.guards_passed else "A GUARD FAILED: see the lines above."
    )
    return "\n".join(lines) + "\n"


_MARKDOWN_HEADER = (
    "| People | Approach | Total seconds | Peak memory in MiB "
    "| Time after one update | Checker points |",
    "| ---: | --- | ---: | ---: | ---: | ---: |",
)


def _markdown_rows(report: Report) -> List[str]:
    rows = list(_MARKDOWN_HEADER)
    for dataset in report.datasets:
        for row in dataset.approaches:
            rows.append(
                f"| {dataset.people:,} | {row.label} | {row.total.seconds_median:.3f} "
                f"| {_mib_text(row.total.peak_mib)} | {_update_text(row)} "
                f"| {_points_text(row.checker)} |"
            )
    return rows


def _markdown_dataset(dataset: DatasetResult) -> str:
    update, sample, warm = dataset.update, dataset.update_sample, dataset.warm
    return (
        f"- **{dataset.people:,} people** ({dataset.records:,} records, "
        f"{dataset.questions:,} questions): outputs identical for every question: "
        f"{_yes(dataset.outputs.identical)}. The update is the arrival of the latest "
        f"{update.table} record in the most-asked-about task's room: "
        f"{update.questions_reanswered} of {update.questions_total:,} questions re-answered "
        f"({update.questions_changed} changed), reading at most the {update.room_records:,} "
        f"records of that room out of {update.dataset_records:,}; equal to a fresh full "
        f"load: {_yes(update.matches_full_load)}. Across {sample.records} sampled "
        f"single-record updates from {len(sample.by_table)} tables the median is "
        f"{sample.microseconds_median:,.0f} µs and the worst {sample.microseconds_max:,.0f} µs "
        f"(all equal to a full load: {_yes(sample.matches_full_load)}). Replaying all "
        f"questions on the warm engine takes {warm.replay_microseconds_median:,.0f} µs."
    )


def render_markdown(report: Report) -> str:
    """Render the submission table and a short note on how it was measured."""
    method = report.method
    lines = _markdown_rows(report)
    lines += [
        "",
        "**How measured**",
        "",
        f"- Machine: {_machine_text(report.environment)}.",
        f"- Runs: {report.runs} per approach and size; same questions, same machine.",
        f"- Total seconds: {method['total_seconds']}.",
        f"- Peak memory: {method['peak_memory']}. Floor: "
        f"{_floor_text(report.interpreter_floor)}.",
        f"- Time after one update, Entry: {method['update_entry']}.",
        f"- Time after one update, Baseline: {method['update_baseline']}.",
    ]
    lines += [_markdown_dataset(dataset) for dataset in report.datasets]
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------


def _positive(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return value


def _report_progress(message: str) -> None:
    print(f"chief: bench: {message}", file=sys.stderr, flush=True)


def _bench(args: argparse.Namespace) -> int:
    """Measure the given folders and print the report in the chosen form."""
    progress = _noop if args.quiet else _report_progress
    report = run_benchmark(args.folders, args.runs, args.machine, progress)
    if args.json:
        # ASCII-only, so no identifier can smuggle a control character to a terminal.
        text = json.dumps(report.to_dict(), indent=2) + "\n"
    elif args.markdown:
        text = render_markdown(report)
    else:
        text = render_text(report)
    sys.stdout.write(text)
    sys.stdout.flush()
    return EXIT_OK if report.guards_passed else EXIT_FAILURE


def add_parser(commands: Any) -> None:
    """Register the ``bench`` subcommand on a set of subparsers."""
    parser = commands.add_parser(
        "bench",
        help="measure the engine against the unindexed baseline",
        description=(
            "Measure total time, peak memory and the cost of one update for the "
            "indexed engine and the unindexed baseline, on the same questions."
        ),
    )
    parser.add_argument(
        "folders", type=Path, nargs="+", metavar="folder", help="data folder to measure"
    )
    parser.add_argument(
        "--runs",
        type=_positive,
        default=DEFAULT_RUNS,
        metavar="N",
        help=f"cold runs per approach and folder (default {DEFAULT_RUNS})",
    )
    parser.add_argument(
        "--machine", default="", metavar="NAME", help="name of the machine, for the report"
    )
    parser.add_argument("--quiet", action="store_true", help="no progress on standard error")
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument("--json", action="store_true", help="print the measurements as JSON")
    shape.add_argument(
        "--markdown", action="store_true", help="print the submission table and method note"
    )
    parser.set_defaults(handler=_bench)
