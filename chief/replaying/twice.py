"""Answering every request twice, and what the second answer is allowed to change.

The compared text is :func:`chief.engine.answer_line`, the very line the
answer file holds, so "the same bytes" means the same output.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from chief import rules
from chief.engine import GROUPS, Engine, answer_line
from chief.replaying.common import (
    FOLLOWUP,
    NEXT,
    Answer,
    Drafter,
    Question,
    digest,
    plain,
    refused,
    when,
)
from chief.replaying.scene import Selection, replayed
from chief.simulator import Outbox, ReminderBook
from chief.timeutil import format_ist, parse_instant

__all__ = ["replay_twice"]


def _recompute(engine: Engine, question: Question) -> Answer:
    """Work an answer out from the records again, bypassing anything remembered."""
    task = engine.store.task(question["org"], question["task"])
    snapshot = rules.open_snapshot(
        engine.store, task, question["viewer"], parse_instant(question["at"])
    )
    if snapshot is None:
        return dict.fromkeys(GROUPS)
    return rules.decide(snapshot).shape()


def _effect(
    question: Question,
    groups: Answer,
    book: ReminderBook,
    outbox: Outbox,
    drafter: Optional[Drafter],
) -> str:
    """Apply one answer's proposal to the simulated book and outbox."""
    org, task = question["org"], question["task"]
    change = book.apply(org, task, groups[NEXT], groups[FOLLOWUP])
    if drafter is not None and not refused(groups):
        outbox.settle(org, task, drafter(question, groups))
    return change.effect


def _room_version(engine: Engine, question: Question) -> int:
    task = engine.store.task(question["org"], question["task"])
    return 0 if task is None else engine.store.version(task.org, task.room)


def _prove(
    engine: Engine,
    question: Question,
    sinks: Tuple[ReminderBook, Outbox],
    drafter: Optional[Drafter],
    start: int,
) -> Dict[str, Any]:
    """Answer one request twice and record what the second answer changed."""
    book, outbox = sinks
    org, task = question["org"], question["task"]
    version = _room_version(engine, question)
    first = engine.answer(question)
    effects = [_effect(question, first, book, outbox, drafter)]
    second = engine.answer(question)
    effects.append(_effect(question, second, book, outbox, drafter))
    line, again = answer_line(question["id"], first), answer_line(question["id"], second)
    fresh = answer_line(question["id"], _recompute(engine, question))
    instant, denied = parse_instant(question["at"]), refused(first)
    return {
        "question": question["id"],
        "instant": format_ist(instant),
        "clock": when(instant, start),
        "refused": denied,
        "identical": line == again == fresh,
        # The room did not move between the two answers, so the engine's
        # memory, keyed on the room's version, served the second one.
        "served_from_memory": version == _room_version(engine, question) and first == second,
        "bytes": len(line.encode("utf-8")),
        "sha256": digest(line),
        "reminders_visible": None if denied else book.visible_count(org, task),
        "reminder_effects": None if denied else effects,
        "drafts_held": None if denied or drafter is None else outbox.held_count(org, task),
    }


def _store_state(engine: Engine, selection: Selection) -> Tuple[Any, ...]:
    """What a write to the store would disturb: record counts and the room version."""
    task = engine.store.task(selection.org, selection.task)
    version = 0 if task is None else engine.store.version(task.org, task.room)
    return (sorted(engine.store.counts().items()), version)


def replay_twice(
    engine: Engine, selection: Selection, drafter: Optional[Drafter] = None
) -> Dict[str, Any]:
    """Answer every replayed request of the selection twice and report what that proves.

    Each proof compares three renderings of the answer line: the first, the
    replay and one worked out from the records again. Both passes are applied
    to one simulated reminder book, and to one outbox when ``drafter``
    supplies the drafts an answer calls for, so a second reminder or draft
    would show. ``passed`` is the verdict of the whole proof.
    """
    sinks = (ReminderBook(), Outbox())
    before = _store_state(engine, selection)
    asked = replayed(engine, selection)
    start = parse_instant(asked[0]["at"]) if asked else 0
    proofs = [_prove(engine, question, sinks, drafter, start) for question in asked]
    book, outbox = sinks
    report = {
        "simulated": True,
        "requests": len(proofs),
        "all_identical": all(proof["identical"] for proof in proofs),
        "at_most_one_reminder": all((proof["reminders_visible"] or 0) <= 1 for proof in proofs),
        "reminder_log": [change.to_dict() for change in book.log],
        "repeats_ignored": book.repeats,
        "reminders_visible_at_end": book.visible_count(selection.org, selection.task),
        "drafts_held_at_end": None if drafter is None else outbox.held_count(),
        "drafts_sent": outbox.sent_count,
        "store_unchanged": before == _store_state(engine, selection),
        "proofs": proofs,
    }
    report["passed"] = (
        report["all_identical"] and report["at_most_one_reminder"] and report["store_unchanged"]
    )
    return plain(report)
