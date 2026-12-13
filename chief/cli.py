"""Command-line interface.

``run`` writes one JSON object per question and nothing else on standard
output, so the result can be piped straight into a checker. Rows that cannot
be read are skipped, and one warning line on standard error says how many;
``--strict`` makes the first of them an error instead. Problems that leave
nothing to answer from (a missing folder or file, a file that is not UTF-8)
are reported in one line on standard error with exit status 2.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import stat
import sys
from pathlib import Path
from typing import Any, Callable, FrozenSet, Optional, Sequence, Tuple

from chief import __version__
from chief.engine import QUESTIONS_FILE, Engine
from chief.records import TABLES
from chief.store import DataError

__all__ = ["build_parser", "main"]

_FOLDER_HELP = f"folder holding {QUESTIONS_FILE} and the table files"

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


_INPUT_FILES: Tuple[str, ...] = tuple(f"{table}.jsonl" for table in TABLES) + (QUESTIONS_FILE,)


def _identity(path: str) -> Optional[Tuple[int, int]]:
    """Device and inode of an existing path, so that two spellings compare equal."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_dev, found.st_ino


def _output_target(output: Path, folder: Path) -> str:
    """Resolve where answers will be written, refusing anywhere that holds input.

    Symbolic links are followed first, so a link cannot smuggle the answers
    onto an input table. Folders are compared by device and inode as well as
    by name, which also covers case-insensitive file systems.
    """
    target = os.path.realpath(output)
    data = os.path.realpath(folder)
    inputs = {os.path.realpath(os.path.join(folder, name)) for name in _INPUT_FILES}
    data_identity = _identity(data)
    input_identities: FrozenSet[Optional[Tuple[int, int]]] = frozenset(
        _identity(path) for path in inputs
    ) - {None}
    refused = target in inputs or _identity(target) in input_identities
    parent = target
    while not refused:
        refused = parent == data or (
            data_identity is not None and _identity(parent) == data_identity
        )
        above = os.path.dirname(parent)
        if above == parent:
            break
        parent = above
    if refused:
        raise DataError(
            f"refusing to write answers to {output}: it is an input file or inside the data folder"
        )
    if os.path.isdir(target):
        raise DataError(f"cannot write answers to {output}: it is a directory")
    if not os.path.isdir(os.path.dirname(target)):
        raise DataError(f"cannot write answers to {output}: no such directory")
    return target


def _write(target: str, text: str) -> None:
    """Put ``text`` at ``target`` whole or not at all.

    A regular file is written beside the target and renamed over it, so a
    failure part-way leaves no partial file and the old one intact. Anything
    else that already exists there, such as a pipe or ``/dev/null``, cannot be
    renamed over and is written to directly.
    """
    if os.path.exists(target) and not os.path.isfile(target):
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return
    if os.path.exists(target):
        mode = stat.S_IMODE(os.stat(target).st_mode)
    else:
        mask = os.umask(0)
        os.umask(mask)
        mode = 0o666 & ~mask
    # Imported here: it is slow to load, and only this path needs it.
    import tempfile

    directory, name = os.path.split(target)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _warn(engine: Engine) -> None:
    """Say on standard error, in one line, how many rows could not be read."""
    summary = engine.report.summary()
    if summary is not None:
        print(f"chief: warning: {_one_line(summary)}", file=sys.stderr)


def _run(args: argparse.Namespace) -> int:
    """Answer every question of a folder as JSON Lines."""
    target = None if args.output is None else _output_target(args.output, args.folder)
    engine = Engine.from_folder(args.folder, strict=args.strict)
    # Everything is rendered before anything is written, so a failure part-way
    # can never leave a truncated answer file behind.
    text = "".join(engine.lines())
    if target is None:
        sys.stdout.write(text)
        # Flush here so a closed pipe is reported now, not at interpreter exit.
        sys.stdout.flush()
    else:
        _write(target, text)
    _warn(engine)
    return EXIT_OK


def _inspect(args: argparse.Namespace) -> int:
    """Print how many records each table of a folder holds."""
    engine = Engine.from_folder(args.folder)
    counts = dict(engine.store.counts(), questions=len(engine.questions))
    width = max(len(name) for name in counts)
    for name, count in counts.items():
        print(f"{name:<{width}}  {count:>7}")
    print(f"organisations: {len(engine.store.orgs())}, rooms: {engine.store.room_count()}")
    _warn(engine)
    return EXIT_OK


def _add_run(commands: Any) -> None:
    parser = commands.add_parser(
        "run",
        help="answer every question in a data folder",
        description="Answer every question in a data folder as JSON Lines.",
    )
    parser.add_argument("folder", type=Path, help=_FOLDER_HELP)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        metavar="FILE",
        help="write here instead of standard output; never inside the data folder",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="stop at the first unreadable row instead of skipping it with a warning",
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


# One registrar per built-in subcommand; a new command is one function and one entry.
_COMMANDS: Tuple[Callable[[Any], None], ...] = (_add_run, _add_inspect)

# Heavier subcommands live in their own modules, each exposing ``add_parser``.
# They are imported only when asked for, so a plain ``run`` does not pay for them.
_EXTENSIONS: Tuple[Tuple[str, str, str], ...] = (
    ("explain", "chief.explain", "explain one answer with its evidence and prepared drafts"),
    ("replay", "chief.replay", "advance the clock through one renewal and prove replays are safe"),
    ("bench", "chief.bench", "measure the engine against the unindexed baseline"),
)


def _requested_command(argv: Sequence[str]) -> Optional[str]:
    """Return the subcommand named on the command line, if there is one."""
    return next((item for item in argv if not item.startswith("-")), None)


def build_parser(command: Optional[str] = None) -> argparse.ArgumentParser:
    """Build the argument parser; each subcommand sets its own ``handler``.

    With ``command`` given, only that extension module is imported; the others
    are listed by name so that help and error messages stay complete.
    """
    parser = argparse.ArgumentParser(
        prog="chief",
        description="Offline, deterministic answers to renewal questions.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.required = True
    for register in _COMMANDS:
        register(commands)
    for name, module, summary in _EXTENSIONS:
        if command is None or command == name:
            importlib.import_module(module).add_parser(commands)
        else:
            commands.add_parser(name, help=summary)
    return parser


# Error text can quote record values; keep the line short enough to read.
_ERROR_LIMIT = 300


def _one_line(detail: str) -> str:
    """Return ``detail`` on one line, shortened to ``_ERROR_LIMIT`` characters."""
    text = " ".join(detail.split())
    if len(text) <= _ERROR_LIMIT:
        return text
    hidden = len(text) - _ERROR_LIMIT
    return f"{text[:_ERROR_LIMIT]}... ({hidden} more characters)"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line and return the process exit status."""
    arguments = sys.argv[1:] if argv is None else list(argv)
    args = build_parser(_requested_command(arguments)).parse_args(arguments)
    try:
        return args.handler(args)
    except DataError as error:
        print(f"chief: error: {_one_line(str(error))}", file=sys.stderr)
    except BrokenPipeError:
        # The reader went away (for example ``| head``). Point stdout at the
        # null device so the interpreter's exit-time flush stays quiet.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_FAILURE
    except OSError as error:
        detail = error.strerror or str(error)
        if error.filename is not None:
            detail = f"{detail}: {error.filename}"
        print(f"chief: error: {_one_line(detail)}", file=sys.stderr)
    return EXIT_USAGE
