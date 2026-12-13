"""Cold runs: each approach in a fresh child process, timed and its memory read.

The modules needed to spawn processes (subprocess, threading) are imported
inside the functions that use them, so importing this module stays cheap.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from time import perf_counter_ns
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from chief.benchmark.results import (
    BASELINE,
    ENTRY,
    PATH_LIMIT,
    BenchError,
    Timing,
    maxrss_to_bytes,
    median,
    to_mib,
)
from chief.textsafe import clean

__all__ = [
    "APPROACHES",
    "CHILD_TIMEOUT_SECONDS",
    "ROOT",
    "interpreter_command",
    "measure_cold",
    "measure_floor",
    "run_child",
]

Progress = Callable[[str], None]

# name, label in the results table, interpreter arguments before the folder.
APPROACHES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    (BASELINE, "Baseline", ("-m", "chief.baseline")),
    (ENTRY, "Entry", ("-m", "chief", "run")),
)
_FLOOR_ARGUMENTS: Tuple[str, ...] = ("-c", "pass")

# The folder that holds the package and the repository's own checker.
# Children are started from it, so that ``-m`` finds the package whatever
# directory the benchmark itself was started from.
ROOT = Path(__file__).resolve().parent.parent.parent

CHILD_TIMEOUT_SECONDS = 900.0
_ERROR_READ_LIMIT = 64 * 1024


def interpreter_command(arguments: Sequence[str], folder: Optional[Path] = None) -> List[str]:
    """The command line that runs this interpreter with ``arguments``, then ``folder``."""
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
            # Bounded, so a child that floods its error stream is not read whole.
            return clean(handle.readline(_ERROR_READ_LIMIT), PATH_LIMIT)
    except OSError:
        return ""


def _spawn(command: Sequence[str], output: Path) -> Tuple[int, Optional[int], bool]:
    """Run a command under a watchdog; return (ns, peak bytes, whether it expired)."""
    import subprocess
    import threading

    running: List[Any] = []
    expired: List[bool] = []
    # Started before the clock so the timed span holds only the child itself.
    watchdog = threading.Timer(CHILD_TIMEOUT_SECONDS, _stop, (running, expired))
    with output.open("wb") as out, output.with_suffix(".err").open("wb") as err:
        watchdog.start()
        try:
            start = perf_counter_ns()
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(ROOT)
            )
            running.append(process)
            status, peak = _reap(process)
            elapsed = perf_counter_ns() - start
        finally:
            watchdog.cancel()
            _stop(running)
            for process in running:
                process.wait()
    if status != 0 and not expired:
        detail = _first_line(output.with_suffix(".err"))
        raise BenchError(f"exited with status {status}" + (f": {detail}" if detail else ""))
    return elapsed, peak, bool(expired)


def run_child(command: Sequence[str], output: Path, name: str) -> Tuple[int, Optional[int]]:
    """Run one command to completion, its output in a file; return (ns, peak bytes)."""
    try:
        elapsed, peak, expired = _spawn(command, output)
    except BenchError as error:
        raise BenchError(f"{name} {error}") from None
    if expired:
        raise BenchError(f"{name} did not finish within {CHILD_TIMEOUT_SECONDS:.0f} seconds")
    return elapsed, peak


def _timing(samples: Sequence[Tuple[int, Optional[int]]]) -> Timing:
    seconds = [elapsed / 1e9 for elapsed, _ in samples]
    peaks = [peak for _, peak in samples if peak is not None]
    return Timing(
        runs=len(samples),
        seconds_median=round(median(seconds), 6),
        seconds_min=round(min(seconds), 6),
        seconds_runs=tuple(round(value, 6) for value in seconds),
        peak_mib=round(to_mib(max(peaks)), 2) if len(peaks) == len(samples) else None,
    )


def measure_floor(runs: int, workdir: Path) -> Timing:
    """Time an interpreter that starts and does nothing, the same way."""
    command = interpreter_command(_FLOOR_ARGUMENTS)
    output = workdir / "floor.out"
    return _timing([run_child(command, output, "the bare interpreter") for _ in range(runs)])


def measure_cold(folder: Path, runs: int, workdir: Path, progress: Progress) -> Dict[str, Timing]:
    """Run both approaches ``runs`` times, alternately so drift is shared."""
    samples: Dict[str, List[Tuple[int, Optional[int]]]] = {name: [] for name, _, _ in APPROACHES}
    for index in range(runs):
        for name, label, arguments in APPROACHES:
            progress(f"{label.lower()} run {index + 1} of {runs}")
            output = workdir / f"{name}.jsonl"
            samples[name].append(run_child(interpreter_command(arguments, folder), output, label))
    return {name: _timing(taken) for name, taken in samples.items()}
