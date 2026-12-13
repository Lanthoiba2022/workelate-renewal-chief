"""Later records delivered one at a time: twice, out of order, and corrected.

A second engine starts from everything except the selected room's records
after the first request. Each of those is then delivered in time order,
twice, and only the answers the engine reports as affected are worked out
again. That the published answers still equal a full load at the end shows
nothing stale was left behind. The same holds when the records arrive in
other orders, and when one of them is later delivered again in a corrected
version that replaces the first.

Only deliveries a granted request in the replay could see are described.
The others are made in exactly the same way but never listed or counted, so
the report does not reveal that they exist.
"""

from __future__ import annotations

import json

from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from chief.engine import Engine, answer_line
from chief.records import HANDOFF_TABLE, MAIL_TABLE, TABLES
from chief.replaying.common import Event, Question, digest, instant_of, plain, when
from chief.replaying.scene import Scene, Selection, label, walk
from chief.store import DUPLICATE, UNCHANGED, DataError, Store, read_jsonl
from chief.timeutil import format_ist, parse_instant

__all__ = [
    "BATCHED_NOTICE",
    "CORRECTION_LAG_SECONDS",
    "REANSWER_BUDGET",
    "SCOPE_NOTE",
    "live",
    "read_records",
]

# Answers one feed may work out again one delivery at a time. The shipped
# data needs a few dozen; a crafted room with thousands of questions and
# records would otherwise need millions.
REANSWER_BUDGET = 4000

SCOPE_NOTE = (
    "Only records a granted request in this replay could see are listed. Any other "
    "later record of the room is delivered too, in the same way, but never described."
)
BATCHED_NOTICE = (
    "Work cap reached: from then on each delivery only marked the answers it affects, "
    "and those were worked out once, after the last delivery."
)

# A correction is recorded this long after the version it corrects. The store
# keeps the later of two versions, whatever order they arrive in.
CORRECTION_LAG_SECONDS = 60

# A plausible correction per table: the field a later version changes, and how.
_CORRECTIONS: Mapping[str, Tuple[str, Mapping[str, str]]] = MappingProxyType(
    {
        HANDOFF_TABLE: ("status", {"accepted": "proposed", "proposed": "accepted"}),
        MAIL_TABLE: ("delivery", {"delivered": "bounced"}),
    }
)


def read_records(folder: Path) -> List[Event]:
    """Read every table of a folder as ``(table, record)`` pairs, in file order.

    An identical repeat of a line is read once. Differing versions of one id
    are all kept: the store decides between them by instant and content, never
    by arrival, so feeding them in any order ends where a full load does.
    """
    events: List[Event] = []
    seen = set()
    for table in TABLES:
        path = Path(folder) / f"{table}.jsonl"
        if not path.is_file():
            raise DataError(f"missing data file: {path}")
        for _, record in read_jsonl(path):
            key = (table, json.dumps(record, sort_keys=True))
            if key not in seen:
                seen.add(key)
                events.append((table, record))
    return events


def _split(
    records: Iterable[Event], org: str, room_id: str, start: int
) -> Tuple[List[Event], List[Event]]:
    """Separate what existed at ``start`` from the room's later records, oldest first."""
    base: List[Event] = []
    later: List[Event] = []
    for event in records:
        record = event[1]
        instant = instant_of(record.get("at"))
        mine = record.get("org") == org and record.get("room") == room_id
        (later if mine and instant is not None and instant > start else base).append(event)
    later.sort(key=lambda event: (parse_instant(event[1]["at"]), event[0], str(event[1].get("id"))))
    return base, later


def _publish(engine: Engine) -> Dict[str, str]:
    return {
        question["id"]: answer_line(question["id"], engine.answer(question))
        for question in engine.questions
    }


def _digest(published: Mapping[str, str]) -> str:
    return digest("".join(published[question_id] for question_id in sorted(published)))


def _load(events: Iterable[Event]) -> Store:
    store = Store()
    for table, record in events:
        store.ingest(table, record)
    return store


class _Feed:
    """An engine fed one record at a time, and the answers it has published."""

    __slots__ = ("engine", "published", "budget", "stale", "batched")

    def __init__(self, base: Iterable[Event], questions: Iterable[Question]) -> None:
        self.engine = Engine(_load(base), questions)
        self.published = _publish(self.engine)
        self.budget = REANSWER_BUDGET
        self.stale: Dict[str, Question] = {}
        self.batched = False

    def deliver_twice(self, event: Event) -> Dict[str, Any]:
        """Deliver one record twice, re-answering only what the engine says it affects."""
        first = self.engine.apply(*event)
        affected = self.engine.affected(first)
        changed = self._refresh(affected)
        second = self.engine.apply(*event)
        return {
            "first": first.status,
            "replay": second.status,
            "re_answered": len(affected),
            "answers_changed": changed,
            "re_answered_on_replay": len(self.engine.affected(second)),
        }

    def _refresh(self, affected: Sequence[Question]) -> Optional[int]:
        """Re-answer now while the budget lasts; afterwards only mark as stale."""
        if self.batched or len(affected) > self.budget:
            self.batched = True
            self.stale.update((question["id"], question) for question in affected)
            return None
        self.budget -= len(affected)
        return sum(1 for question in affected if self._reanswer(question))

    def _reanswer(self, question: Question) -> bool:
        fresh = answer_line(question["id"], self.engine.answer(question))
        if fresh == self.published[question["id"]]:
            return False
        self.published[question["id"]] = fresh
        return True

    def settle(self) -> Dict[str, str]:
        """Work out every answer still marked stale; return the published answers."""
        for question in self.stale.values():
            self._reanswer(question)
        self.stale.clear()
        return dict(self.published)


def _sightings(scenes: Sequence[Scene], events: Sequence[Event]) -> List[Optional[Scene]]:
    """For each delivery, the first granted request that could see the record, if any."""
    return [
        next((scene for scene in scenes if scene.row(table, record.get("id")) is not None), None)
        for table, record in events
    ]


def _described(scene: Scene, event: Event) -> Dict[str, Any]:
    """A record as the request that could see it describes it."""
    table, record = event
    row = scene.row(table, record.get("id"))
    return {
        "table": table,
        "id": row.id,
        "instant": format_ist(row.at),
        "clock": scene.when(row.at),
        "label": label(scene, table, row),
    }


def _event_rows(
    events: Sequence[Event], deliveries: Sequence[Dict[str, Any]], seen: Sequence[Optional[Scene]]
) -> List[Dict[str, Any]]:
    """Describe the deliveries a granted request could see; leave out the rest entirely."""
    shown: List[Dict[str, Any]] = []
    for event, delivery, scene in zip(events, deliveries, seen):
        if scene is not None:
            shown.append({"sequence": len(shown) + 1, **_described(scene, event), **delivery})
    return shown


def _reorderings(events: List[Event]) -> List[Tuple[str, List[Event]]]:
    """Two other delivery orders, always both, so their presence says nothing about how
    many records there are; with fewer than two records they are the same order."""
    swapped = list(events)
    if len(swapped) >= 2:
        swapped[0], swapped[-1] = swapped[-1], swapped[0]
    return [
        ("first and last record swapped", swapped),
        ("all records in reverse order", events[::-1]),
    ]


def _out_of_order(
    base: List[Event], events: List[Event], questions: Sequence[Question], full: Mapping[str, str]
) -> List[Dict[str, Any]]:
    """Deliver the same records in other orders and compare each result with a full load."""
    proofs = []
    for order, shuffled in _reorderings(events):
        feed = _Feed(base, questions)
        for event in shuffled:
            feed.deliver_twice(event)
        reached = feed.settle()
        proofs.append(
            {
                "order": order,
                "matches_full_load": reached == full,
                "sha256": _digest(reached),
                "batched": feed.batched,
            }
        )
    return proofs


def _correctable(event: Event) -> Optional[Tuple[str, str, str]]:
    """The field a correction of this record changes, its value and the new one."""
    table, record = event
    rule = _CORRECTIONS.get(table)
    if rule is None:
        return None
    field, flips = rule
    value = record.get(field)
    return (field, value, flips[value]) if isinstance(value, str) and value in flips else None


def _correction_target(events: Sequence[Event], seen: Sequence[Optional[Scene]]) -> Optional[int]:
    """The latest described mail or handoff that a correction can sensibly change."""
    for index in range(len(events) - 1, -1, -1):
        if seen[index] is not None and _correctable(events[index]) is not None:
            return index
    return None


def _correct(
    feed: _Feed,
    base: List[Event],
    events: List[Event],
    seen: Sequence[Optional[Scene]],
    full: Mapping[str, str],
) -> Optional[Dict[str, Any]]:
    """Deliver a corrected version of one described record, twice, and compare with a full load.

    The full load reads the same files with the corrected copy appended,
    which is how a correction reaches a data folder.
    """
    index = _correction_target(events, seen)
    if index is None:
        return None
    (table, record), scene = events[index], seen[index]
    field, was, now = _correctable(events[index])
    corrected_at = parse_instant(record["at"]) + CORRECTION_LAG_SECONDS
    fixed: Event = (table, dict(record, **{field: now, "at": format_ist(corrected_at)}))
    delivery = feed.deliver_twice(fixed)
    reached = feed.settle()
    expected = _publish(Engine(_load([*base, *events, fixed]), feed.engine.questions))
    report = {
        **_described(scene, events[index]),
        "field": field,
        "was": was,
        "now": now,
        "corrected_at": format_ist(corrected_at),
        **delivery,
        "answers_differing_from_uncorrected": sum(1 for key in full if reached[key] != full[key]),
        "matches_full_load": reached == expected,
        "sha256": _digest(reached),
        "full_load_sha256": _digest(expected),
    }
    report["passed"] = report["matches_full_load"] and delivery["replay"] == DUPLICATE
    return report


_LIVE_KEYS = (
    "simulated", "available", "starts_at", "starts_clock", "events", "events_scope",
    "deliveries", "duplicates_ignored", "re_answered_total", "re_answered_on_replay_total",
    "all_repeats_ignored", "answers_compared", "matches_full_load", "sha256",
    "full_load_sha256", "out_of_order", "correction", "batched", "passed",
)  # fmt: skip


def _no_live() -> Dict[str, Any]:
    """The live report for a selection with no granted request: nothing at all."""
    report: Dict[str, Any] = dict.fromkeys(_LIVE_KEYS)
    report.update(
        simulated=True, available=False, events=[], events_scope=SCOPE_NOTE,
        out_of_order=[], matches_full_load=True, batched=False, passed=True,
    )  # fmt: skip
    return report


def _totals(shown: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    """Delivery counts over the described records only."""
    return {
        "deliveries": 2 * len(shown),
        "duplicates_ignored": sum(1 for item in shown if item["replay"] in UNCHANGED),
        "re_answered_total": sum(item["re_answered"] for item in shown),
        "re_answered_on_replay_total": sum(item["re_answered_on_replay"] for item in shown),
    }


def _repeats_ignored(deliveries: Iterable[Mapping[str, Any]]) -> bool:
    # A repeat is ignored when it changes nothing: a duplicate of the version
    # held, or another copy of a version that already lost to it.
    return all(
        item["replay"] in UNCHANGED and item["re_answered_on_replay"] == 0 for item in deliveries
    )


def _verdict(report: Mapping[str, Any]) -> bool:
    correction = report["correction"]
    return bool(
        report["matches_full_load"]
        and report["all_repeats_ignored"]
        and all(item["matches_full_load"] for item in report["out_of_order"])
        and (correction is None or correction["passed"])
    )


def live(engine: Engine, selection: Selection, records: Iterable[Event]) -> Dict[str, Any]:
    """Deliver the room's later records one by one and compare with a full load.

    ``engine`` holds the full load and ``records`` the raw records of the same
    folder (see :func:`read_records`). With no granted request at all the
    report says nothing. ``passed`` is the verdict of every check together.
    """
    walked = walk(engine, selection)
    scenes = [scene for _, scene in walked if scene is not None]
    if not scenes:
        return plain(_no_live())
    start = parse_instant(walked[0][0]["at"])
    base, events = _split(records, selection.org, scenes[0].room_id, start)
    full = _publish(engine)
    feed = _Feed(base, engine.questions)
    deliveries = [feed.deliver_twice(event) for event in events]
    published = feed.settle()
    seen = _sightings(scenes, events)
    shown = _event_rows(events, deliveries, seen)
    report: Dict[str, Any] = {
        "simulated": True, "available": True, "starts_at": format_ist(start),
        "starts_clock": when(start, start), "events": shown, "events_scope": SCOPE_NOTE,
        **_totals(shown), "all_repeats_ignored": _repeats_ignored(deliveries),
        "answers_compared": len(full), "matches_full_load": published == full,
        "sha256": _digest(published), "full_load_sha256": _digest(full),
        "out_of_order": _out_of_order(base, events, engine.questions, full),
        "correction": _correct(feed, base, events, seen, full),
    }  # fmt: skip
    report["batched"] = feed.batched or any(item["batched"] for item in report["out_of_order"])
    report["passed"] = _verdict(report)
    return plain(report)
