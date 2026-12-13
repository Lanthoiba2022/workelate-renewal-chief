"""Command-line interface.

``run`` writes one JSON object per question and nothing else on standard
output, so the result can be piped straight into a checker. Problems with the
input are reported in one line on standard error with exit status 2.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Tuple

from chief import __version__
from chief.engine import QUESTIONS_FILE, Engine
from chief.store import DataError

__all__ = ["build_parser", "main"]

_FOLDER_HELP = f"folder holding {QUESTIONS_FILE} and the table files"

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


def _run(args: argparse.Namespace) -> int:
    """Answer every question of a folder as JSON Lines."""
    engine = Engine.from_folder(args.folder)
    # Everything is rendered before anything is written, so a failure part-way
    # can never leave a truncated answer file behind.
    lines = [
        json.dumps({"q": question_id, **groups}, separators=(",", ":"))
        for question_id, groups in engine.answer_all()
    ]
    text = "".join(line + "\n" for line in lines)
    if args.output is None:
        sys.stdout.write(text)
        # Flush here so a closed pipe is reported now, not at interpreter exit.
        sys.stdout.flush()
    else:
        with open(args.output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return EXIT_OK


def _inspect(args: argparse.Namespace) -> int:
    """Print how many records each table of a folder holds."""
    engine = Engine.from_folder(args.folder)
    counts = dict(engine.store.counts(), questions=len(engine.questions))
    width = max(len(name) for name in counts)
    for name, count in counts.items():
        print(f"{name:<{width}}  {count:>7}")
    print(f"organisations: {len(engine.store.orgs())}, rooms: {engine.store.room_count()}")
    return EXIT_OK


def _add_run(commands: Any) -> None:
    parser = commands.add_parser(
        "run",
        help="answer every question in a data folder",
        description="Answer every question in a data folder as JSON Lines.",
    )
    parser.add_argument("folder", type=Path, help=_FOLDER_HELP)
    parser.add_argument(
        "-o", "--output", type=Path, metavar="FILE", help="write here instead of standard output"
    )
    parser.set_defaults(handler=_run)


def _add_inspect(commands: Any) -> None:
    parser = commands.add_parser(
        "inspect",
        help="show how many records each table holds",
        description="Show how many records each table of a data folder holds.",
    )
    parser.add_argument("folder", type=Path, help=_FOLDER_HELP)
    parser.set_defaults(handler=_inspect)


# One registrar per subcommand; a new command is one function and one entry.
_COMMANDS: Tuple[Callable[[Any], None], ...] = (_add_run, _add_inspect)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser; each subcommand sets its own ``handler``."""
    parser = argparse.ArgumentParser(
        prog="chief",
        description="Offline, deterministic answers to renewal questions.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.required = True
    for register in _COMMANDS:
        register(commands)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line and return the process exit status."""
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except DataError as error:
        print(f"chief: error: {error}", file=sys.stderr)
    except BrokenPipeError:
        # The reader went away (for example ``| head``). Point stdout at the
        # null device so the interpreter's exit-time flush stays quiet.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_FAILURE
    except OSError as error:
        detail = error.strerror or str(error)
        if error.filename is not None:
            detail = f"{detail}: {error.filename}"
        print(f"chief: error: {detail}", file=sys.stderr)
    return EXIT_USAGE
