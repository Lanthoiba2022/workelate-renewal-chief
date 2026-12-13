"""Correctness guards: the two approaches must agree, and the checker grades them.

The checker is the repository's own ``check.py``, next to ``chief.py``, or a
file the operator names explicitly. It is never looked for in or above a data
folder: a downloaded dataset could ship a script of its own, and running it
would both execute its code and report whatever score it chose to print.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

from chief.benchmark.cold import ROOT, interpreter_command
from chief.benchmark.results import TEXT_LIMIT, CheckerResult, OutputGuard
from chief.store import read_jsonl
from chief.textsafe import clean

__all__ = ["DEFAULT_CHECKER", "compare_outputs", "grade"]

DEFAULT_CHECKER = ROOT / "check.py"

_CHECKER_TIMEOUT_SECONDS = 120.0
_CHECKS_FILE = "checks.jsonl"
# The published answer format leaves the order of this one list free.
_ORDER_FREE_FIELD = "riders"
_SHOWN_DIFFERENCES = 5

# Every quantifier is bounded, so matching is linear.
_SCORE = re.compile(
    r"Correct groups ([0-9]{1,12})/([0-9]{1,12}) \| "
    r"([0-9]{1,6}(?:\.[0-9]{1,6})?)/([0-9]{1,6})"
)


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


def compare_outputs(first: Path, second: Path) -> OutputGuard:
    """Compare two output files question by question."""
    ours, theirs = _read_answers(first), _read_answers(second)
    asked = ours.keys() | theirs.keys()
    differing = sorted(
        question_id
        for question_id in asked
        if question_id not in ours
        or question_id not in theirs
        or ours[question_id] != theirs[question_id]
    )
    return OutputGuard(
        identical=not differing,
        byte_identical=first.read_bytes() == second.read_bytes(),
        questions_compared=len(asked),
        differing_questions=tuple(
            clean(item, TEXT_LIMIT) for item in differing[:_SHOWN_DIFFERENCES]
        ),
    )


def _unmeasured(note: str) -> CheckerResult:
    return CheckerResult(False, None, None, None, None, None, note)


def _run_checker(checker: Path, folder: Path, output: Path) -> Any:
    """Run the checker on one output file; ``None`` if it ran out of time."""
    import subprocess

    # Isolated mode: no environment variables, user site or script directory
    # on the import path; the checker's working directory is the scratch one.
    command = interpreter_command(
        ("-I", str(checker), folder.name, folder.parent.name, str(output))
    ) + ["--data", str(folder.parent.parent)]
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_CHECKER_TIMEOUT_SECONDS,
            cwd=str(output.parent),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None


def grade(folder: Path, output: Path, checker: Optional[Path] = None) -> CheckerResult:
    """Score an output file with the repository's checker, or the one given.

    The checker runs as a child process and is only ever given the folder's
    own fingerprints. Without fingerprints or a checker, or when the checker
    cannot grade this folder, the result says "not measured" and why.
    """
    folder, output = Path(folder).resolve(), Path(output).resolve()
    script = DEFAULT_CHECKER if checker is None else Path(checker).resolve()
    if not (folder / _CHECKS_FILE).is_file():
        return _unmeasured(f"no {_CHECKS_FILE} in the data folder")
    if not script.is_file():
        which = "the repository's check.py" if checker is None else "the checker given"
        return _unmeasured(f"{which} was not found")
    done = _run_checker(script, folder, output)
    if done is None:
        return _unmeasured("the checker did not finish in time")
    match = _SCORE.search(done.stdout.decode("utf-8", "replace"))
    if match is None:
        return _unmeasured(f"the checker gave no score (exit status {done.returncode})")
    correct, total, points, out_of = match.groups()
    return CheckerResult(
        True, float(points), float(out_of), int(correct), int(total), done.returncode == 0, ""
    )
