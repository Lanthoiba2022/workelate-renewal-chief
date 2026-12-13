"""Advance the clock through one renewal and prove that replays are safe.

Three views of the same task, each a pure function returning plain data:

* :func:`timeline` walks the requests made about a task in time order. Each
  stop carries the answer, the records that became visible since the previous
  stop and, in plain words, what changed in responsibility, price, approval,
  delivery, next step and reminder.
* :func:`replay_twice` answers every request twice and shows that the second
  answer line is exactly the first and that no second reminder appears.
* :func:`live` starts from what existed at the first request, delivers every
  later record twice and shows that the answers reached that way, in order,
  out of order and after a corrected version of one record, equal the answers
  from loading everything at once.

Every stop is built through the request's own answer and evidence, so a label
can only draw on the organisation, room and instant the answer was allowed to
see. A refused request is reported as refused and nothing else. Every string
of the report is cleaned like all other record text. Nothing here writes to
the input, and nothing is sent, booked, signed or scheduled.

The work is split across :mod:`chief.replaying`; this module assembles the
report and runs the command.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

from chief import textsafe
from chief.engine import Engine, answer_line
from chief.replaying.common import (
    AREAS,
    REQUEST_LIMIT,
    SIMULATED_NOTICE,
    Drafter,
    Event,
    plain,
)
from chief.replaying.live import live, read_records
from chief.replaying.render import render
from chief.replaying.scene import Selection, requests, select
from chief.replaying.story import timeline
from chief.replaying.twice import replay_twice
from chief.timeutil import parse_instant

__all__ = [
    "AREAS",
    "REQUEST_LIMIT",
    "SIMULATED_NOTICE",
    "Selection",
    "add_parser",
    "answer_line",
    "build_report",
    "fingerprint",
    "live",
    "read_records",
    "render",
    "replay_twice",
    "requests",
    "run",
    "select",
    "timeline",
]

EXIT_OK, EXIT_FAILURE = 0, 1
_CHUNK = 1 << 20


def fingerprint(folder: Path) -> Dict[str, Any]:
    """Digest every data file of a folder, to show a run left the input alone."""
    digest = hashlib.sha256()
    count = 0
    for path in sorted(Path(folder).glob("*.jsonl")):
        digest.update(path.name.encode("utf-8") + b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
        digest.update(b"\0")
        count += 1
    return {"files": count, "sha256": digest.hexdigest()}


def _selection_view(engine: Engine, selection: Selection, stops: list) -> Dict[str, Any]:
    asked = requests(engine, selection)
    title = next((stop["task_title"] for stop in stops if stop["task_title"]), None)
    return dict(
        selection.to_dict(),
        requests=len(asked),
        task_title=title,
        replayed=len(stops),
        capped=len(asked) > len(stops),
        starts_on=textsafe.ist_day(parse_instant(asked[0]["at"])) if asked else None,
    )


def _proved(report: Mapping[str, Any]) -> bool:
    """Every proof the report carries passed; each computed its own verdict once."""
    return all(report[part]["passed"] for part in ("twice", "live") if part in report)


def build_report(
    engine: Engine,
    selection: Selection,
    twice: bool = False,
    records: Optional[Iterable[Event]] = None,
    drafter: Optional[Drafter] = None,
) -> Dict[str, Any]:
    """Assemble the timeline and, on request, the replay and live proofs.

    ``ok`` is false as soon as any proof fails. The task title appears only
    when at least one request was granted.
    """
    stops = timeline(engine, selection)
    report: Dict[str, Any] = {
        "simulated": True,
        "notice": SIMULATED_NOTICE,
        "selection": plain(_selection_view(engine, selection, stops)),
        "stops": stops,
    }
    if twice:
        report["twice"] = replay_twice(engine, selection, drafter)
    if records is not None:
        report["live"] = live(engine, selection, records)
    report["ok"] = _proved(report)
    return report


# --- command line ----------------------------------------------------------


def _wants_color(args: argparse.Namespace) -> bool:
    if args.no_color or args.json or "NO_COLOR" in os.environ:
        return False
    return sys.stdout.isatty()


def run(args: argparse.Namespace) -> int:
    """Replay one renewal of a folder; exit status 1 when a proof fails."""
    folder = Path(args.folder)
    before = fingerprint(folder)
    engine = Engine.from_folder(folder)
    selection = select(engine, question=args.question, task=args.task, viewer=args.viewer)
    records = read_records(folder) if args.live else None
    report = build_report(engine, selection, twice=args.twice, records=records)
    after = fingerprint(folder)
    report["input"] = dict(before, unchanged=before == after)
    report["ok"] = report["ok"] and before == after
    text = json.dumps(report, indent=2) if args.json else render(report, _wants_color(args))
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    return EXIT_OK if report["ok"] else EXIT_FAILURE


def add_parser(commands: Any) -> None:
    """Register the ``replay`` subcommand on a subparsers object."""
    parser = commands.add_parser(
        "replay",
        help="advance the clock through one renewal and prove replays are safe",
        description=(
            "Walk the requests made about one task in time order, showing what "
            "changed at each. Everything is simulated: nothing is sent, booked, "
            "signed or scheduled."
        ),
    )
    parser.add_argument("folder", type=Path, help="folder holding the questions and table files")
    chosen = parser.add_mutually_exclusive_group()
    chosen.add_argument(
        "--question", metavar="ID", help="replay this question's task, as its viewer sees it"
    )
    chosen.add_argument(
        "--task", metavar="ID", help="replay this task (default: the most asked-about task)"
    )
    parser.add_argument("--viewer", metavar="ID", help="only this viewer's requests")
    parser.add_argument(
        "--twice", action="store_true", help="answer every request twice and compare the bytes"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="deliver the room's later records one by one, twice, out of order and corrected",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--no-color", action="store_true", help="never colour the output")
    parser.set_defaults(handler=run)
