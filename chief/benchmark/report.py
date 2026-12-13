"""The report as a terminal table, as the Markdown results table, or as JSON.

Identifiers that come from the data are passed through
:func:`chief.textsafe.clean` before they are printed, so no record can drive
the terminal or break a line of the table.
"""

from __future__ import annotations

import json
from typing import AbstractSet, List, Optional, Sequence

from chief.benchmark.results import (
    FULL_RERUN,
    NOT_MEASURED,
    PATH_LIMIT,
    ApproachResult,
    CheckerResult,
    DatasetResult,
    Environment,
    OutputGuard,
    Report,
    StaffCost,
    Timing,
)
from chief.textsafe import clean

__all__ = ["render_json", "render_markdown", "render_text"]

# Identifiers shown inline in a sentence are kept shorter than the default.
_ID_LIMIT = 40


def _duration(seconds: float) -> str:
    """Format a span in the unit a reader would use for its size."""
    if seconds < 0.001:
        return f"{seconds * 1e6:,.0f} µs"
    if seconds < 1:
        return f"{seconds * 1e3:.1f} ms"
    return f"{seconds:.3f} s"


def _micros(microseconds: float) -> str:
    return _duration(microseconds / 1e6)


def _mib_text(value: Optional[float]) -> str:
    return NOT_MEASURED if value is None else f"{value:.1f}"


def _points_text(checker: CheckerResult) -> str:
    if not checker.measured:
        return NOT_MEASURED
    return f"{checker.points:.2f}/{checker.out_of:g}"


def _update_text(row: ApproachResult) -> str:
    """The one-update cell: the typical figure and, for the engine, the worst."""
    if row.update_method == FULL_RERUN:
        return f"{_duration(row.update_seconds)} (full rerun)"
    worst = (
        NOT_MEASURED if row.staff_update_seconds is None else _duration(row.staff_update_seconds)
    )
    return f"{_duration(row.update_seconds)} (incremental); worst {worst} (staff change)"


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


# --- terminal ----------------------------------------------------------------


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


def _staff_lines(staff: Optional[StaffCost]) -> List[str]:
    if staff is None:
        return [
            f"  One staff update (the worst case): {NOT_MEASURED}, no staff record to withhold."
        ]
    return [
        f"  One staff update, the worst case (staff record {clean(staff.record_id, _ID_LIMIT)} "
        f"of organisation {clean(staff.org, _ID_LIMIT)}): {_micros(staff.microseconds_median)} "
        f"median, {_micros(staff.microseconds_min)} best of {staff.runs}; "
        f"{staff.questions_reanswered:,} of {staff.questions_total:,} questions re-answered, "
        f"{staff.questions_changed:,} changed.",
        f"  It moves all {staff.org_rooms:,} rooms of the organisation "
        f"({staff.org_records:,} of {staff.dataset_records:,} records). "
        f"Equal to a fresh full load: {_yes(staff.matches_full_load)}.",
    ]


def _update_lines(dataset: DatasetResult) -> List[str]:
    update, sample, warm = dataset.update, dataset.update_sample, dataset.warm
    return [
        f"  One room update ({update.table} record {clean(update.record_id, _ID_LIMIT)}): "
        f"{_micros(update.microseconds_median)} median, {_micros(update.microseconds_min)} "
        f"best of {update.runs}; {update.questions_reanswered} of {update.questions_total:,} "
        f"questions re-answered, {update.questions_changed} changed.",
        f"  Records re-read: at most the {update.room_records:,} filed in that room, "
        f"of {update.dataset_records:,} in the dataset. "
        f"Equal to a fresh full load: {_yes(update.matches_full_load)}.",
        *_staff_lines(dataset.update_staff),
        f"  Sample of {sample.records} single-record room updates across "
        f"{len(sample.by_table)} tables: {_micros(sample.microseconds_median)} median, "
        f"{_micros(sample.microseconds_max)} worst; "
        f"{sample.questions_reanswered_median:g} questions re-answered (median), "
        f"{sample.questions_reanswered_max} at most. "
        f"All equal to a fresh full load: {_yes(sample.matches_full_load)}.",
        f"  Replay of all {dataset.questions:,} questions on the warm engine: "
        f"{_micros(warm.replay_microseconds_median)} "
        f"({warm.replay_nanoseconds_per_question:,.0f} ns a question).",
    ]


def _guard_line(guard: OutputGuard) -> str:
    if guard.identical:
        exact = ", byte for byte" if guard.byte_identical else ""
        return f"  Outputs: identical for all {guard.questions_compared:,} questions{exact}."
    shown = ", ".join(clean(item, _ID_LIMIT) for item in guard.differing_questions)
    return f"  Outputs DIFFER, for example on: {shown}."


def _times(value: Optional[float], digits: int) -> str:
    return NOT_MEASURED if value is None else f"{value:,.{digits}f}x"


def _speedup_line(dataset: DatasetResult) -> str:
    if dataset.speedup_total is None or dataset.speedup_update is None:
        return "  Speed-up: not measured."
    return (
        f"  Entry against baseline: {_times(dataset.speedup_total, 1)} on the full run, "
        f"{_times(dataset.speedup_update, 0)} after one room update, "
        f"{_times(dataset.speedup_staff_update, 0)} after one staff update."
    )


def _dataset_heading(dataset: DatasetResult) -> str:
    return (
        f"{clean(dataset.folder, PATH_LIMIT)}: {dataset.people:,} people, "
        f"{dataset.records:,} records, {dataset.questions:,} questions"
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
        lines += ["", _dataset_heading(dataset), *_approach_table(dataset)]
        lines.append(_guard_line(dataset.outputs))
        lines.extend(_update_lines(dataset))
        lines.append(_speedup_line(dataset))
    lines.append("")
    lines.append(
        "All guards held." if report.guards_passed else "A GUARD FAILED: see the lines above."
    )
    return "\n".join(lines) + "\n"


# --- Markdown ----------------------------------------------------------------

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


def _markdown_staff(staff: Optional[StaffCost]) -> str:
    if staff is None:
        return f"The worst case, one staff record arriving, was {NOT_MEASURED}."
    return (
        f"The worst case is one staff record arriving: it moves all {staff.org_rooms:,} rooms "
        f"of its organisation, re-answering {staff.questions_reanswered:,} of "
        f"{staff.questions_total:,} questions ({staff.questions_changed:,} changed) in "
        f"{_micros(staff.microseconds_median)}; equal to a fresh full load: "
        f"{_yes(staff.matches_full_load)}."
    )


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
        f"load: {_yes(update.matches_full_load)}. {_markdown_staff(dataset.update_staff)} "
        f"Across {sample.records} sampled single-record room updates from "
        f"{len(sample.by_table)} tables the median is {_micros(sample.microseconds_median)} "
        f"and the worst {_micros(sample.microseconds_max)} (all equal to a full load: "
        f"{_yes(sample.matches_full_load)}). Replaying all questions on the warm engine "
        f"takes {_micros(warm.replay_microseconds_median)}."
    )


def render_markdown(report: Report) -> str:
    """Render the results table and a short note on how it was measured."""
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
        f"- Time after one update, Entry: {method['update_entry']}. "
        f"Worst case: {method['update_staff']}.",
        f"- Time after one update, Baseline: {method['update_baseline']}.",
        f"- Checker points: {method['checker']}.",
    ]
    lines += [_markdown_dataset(dataset) for dataset in report.datasets]
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    """Render the report as indented JSON.

    ASCII-only, so no identifier can smuggle a control character to a terminal.
    """
    return json.dumps(report.to_dict(), indent=2) + "\n"
