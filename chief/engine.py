"""The engine: answers questions, takes in live records, reuses what it can.

An answer depends only on the question and on the state of one room, so it is
remembered against that room's version. Replaying an unchanged request costs
a dictionary lookup and a copy, and a new record discards only the answers of
the room it touched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from chief import evidence, rules
from chief.rules import GROUPS
from chief.records import TASKS
from chief.store import UNCHANGED, Change, DataError, LoadReport, Store, read_jsonl
from chief.timeutil import parse_instant
from chief.trace import Trace

__all__ = ["GROUPS", "Engine", "answer_line"]

Answer = Dict[str, Optional[Dict[str, Any]]]
Question = Dict[str, str]
# A loaded question line: its id, and the question, or ``None`` when the line
# has a usable id but some other field cannot be read.
Entry = Tuple[str, Optional[Question]]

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


def _unreadable_key(record: Mapping[str, Any]) -> Tuple[str, str]:
    """What an unanswerable question line asks, for spotting an exact replay of it."""
    asked = [record.get(field) for field in _QUESTION_FIELDS[1:]]
    return ("unreadable", json.dumps(asked, sort_keys=True))


def _load_questions(path: Path, report: Optional[LoadReport] = None) -> List[Entry]:
    """Read the question lines in file order, dropping exact replays of an id.

    Without a ``report`` any unreadable line is a :class:`DataError`. With
    one, a line whose id can be read but whose other fields cannot stays in
    place to be answered with nulls, so every id still gets its line; a line
    without a usable id is skipped. Both are counted in the report. An id
    reused for a different question is an error either way, because no one
    could tell which answer belongs to it.
    """
    if not path.is_file():
        raise DataError(f"missing questions file: {path}")
    entries: List[Entry] = []
    seen: Dict[str, Tuple[Any, ...]] = {}
    for line_no, record in read_jsonl(path, report):
        where = f"{path.name}:{line_no}"
        question: Optional[Question]
        try:
            question = _question(record)
        except DataError as error:
            if report is None:
                raise DataError(f"{where}: {error}") from None
            question_id = record.get("id")
            if type(question_id) is not str or not question_id:
                report.add(where, f"{error}; the question has no usable id and is skipped")
                continue
            report.add(where, f"{error}; answered with nulls")
            question, key = None, _unreadable_key(record)
        else:
            question_id, key = question["id"], _identity(question)
        earlier = seen.get(question_id)
        if earlier is None:
            seen[question_id] = key
            entries.append((question_id, question))
        elif earlier != key:
            raise DataError(
                f"{where}: question id {question_id!r} is reused for a different question"
            )
    return entries


def _fresh(groups: Answer) -> Answer:
    """A copy of an answer that shares nothing mutable with the remembered one."""
    copy: Answer = {}
    for name, group in groups.items():
        if group is None:
            copy[name] = None
            continue
        group = dict(group)
        riders = group.get("riders")
        if riders is not None:
            group["riders"] = list(riders)
        copy[name] = group
    return copy


def answer_line(question_id: str, groups: Mapping[str, Any]) -> str:
    """Render one answer exactly as the answer file holds it, newline included.

    The single definition of the output format, so every command that writes
    or compares answers agrees on the bytes.
    """
    return json.dumps({"q": question_id, **groups}, separators=(",", ":")) + "\n"


class Engine:
    """Answers renewal questions from a :class:`Store` of records."""

    __slots__ = ("store", "questions", "_order", "_instants", "_by_task", "_memo")

    def __init__(self, store: Store, questions: Iterable[Mapping[str, Any]] = ()) -> None:
        self.store = store
        # Answerable questions only; ``_order`` also keeps the unanswerable
        # lines of a folder, in file order, for ``answer_all``.
        self.questions: List[Question] = []
        self._order: List[Tuple[str, Optional[int]]] = []
        self._instants: List[int] = []
        self._by_task: Dict[Tuple[str, str], List[int]] = {}
        self._memo: Dict[Tuple[str, str, str, int], Tuple[Optional[str], int, Answer]] = {}
        self._adopt((question["id"], question) for question in map(_question, questions))

    def _adopt(self, entries: Iterable[Entry]) -> None:
        """Append question lines that have already been validated, and index them."""
        for question_id, question in entries:
            if question is None:
                self._order.append((question_id, None))
                continue
            position = len(self.questions)
            self._by_task.setdefault((question["org"], question["task"]), []).append(position)
            self.questions.append(question)
            self._instants.append(parse_instant(question["at"]))
            self._order.append((question_id, position))

    @classmethod
    def from_folder(cls, folder: Path, strict: bool = False) -> "Engine":
        """Load the records and questions of one data folder.

        Unreadable rows are skipped and counted in ``report`` unless
        ``strict``, when the first one is a :class:`DataError`.
        """
        folder = Path(folder)
        store = Store.from_folder(folder, strict=strict)
        engine = cls(store)
        # The loader validates each line as it reads, with its line number.
        report = None if strict else store.report
        engine._adopt(_load_questions(folder / QUESTIONS_FILE, report))
        return engine

    @property
    def report(self) -> LoadReport:
        """Rows of the folder that could not be read, questions included."""
        return self.store.report

    def answer(self, question: Mapping[str, Any], trace: Optional[Trace] = None) -> Answer:
        """Return the five decision groups for one question.

        All five are ``None`` when the viewer holds no current grant for the
        task's room; the trace then says only that access was refused. Each
        call returns a new mapping the caller may change freely; the
        remembered answer behind it is never handed out. With a ``trace`` the
        answer is always worked out afresh so the evidence behind it can be
        collected.
        """
        return _fresh(self._shared(question, trace))

    def _shared(self, question: Mapping[str, Any], trace: Optional[Trace] = None) -> Answer:
        """The answer as remembered, shared between calls: never to be handed out."""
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
            # Traced replay of a remembered request: the trace was the point.
            return held[2]
        if len(self._memo) >= _MEMO_LIMIT and key not in self._memo:
            self._memo.clear()
        self._memo[key] = (room, version, groups)
        return groups

    def answer_all(self) -> Iterator[Tuple[str, Answer]]:
        """Yield ``(question id, groups)`` for every loaded question line, in file order.

        A line that could not be read but has a usable id gets five nulls.
        """
        for question_id, position in self._order:
            if position is None:
                yield question_id, dict.fromkeys(GROUPS)
            else:
                yield question_id, self.answer(self.questions[position])

    def lines(self) -> Iterator[str]:
        """Yield every answer line of :meth:`answer_all`, rendered, in file order.

        Rendering reads the remembered answers directly, so nothing is copied.
        """
        nulls: Answer = dict.fromkeys(GROUPS)
        for question_id, position in self._order:
            if position is None:
                yield answer_line(question_id, nulls)
            else:
                yield answer_line(question_id, self._shared(self.questions[position]))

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
        or a superseded version affects none.
        """
        if change.status in UNCHANGED:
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
