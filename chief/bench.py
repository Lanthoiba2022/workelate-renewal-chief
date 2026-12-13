"""Benchmark harness: the indexed engine measured against the unindexed baseline.

Each approach answers the same questions of the same folder in a fresh child
process that writes its complete output to a file, so the figures cover
interpreter start, input loading, answering and output. Peak memory is the
child's own resident-set high-water mark as the operating system reports it
when the child is reaped. The cost of one update is measured on a warm engine
for a room record and, as the worst case, for a staff record, and each is
checked against a fresh full load. The two approaches' outputs are compared
question by question before any figure is trusted, and each output is graded
by the repository's own checker, never by a script found in the data.

The report carries identifiers and counts only, never the content of a
record. Nothing here writes to the data folder.

This module is the command and the public surface; the work is done in the
:mod:`chief.benchmark` package.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from chief.benchmark.guards import DEFAULT_CHECKER, grade
from chief.benchmark.report import render_json, render_markdown, render_text
from chief.benchmark.results import (
    BASELINE,
    ENTRY,
    FULL_RERUN,
    INCREMENTAL,
    NOT_MEASURED,
    ROOM_TABLES,
    ApproachResult,
    BenchError,
    CheckerResult,
    DatasetResult,
    Environment,
    OutputGuard,
    RecordRef,
    Report,
    SampleCost,
    StaffCost,
    TableCost,
    Timing,
    UpdateCost,
    WarmCost,
    maxrss_to_bytes,
    to_mib,
)
from chief.benchmark.runner import describe_environment, measure_folder, run_benchmark
from chief.benchmark.selection import (
    SAMPLE_SIZE,
    scan_records,
    scan_staff,
    select_sample,
    select_staff_record,
    select_update_record,
)
from chief.benchmark.warm import DEFAULT_RUNS, measure_update

__all__ = [
    "BASELINE",
    "DEFAULT_CHECKER",
    "DEFAULT_RUNS",
    "ENTRY",
    "FULL_RERUN",
    "INCREMENTAL",
    "NOT_MEASURED",
    "ROOM_TABLES",
    "SAMPLE_SIZE",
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
    "add_parser",
    "describe_environment",
    "grade",
    "maxrss_to_bytes",
    "measure_folder",
    "measure_update",
    "render_json",
    "render_markdown",
    "render_text",
    "run_benchmark",
    "scan_records",
    "scan_staff",
    "select_sample",
    "select_staff_record",
    "select_update_record",
    "to_mib",
]

EXIT_OK, EXIT_FAILURE = 0, 1


def _positive(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return value


def _noop(message: str) -> None:
    """Progress sink for ``--quiet``: say nothing."""


def _report_progress(message: str) -> None:
    print(f"chief: bench: {message}", file=sys.stderr, flush=True)


def _bench(args: argparse.Namespace) -> int:
    """Measure the given folders and print the report in the chosen form."""
    progress = _noop if args.quiet else _report_progress
    report = run_benchmark(args.folders, args.runs, args.machine, progress, args.checker)
    if args.json:
        text = render_json(report)
    elif args.markdown:
        text = render_markdown(report)
    else:
        text = render_text(report)
    sys.stdout.write(text)
    sys.stdout.flush()
    return EXIT_OK if report.guards_passed else EXIT_FAILURE


def _add_options(parser: argparse.ArgumentParser) -> None:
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
    parser.add_argument(
        "--checker",
        type=Path,
        default=None,
        metavar="PATH",
        help="checker script to grade the outputs with (default: check.py next to chief.py; "
        "a script inside a data folder is never run unless named here)",
    )
    parser.add_argument("--quiet", action="store_true", help="no progress on standard error")
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument("--json", action="store_true", help="print the measurements as JSON")
    shape.add_argument(
        "--markdown", action="store_true", help="print the results table and method note"
    )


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
    _add_options(parser)
    parser.set_defaults(handler=_bench)
