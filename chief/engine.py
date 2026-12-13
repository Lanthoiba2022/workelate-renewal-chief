"""The engine: answers questions, takes in live records, reuses what it can.

An answer depends only on the question and on the state of one room, so it is
remembered against that room's version. Replaying an unchanged request costs
a dictionary lookup, and a new record discards only the answers of the room it
touched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from chief import evidence, rules
from chief.rules import GROUPS
from chief.records import TASKS
from chief.store import DUPLICATE, Change, DataError, Store, read_jsonl
from chief.timeutil import parse_instant
from chief.trace import Trace

__all__ = ["GROUPS", "Engine", "answer_line"]

Answer = Dict[str, Optional[Dict[str, Any]]]
Question = Dict[str, str]

QUESTIONS_FILE = "questions.jsonl"
_QUESTION_FIELDS = ("id", "org", "viewer", "task", "at")

# Far more identities than any one dataset asks about; the bound only stops a
# long-lived process that probes endless instants from growing without limit.
_MEMO_LIMIT = 1 << 16


def _identity(question: Mapping[str, Any]) -> Tuple[str, str, str, int]:
    """Return what an answer depends on: organisation, viewer, task, instant."""
    try:
        org, viewer, task, at = (
            question["org"],
            question["viewer"],
            question["task"],
            question["at"],
        )
    except (KeyError, TypeError):
        raise DataError("a question needs org, viewer, task and at") from None
    if type(org) is not str or type(viewer) is not str or type(task) is not str:
        raise DataError("question org, viewer and task must be strings")
    try:
        return org, viewer, task, parse_instant(at)
    except ValueError as error:
        raise DataError(f"question field 'at': {error}") from None


def _question(record: Mapping[str, Any]) -> Question:
    """Validate a question record and keep only the fields that matter."""
    for field in _QUESTION_FIELDS:
        value = record.get(field)
        if type(value) is not str or not value:
            raise DataError(f"field '{field}' must be a non-empty string")
    _identity(record)
    text = record.get("text")
    question = {field: record[field] for field in _QUESTION_FIELDS}
    question["text"] = text if type(text) is str else ""
    return question


def _load_questions(path: Path) -> List[Question]:
    """Read the questions in file order, dropping exact replays of an id."""
    if not path.is_file():
        raise DataError(f"missing questions file: {path}")
    questions: List[Question] = []
    seen: Dict[str, Question] = {}
    for line_no, record in read_jsonl(path):
        try:
            question = _question(record)
        except DataError as error:
            raise DataError(f"{path.name}:{line_no}: {error}") from None
        earlier = seen.get(question["id"])
        if earlier is None:
            seen[question["id"]] = question
            questions.append(question)
        elif _identity(earlier) != _identity(question):
            raise DataError(
                f"{path.name}:{line_no}: question id {question['id']!r} "
                "is reused for a different question"
            )
    return questions



def answer_line(question_id: str, groups: Mapping[str, Any]) -> str:
    """Render one answer exactly as the answer file holds it, newline included.

    The single definition of the output format, so every command that writes
    or compares answers agrees on the bytes.
    """
    return json.dumps({"q": question_id, **groups}, separators=(",", ":")) + "\n"

class Engine:
    """Answers renewal questions from a :class:`Store` of records."""

    __slots__ = ("store", "questions", "_instants", "_by_task", "_memo")

    def __init__(self, store: Store, questions: Iterable[Mapping[str, Any]] = ()) -> None:
        self.store = store
        self.questions: List[Question] = []
        self._instants: List[int] = []
        self._by_task: Dict[Tuple[str, str], List[int]] = {}
        self._memo: Dict[Tuple[str, str, str, int], Tuple[Optional[str], int, Answer]] = {}
        self._adopt(_question(record) for record in questions)

    def _adopt(self, questions: Iterable[Question]) -> None:
        """Append questions that have already been validated, and index them."""
        for question in questions:
            self._by_task.setdefault((question["org"], question["task"]), []).append(
                len(self.questions)
            )
            self.questions.append(question)
            self._instants.append(parse_instant(question["at"]))

    @classmethod
    def from_folder(cls, folder: Path) -> "Engine":
        """Load the records and questions of one data folder."""
        folder = Path(folder)
        engine = cls(Store.from_folder(folder))
        # The loader validates each line as it reads, with its line number.
        engine._adopt(_load_questions(folder / QUESTIONS_FILE))
        return engine

    def answer(self, question: Mapping[str, Any], trace: Optional[Trace] = None) -> Answer:
        """Return the five decision groups for one question.

        All five are ``None`` when the viewer holds no current grant for the
        task's room; the trace then says only that access was refused. The
        returned mapping is shared with later replays of the same request and
        must be treated as read-only. With a ``trace`` the answer is always
        worked out afresh so the evidence behind it can be collected.
        """
        key = _identity(question)
        org, viewer, task_id, now = key
        task = self.store.task(org, task_id)
        room = None if task is None else task.room
        version = 0 if room is None else self.store.version(org, room)
        held = self._memo.get(key)
        if held is not None and (held[0] != room or held[1] != version):
            held = None
        if held is not None and trace is None:
            return held[2]
        snapshot = rules.open_snapshot(self.store, task, viewer, now)
        if snapshot is None:
            groups: Answer = dict.fromkeys(GROUPS)
            if trace is not None:
                evidence.record_refusal(trace)
        else:
            decisions = rules.decide(snapshot)
            groups = decisions.shape()
            if trace is not None:
                evidence.record_decisions(trace, snapshot, decisions)
        if held is not None:
            # Traced replay of a remembered request: keep handing out the one
            # object callers already hold.
            return held[2]
        if len(self._memo) >= _MEMO_LIMIT and key not in self._memo:
            self._memo.clear()
        self._memo[key] = (room, version, groups)
        return groups

    def answer_all(self) -> Iterator[Tuple[str, Answer]]:
        """Yield ``(question id, groups)`` for every loaded question, in file order."""
        for question in self.questions:
            yield question["id"], self.answer(question)

    def apply(self, table: str, record: Mapping[str, Any]) -> Change:
        """Take in one live record.

        Nothing is recomputed here. The change moves the version of the room
        it touches, which is what retires that room's remembered answers; a
        duplicate moves nothing.
        """
        return self.store.ingest(table, record)

    def affected(self, change: Change) -> List[Question]:
        """Return the loaded questions whose answer the change may alter.

        Those are the questions of the same organisation, asked about a task
        in the changed room (any room, when the change is not confined to
        one), at or after the instant the change takes effect. A duplicate
        affects none.
        """
        if change.status == DUPLICATE:
            return []
        if change.room is None:
            positions: Iterable[int] = (
                position
                for position, question in enumerate(self.questions)
                if question["org"] == change.org
            )
        else:
            room = self.store.room(change.org, change.room)
            tasks = room.timeline(TASKS) if room is not None else None
            positions = sorted(
                position
                for task in (tasks.rows if tasks is not None else ())
                for position in self._by_task.get((change.org, task.id), ())
            )
        return [
            self.questions[position]
            for position in positions
            if change.applies_at(self._instants[position])
        ]
