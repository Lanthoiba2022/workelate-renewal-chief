"""One answer, explained to the person who asked: the ``explain`` command.

:func:`explain` turns an answer and its evidence trace into plain data: the
verdict on the buses, the reservation and the price as two separate matters,
who has to do what now, the records behind each claim, the records that were
set aside, and the wording prepared for review. :func:`render` turns that
data into text for a terminal. Keeping the two apart lets any other front end
read the same data. The work is done in :mod:`chief.explaining`; this module
is the public entry point and the command line.

A viewer without a current grant gets one sentence and nothing about the
task. Everything shown is a proposal. Nothing is sent, booked, signed or
scheduled.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from chief.engine import QUESTIONS_FILE, Engine
from chief.explaining.case import ID_LIMIT
from chief.explaining.model import NO_ACCESS, NO_AUTHORITY, explain, find_question
from chief.explaining.render import render
from chief.textsafe import clean

__all__ = ["NO_ACCESS", "NO_AUTHORITY", "add_parser", "explain", "find_question", "render", "run"]

EXIT_OK = 0
EXIT_USAGE = 2


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or "NO_COLOR" in os.environ:
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _write(text: str) -> None:
    """Write text, replacing what the terminal's encoding cannot express."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(text.encode(encoding, errors="replace").decode(encoding))
    sys.stdout.flush()


def run(args: argparse.Namespace) -> int:
    """Explain one question of a data folder as text or JSON."""
    engine = Engine.from_folder(args.folder)
    question = find_question(engine, args.question_id)
    if question is None:
        shown = clean(args.question_id, ID_LIMIT)
        print(f"chief: error: unknown question id: {shown}", file=sys.stderr)
        return EXIT_USAGE
    explanation = explain(engine, question)
    if args.as_json:
        _write(json.dumps(explanation, indent=2) + "\n")
    else:
        _write(render(explanation, color=_use_color(args)))
    return EXIT_OK


def add_parser(commands: Any) -> None:
    """Register the ``explain`` subcommand on a set of subparsers."""
    parser = commands.add_parser(
        "explain",
        help="explain one answer with its evidence and prepared drafts",
        description=(
            "Explain the answer to one question in plain words, with the record "
            "behind each claim. Drafts are simulated: nothing is ever sent."
        ),
    )
    parser.add_argument(
        "folder", type=Path, help=f"folder holding {QUESTIONS_FILE} and the table files"
    )
    parser.add_argument("question_id", help="id of the question to explain")
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="print the explanation as JSON"
    )
    parser.add_argument("--no-color", action="store_true", help="never colour the output")
    parser.set_defaults(handler=run)
