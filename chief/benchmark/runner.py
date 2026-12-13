"""One complete benchmark: every folder measured, every guard checked."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Dict, Mapping, NamedTuple, Optional, Sequence, Tuple

from chief.benchmark.cold import APPROACHES, measure_cold, measure_floor
from chief.benchmark.guards import compare_outputs, grade
from chief.benchmark.results import (
    BASELINE,
    ENTRY,
    FULL_RERUN,
    INCREMENTAL,
    PATH_LIMIT,
    TEXT_LIMIT,
    ApproachResult,
    BenchError,
    CheckerResult,
    DatasetResult,
    Environment,
    Report,
    StaffCost,
    Timing,
    UpdateCost,
)
from chief.benchmark.warm import (
    DEFAULT_RUNS,
    load,
    measure_sample,
    measure_staff,
    measure_warm,
    update_cost,
)
from chief.records import STAFF_TABLE
from chief.textsafe import clean

__all__ = ["METHOD", "describe_environment", "measure_folder", "run_benchmark"]

Progress = Callable[[str], None]

METHOD: Mapping[str, str] = {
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
        "one room record (the latest mail in the most-asked-about task's room) "
        "is withheld, the rest loaded and every question answered; then "
        "Engine.apply of that record, re-answering Engine.affected and rendering "
        "those lines is timed with time.perf_counter_ns, and the answers are "
        "compared with a fresh full load; this needs the engine to be running "
        "already, and a restart instead costs its total seconds"
    ),
    "update_staff": (
        "the same for one staff record, the most expensive single update: a "
        "staff record resolves senders in every room, so it moves every room "
        "of its organisation and every question of that organisation is "
        "re-answered; also compared with a fresh full load"
    ),
    "update_baseline": (
        "the baseline has no incremental path, so its cost after any update is "
        "a complete rerun: the total seconds again"
    ),
    "replay": "answering every question a second time on the warm engine",
    "checker": (
        "the repository's own check.py, or the file given with --checker, run "
        "on each approach's output; never a script found in the data folders"
    ),
}


class _Updates(NamedTuple):
    """The two single-record costs every row of a folder is built from."""

    room: UpdateCost
    staff: Optional[StaffCost]


def _noop(message: str) -> None:
    """Default progress sink: say nothing."""


def _net(total: Timing, floor: Timing) -> Optional[float]:
    if total.peak_mib is None or floor.peak_mib is None:
        return None
    return round(total.peak_mib - floor.peak_mib, 2)


def _seconds(microseconds: float) -> float:
    return round(microseconds / 1e6, 9)


def _row(
    approach: Tuple[str, str, Tuple[str, ...]],
    total: Timing,
    floor: Timing,
    updates: _Updates,
    output: Path,
    checker: CheckerResult,
) -> ApproachResult:
    """One row of the results table."""
    name, label, arguments = approach
    room, staff = updates
    rerun = name != ENTRY
    if rerun:
        # Whatever arrived, a rerun reads and answers everything again.
        staff_seconds: Optional[float] = total.seconds_median
        staff_questions: Optional[int] = room.questions_total
    else:
        staff_seconds = None if staff is None else _seconds(staff.microseconds_median)
        staff_questions = None if staff is None else staff.questions_reanswered
    return ApproachResult(
        approach=name,
        label=label,
        command=" ".join(("python", *arguments, "FOLDER")),
        total=total,
        net_peak_mib=_net(total, floor),
        output_bytes=output.stat().st_size,
        update_method=FULL_RERUN if rerun else INCREMENTAL,
        update_seconds=total.seconds_median if rerun else _seconds(room.microseconds_median),
        update_questions=room.questions_total if rerun else room.questions_reanswered,
        update_records_reread=room.dataset_records if rerun else room.room_records,
        staff_update_seconds=staff_seconds,
        staff_update_questions=staff_questions,
        checker=checker,
    )


def _rows(
    folder: Path,
    cold: Mapping[str, Timing],
    floor: Timing,
    updates: _Updates,
    workdir: Path,
    checker: Optional[Path],
) -> Tuple[ApproachResult, ...]:
    rows = []
    for approach in APPROACHES:
        output = workdir / f"{approach[0]}.jsonl"
        score = grade(folder, output, checker)
        rows.append(_row(approach, cold[approach[0]], floor, updates, output, score))
    return tuple(rows)


def _ratio(numerator: Optional[float], denominator: Optional[float]) -> Optional[float]:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(numerator / denominator, 1)


def _speedups(rows: Sequence[ApproachResult]) -> Dict[str, Optional[float]]:
    by_name = {row.approach: row for row in rows}
    baseline, entry = by_name[BASELINE], by_name[ENTRY]
    return {
        "speedup_total": _ratio(baseline.total.seconds_median, entry.total.seconds_median),
        "speedup_update": _ratio(baseline.update_seconds, entry.update_seconds),
        "speedup_staff_update": _ratio(
            baseline.staff_update_seconds, entry.staff_update_seconds
        ),
    }


def measure_folder(
    folder: Path,
    runs: int,
    floor: Timing,
    workdir: Path,
    progress: Progress = _noop,
    shown: Optional[str] = None,
    checker: Optional[Path] = None,
) -> DatasetResult:
    """Measure both approaches on one data folder.

    ``workdir`` receives the output files and must be a scratch directory;
    ``shown`` is the folder name to put in the report (the path as the
    operator typed it, rather than the resolved one); ``checker`` replaces
    the repository's own check.py.
    """
    loaded = load(folder)
    if not loaded.engine.questions:
        raise BenchError(f"no questions to answer in {clean(loaded.folder, PATH_LIMIT)}")
    cold = measure_cold(loaded.folder, runs, workdir, progress)
    progress("one room update, one staff update, the update sample and the replay")
    updates = _Updates(update_cost(loaded, runs), measure_staff(loaded, runs))
    rows = _rows(loaded.folder, cold, floor, updates, workdir, checker)
    return DatasetResult(
        folder=clean(shown if shown is not None else loaded.folder, PATH_LIMIT),
        people=loaded.engine.store.counts()[STAFF_TABLE],
        records=loaded.records,
        questions=len(loaded.engine.questions),
        approaches=rows,
        outputs=compare_outputs(workdir / f"{BASELINE}.jsonl", workdir / f"{ENTRY}.jsonl"),
        update=updates.room,
        update_staff=updates.staff,
        update_sample=measure_sample(loaded),
        warm=measure_warm(loaded, runs),
        **_speedups(rows),
    )


def _memory_gib() -> Optional[float]:
    try:
        size = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        return None
    return round(size / (1024 ** 3), 1) if size > 0 else None


def describe_environment(label: str = "") -> Environment:
    """Describe the machine and interpreter, without naming the host or user."""
    import platform

    return Environment(
        label=clean(label, TEXT_LIMIT),
        platform=clean(platform.platform(), TEXT_LIMIT),
        machine=clean(platform.machine(), TEXT_LIMIT),
        cpu_count=os.cpu_count() or 0,
        memory_gib=_memory_gib(),
        python=clean(
            f"{platform.python_implementation()} {platform.python_version()}", TEXT_LIMIT
        ),
    )


def _check_request(folders: Sequence[Path], runs: int, checker: Optional[Path]) -> None:
    """Refuse an unusable request before anything is timed."""
    if runs < 1:
        raise BenchError("at least one run is needed")
    if not folders:
        raise BenchError("at least one data folder is needed")
    for folder in folders:
        if not Path(folder).is_dir():
            raise BenchError(f"data folder not found: {clean(folder, PATH_LIMIT)}")
    if checker is not None and not Path(checker).is_file():
        raise BenchError(f"checker not found: {clean(checker, PATH_LIMIT)}")


def _prefixed(progress: Progress, prefix: str) -> Progress:
    return lambda message: progress(f"{prefix}: {message}")


def run_benchmark(
    folders: Sequence[Path],
    runs: int = DEFAULT_RUNS,
    machine: str = "",
    progress: Progress = _noop,
    checker: Optional[Path] = None,
) -> Report:
    """Measure every folder and return the complete report.

    Output files live in a temporary directory that is removed before this
    returns, whether or not a measurement fails. ``checker`` names a checker
    to use instead of the repository's own check.py.
    """
    import tempfile

    _check_request(folders, runs, checker)
    with tempfile.TemporaryDirectory(prefix="chief-bench-") as scratch:
        workdir = Path(scratch)
        progress("bare interpreter floor")
        floor = measure_floor(runs, workdir)
        datasets = [
            measure_folder(
                folder,
                runs,
                floor,
                workdir,
                _prefixed(progress, clean(folder, PATH_LIMIT)),
                str(folder),
                checker,
            )
            for folder in folders
        ]
    return Report(
        environment=describe_environment(machine),
        runs=runs,
        method=dict(METHOD),
        interpreter_floor=floor,
        datasets=tuple(datasets),
        guards_passed=all(dataset.passed for dataset in datasets),
    )
