"""The engine: remembered answers, live changes, and what a trace may hold."""

from __future__ import annotations

import json
import random
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Set, Tuple

from chief.engine import Engine, answer_line
from chief.records import PARSERS
from chief.store import (
    ADDED,
    DUPLICATE,
    REPLACED,
    SUPERSEDED,
    DataError,
    Store,
    canonical,
    read_jsonl,
)
from chief.timeutil import parse_instant
from chief.trace import REJECTED, USED, Trace
from tests import support
from tests.support import (
    ANALYST,
    FINANCE,
    LEAD,
    ORG,
    OTHER_ORG,
    VP,
    access,
    chat,
    handoff,
    hold,
    ist,
    letter,
    policy,
    quote,
    reminder,
    rider,
    signoff,
    utc,
)

SHIPPED = support.REPO / "data" / "1000" / "renewal"
NO_ANSWER: Dict[str, None] = dict.fromkeys(support.GROUPS)
MID = ist("16:00")

# The pilot's opening case: one room, one task, the lead who may ask about it.
PILOT_ROOM = "room0d8cfacf8903"
PILOT_TASK = "x79d7179279ab"
PILOT_VP = "x39d0d89b2229"

Row = Dict[str, Any]
Rows = List[Tuple[str, Row]]


def shipped_rows() -> Rows:
    """Every record of the pilot folder as ``(table, record)``, in file order."""
    return [
        (table, record)
        for table in support.TABLES
        for _, record in read_jsonl(SHIPPED / f"{table}.jsonl")
    ]


def shipped_questions() -> List[Row]:
    return [record for _, record in read_jsonl(SHIPPED / "questions.jsonl")]


def built(rows: Iterable[Tuple[str, Row]], questions: Sequence[Mapping[str, Any]]) -> Engine:
    """A fresh engine holding exactly ``rows``."""
    engine = Engine(Store(), questions)
    for table, record in rows:
        engine.apply(table, record)
    return engine


def answers(engine: Engine) -> Dict[str, Any]:
    return dict(engine.answer_all())


class MemoTests(unittest.TestCase):
    """Replaying an unchanged request is served from memory, as a fresh copy."""

    def setUp(self) -> None:
        self.engine = support.load(mails=[letter(), hold("m-hold", ist("14:00"))])

    def assertRecalled(self, at: str, first: Mapping[str, Any], **fields: Any) -> None:
        again, remembered = support.recalled(self.engine, at, **fields)
        self.assertTrue(remembered, "the answer was worked out again")
        self.assertEqual(again, first)
        self.assertIsNot(again, first)

    def test_replay_is_remembered(self) -> None:
        first, remembered = support.recalled(self.engine, MID)
        self.assertFalse(remembered)
        self.assertRecalled(MID, first)
        self.assertEqual(first["followup"]["receipt"], "m-hold")

    def test_a_caller_changing_an_answer_never_changes_the_next_one(self) -> None:
        first = support.ask(self.engine, MID)
        pristine = json.loads(json.dumps(first))
        first["followup"]["state"] = "X"
        first["agreement"]["riders"].append("d-forged")
        first["next"] = None
        self.assertRecalled(MID, pristine)
        engine = Engine(self.engine.store, [support.question(MID, "q-mid")])
        listed = dict(engine.answer_all())
        listed["q-mid"]["approval"]["cleared"] = True
        listed["q-mid"]["agreement"]["riders"].append("d-forged")
        self.assertEqual(dict(engine.answer_all()), {"q-mid": pristine})
        self.assertEqual(list(engine.lines()), [answer_line("q-mid", pristine)])

    def test_identity_ignores_the_question_id_and_wording(self) -> None:
        first = support.ask(self.engine, MID)
        self.assertRecalled(MID, first, id="q-other", text="Are the buses booked?")

    def test_another_spelling_of_the_instant_is_the_same_request(self) -> None:
        first = support.ask(self.engine, ist("16:00"))
        self.assertRecalled(utc("10:30:00"), first)

    def test_a_different_instant_viewer_or_task_is_a_different_request(self) -> None:
        first = support.ask(self.engine, MID)
        self.assertFalse(support.recalled(self.engine, ist("16:00:01"))[1])
        self.assertEqual(support.ask(self.engine, MID, viewer=ANALYST), NO_ANSWER)
        self.assertEqual(support.ask(self.engine, MID, task="t-missing"), NO_ANSWER)
        self.assertRecalled(MID, first)

    def test_a_refusal_is_remembered_too(self) -> None:
        first = support.ask(self.engine, MID, viewer=ANALYST)
        self.assertRecalled(MID, first, viewer=ANALYST)

    def test_a_duplicate_record_keeps_the_remembered_answer(self) -> None:
        first = support.ask(self.engine, MID)
        change = self.engine.apply("mail", hold("m-hold", utc("08:30")))
        self.assertEqual(change.status, DUPLICATE)
        self.assertRecalled(MID, first)

    def test_a_change_in_the_room_retires_the_remembered_answer(self) -> None:
        first = support.ask(self.engine, MID)
        # One second later, so this version outranks the one held.
        change = self.engine.apply("mail", hold("m-hold", ist("14:00:01"), delivery="bounced"))
        self.assertEqual(change.status, REPLACED)
        second, remembered = support.recalled(self.engine, MID)
        self.assertFalse(remembered)
        self.assertEqual(first["followup"]["state"], "kept")
        self.assertEqual(second["followup"], support.expected("followup", state="overdue"))
        self.assertRecalled(MID, second)

    def test_a_superseded_version_keeps_the_remembered_answer(self) -> None:
        first = support.ask(self.engine, MID)
        change = self.engine.apply("mail", hold("m-hold", ist("13:59:59"), delivery="bounced"))
        self.assertEqual(change.status, SUPERSEDED)
        self.assertEqual(self.engine.affected(change), [])
        self.assertRecalled(MID, first)

    def test_a_live_revocation_closes_the_room_at_once(self) -> None:
        self.assertIsNotNone(support.ask(self.engine, MID)["agreement"])
        self.engine.apply("access", access("a-revoke", "revoke", at=ist("15:40")))
        self.assertEqual(support.ask(self.engine, MID), NO_ANSWER)
        self.assertIsNotNone(support.ask(self.engine, ist("15:39:59"))["agreement"])

    def test_a_traced_replay_is_worked_out_but_equals_the_remembered_answer(self) -> None:
        first = support.ask(self.engine, MID)
        trace = Trace()
        traced = self.engine.answer(support.question(MID), trace)
        self.assertEqual(traced, first)
        self.assertIsNot(traced, first)
        self.assertTrue(trace.items)
        self.assertRecalled(MID, first)

    def test_tracing_first_does_not_change_what_is_remembered(self) -> None:
        traced = self.engine.answer(support.question(MID), Trace())
        self.assertRecalled(MID, traced)
        fresh = support.load(mails=[letter(), hold("m-hold", ist("14:00"))])
        self.assertEqual(traced, support.ask(fresh, MID))


class QuestionTests(unittest.TestCase):
    """Questions are validated on the way in and answered in file order."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory(prefix="chief-test-")
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)

    def _load(self, questions: Sequence[Mapping[str, Any]]) -> Engine:
        return Engine.from_folder(support.write_dataset(self.folder, questions=questions))

    def test_answer_all_follows_file_order(self) -> None:
        asked = [
            support.question(ist("17:00"), "q-late"),
            support.question(ist("14:00"), "q-early"),
            support.question(ist("14:00"), "q-analyst", viewer=ANALYST),
        ]
        engine = self._load(asked)
        got = list(engine.answer_all())
        self.assertEqual([qid for qid, _ in got], ["q-late", "q-early", "q-analyst"])
        self.assertEqual(got[0][1]["followup"]["state"], "expired")
        self.assertEqual(got[1][1], support.expected_answer())
        self.assertEqual(got[2][1], NO_ANSWER)

    def test_an_exact_replay_of_a_question_line_is_dropped(self) -> None:
        once = support.question(ist("14:00"), "q-1")
        respelled = support.question(utc("08:30"), "q-1", text="Asked again.")
        engine = self._load([once, respelled, once])
        self.assertEqual([question["id"] for question in engine.questions], ["q-1"])

    def test_an_id_reused_for_a_different_question_is_refused(self) -> None:
        changes = ({"at": ist("14:00:01")}, {"viewer": ANALYST}, {"task": "t-2"}, {"org": "ZQ"})
        for change in changes:
            with self.subTest(change=change):
                first = support.question(ist("14:00"), "q-1")
                with self.assertRaises(DataError) as raised:
                    self._load([first, dict(first, **change)])
                self.assertIn("questions.jsonl:2", str(raised.exception))

    MALFORMED = (
        ("at", "2026-12-14T14:00"),
        ("at", "2026-12-14T14:00:00.5+05:30"),
        ("at", None),
        ("id", ""),
        ("id", 7),
        ("viewer", 7),
        ("task", None),
        ("org", ["AC"]),
    )

    def test_strict_loading_refuses_a_malformed_question_line_with_its_line(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        for field, value in self.MALFORMED:
            bad = dict(good, id="q-2")
            bad[field] = value
            with self.subTest(field=field, value=value):
                support.write_dataset(self.folder, questions=[good, bad])
                with self.assertRaises(DataError) as raised:
                    Engine.from_folder(self.folder, strict=True)
                self.assertIn("questions.jsonl:2", str(raised.exception))
                self.assertIn(field, str(raised.exception))

    def test_a_malformed_question_with_an_id_is_answered_with_nulls(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        for field, value in self.MALFORMED:
            bad = dict(good, id="q-2")
            bad[field] = value
            with self.subTest(field=field, value=value):
                engine = self._load([good, bad, dict(good, id="q-3")])
                got = list(engine.answer_all())
                if field == "id":
                    self.assertEqual([qid for qid, _ in got], ["q-1", "q-3"])
                    self.assertIn("no usable id", engine.report.notes[0])
                else:
                    self.assertEqual([qid for qid, _ in got], ["q-1", "q-2", "q-3"])
                    self.assertEqual(got[1][1], NO_ANSWER)
                    self.assertIn("answered with nulls", engine.report.notes[0])
                self.assertEqual(got[0][1], support.expected_answer())
                self.assertEqual(got[-1][1], support.expected_answer())
                self.assertEqual(engine.report.count, 1)
                self.assertTrue(engine.report.notes[0].startswith("questions.jsonl:2: "))
                self.assertEqual([q["id"] for q in engine.questions], ["q-1", "q-3"])

    def test_lines_that_are_not_questions_are_skipped(self) -> None:
        support.write_dataset(self.folder, questions=[support.question(ist("14:00"), "q-1")])
        with open(self.folder / "questions.jsonl", "a", encoding="utf-8") as handle:
            handle.write('{"id": "q-2", \n[1, 2]\n"q-3"\n')
        engine = Engine.from_folder(self.folder)
        self.assertEqual([qid for qid, _ in engine.answer_all()], ["q-1"])
        self.assertEqual(engine.report.count, 3)
        with self.assertRaises(DataError):
            Engine.from_folder(self.folder, strict=True)

    def test_unreadable_lines_sharing_an_id_follow_the_replay_rule(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        broken = dict(good, id="q-2", at="noon")
        engine = self._load([good, broken, dict(broken, text="Again?")])
        self.assertEqual([qid for qid, _ in engine.answer_all()], ["q-1", "q-2"])
        for second in (dict(broken, at="later"), dict(good, id="q-2"), dict(good, at="noon")):
            with self.subTest(second=second), self.assertRaises(DataError) as raised:
                self._load([good, broken, second])
            self.assertIn("questions.jsonl:3", str(raised.exception))

    def test_a_missing_questions_file_is_refused(self) -> None:
        support.write_dataset(self.folder)
        (self.folder / "questions.jsonl").unlink()
        with self.assertRaises(DataError) as raised:
            Engine.from_folder(self.folder)
        self.assertIn("questions.jsonl", str(raised.exception))

    def test_a_live_question_must_be_well_formed(self) -> None:
        engine = support.load()
        good = support.question(ist("14:00"))
        bad: List[Any] = [
            {key: value for key, value in good.items() if key != "viewer"},
            dict(good, at="14:00"),
            dict(good, at=1797242400),
            dict(good, task=None),
            dict(good, org=7),
            None,
        ]
        for question in bad:
            with self.subTest(question=question), self.assertRaises(DataError):
                engine.answer(question)

    def test_a_live_question_needs_neither_id_nor_text(self) -> None:
        engine = support.load()
        bare = {"org": ORG, "viewer": LEAD, "task": support.TASK, "at": ist("14:00")}
        self.assertEqual(engine.answer(bare), support.expected_answer())


class RoomScopedChangeTests(unittest.TestCase):
    """A live change re-answers its own room and nothing else."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tasks = {
            record["id"]: record for _, record in read_jsonl(SHIPPED / "tasks.jsonl")
        }

    def setUp(self) -> None:
        self.engine = Engine.from_folder(SHIPPED)
        self.before = {
            question["id"]: self.engine.answer(question) for question in self.engine.questions
        }

    def _in_pilot_room(self, question: Mapping[str, str]) -> bool:
        return self.tasks[question["task"]]["room"] == PILOT_ROOM

    def _pause(self, at: str) -> Row:
        return {
            "id": "live-pause",
            "org": "TW",
            "room": PILOT_ROOM,
            "at": at,
            "writer": PILOT_VP,
            "text": "Pause supplier contact until the audit closes.",
            "link": PILOT_TASK,
        }

    def assertUntouched(self) -> None:
        """Every loaded question is still served from memory, unchanged."""
        for question in self.engine.questions:
            after, remembered = support.served(self.engine, question)
            self.assertTrue(remembered, question["id"])
            self.assertEqual(after, self.before[question["id"]])

    def test_only_the_changed_room_is_answered_again(self) -> None:
        change = self.engine.apply("chat", self._pause("2026-12-14T16:10+05:30"))
        self.assertEqual((change.status, change.room), (ADDED, PILOT_ROOM))
        recomputed = 0
        for question in self.engine.questions:
            after, remembered = support.served(self.engine, question)
            if self._in_pilot_room(question):
                recomputed += 1
                self.assertFalse(remembered, question["id"])
            else:
                self.assertTrue(remembered, question["id"])
                self.assertEqual(after, self.before[question["id"]])
        self.assertGreater(recomputed, 0)
        self.assertLess(recomputed, len(self.engine.questions))

    def test_affected_lists_the_room_questions_from_the_change_onwards(self) -> None:
        change = self.engine.apply("chat", self._pause("2026-12-14T16:30+05:30"))
        since = parse_instant("2026-12-14T16:30+05:30")
        want = [
            question["id"]
            for question in self.engine.questions
            if self._in_pilot_room(question) and parse_instant(question["at"]) >= since
        ]
        got = [question["id"] for question in self.engine.affected(change)]
        self.assertEqual(sorted(got), sorted(want))
        self.assertEqual(len(got), len(set(got)))
        self.assertIn("x95059ed16e61", got)
        self.assertNotIn("x29e267e6f08b", got)
        for question in self.engine.questions:
            after = self.engine.answer(question)
            if question["id"] not in got:
                self.assertEqual(after, self.before[question["id"]])
            elif after["approval"] is not None:
                self.assertEqual(after["approval"]["instruction"], "live-pause")
                self.assertTrue(after["approval"]["paused"])

    def test_the_opening_question_changes_only_when_the_change_precedes_it(self) -> None:
        opening = next(q for q in self.engine.questions if q["id"] == "x29e267e6f08b")
        self.assertEqual(self.before["x29e267e6f08b"]["next"]["action"], "request_hold")
        late = self.engine.apply("chat", self._pause("2026-12-14T16:12:01+05:30"))
        self.assertNotIn(opening, self.engine.affected(late))
        self.assertEqual(self.engine.answer(opening), self.before["x29e267e6f08b"])
        # A new record: the earlier copy of the same id would lose to the later one.
        on_time = self.engine.apply(
            "chat", dict(self._pause("2026-12-14T16:12:00+05:30"), id="live-pause-2")
        )
        self.assertEqual(on_time.status, ADDED)
        self.assertIn(opening, self.engine.affected(on_time))
        self.assertEqual(self.engine.answer(opening)["next"]["action"], "pause_contact")

    def test_a_duplicate_affects_nothing(self) -> None:
        table, record = shipped_rows()[0]
        change = self.engine.apply(table, record)
        self.assertEqual(change.status, DUPLICATE)
        self.assertEqual(self.engine.affected(change), [])
        self.assertUntouched()

    def test_a_staff_change_may_affect_the_whole_organisation(self) -> None:
        person = next(record for table, record in shipped_rows() if table == "staff")
        change = self.engine.apply("staff", dict(person, email="moved@tamarind.example"))
        self.assertEqual((change.status, change.room, change.since), (REPLACED, None, None))
        self.assertEqual(self.engine.affected(change), self.engine.questions)

    def test_a_change_for_another_organisation_affects_no_loaded_question(self) -> None:
        record = dict(self._pause("2026-12-14T16:10+05:30"), org="ZZ")
        change = self.engine.apply("chat", record)
        self.assertEqual(self.engine.affected(change), [])
        self.assertUntouched()

    def test_a_change_in_an_unknown_room_affects_nothing(self) -> None:
        record = dict(self._pause("2026-12-14T16:10+05:30"), room="room-new")
        self.assertEqual(self.engine.affected(self.engine.apply("chat", record)), [])


def sample(rows: Rows, per_table: int) -> List[int]:
    """Positions of a fixed, evenly spread sample of every table's rows."""
    positions: Dict[str, List[int]] = {}
    for position, (table, _) in enumerate(rows):
        positions.setdefault(table, []).append(position)
    chosen: List[int] = []
    for table in support.TABLES:
        found = positions[table]
        step = max(1, len(found) // per_table)
        chosen.extend(found[step // 2 :: step][:per_table])
    return chosen


def altered(table: str, record: Row) -> Row:
    """A copy of ``record`` whose content differs in a way the rules can see."""
    flips = {
        "access": ("state", {"grant": "revoke", "revoke": "grant"}),
        "documents": ("status", {"signed": "draft", "issued": "draft", "draft": "signed"}),
        "handoffs": ("status", {"proposed": "accepted", "accepted": "proposed"}),
        "mail": ("delivery", {"delivered": "bounced", "received": "bounced",
                              "bounced": "delivered", "draft": "delivered"}),
        "reminders": ("status", {"open": "closed", "closed": "open"}),
    }
    if table in flips:
        field, mapping = flips[table]
        return dict(record, **{field: mapping[record[field]]})
    if table == "chat":
        return dict(record, text="Pause supplier contact. " + record["text"])
    if table == "policy":
        return dict(record, max_bps=1, year_one_limit=1)
    if table == "signoffs":
        return dict(record, decision="hold" if record["decision"] != "hold" else "exception")
    if table == "staff":
        return dict(record, email="changed." + record["email"])
    return dict(record, due="2026-12-14T16:59+05:30")


def one_second_later(record: Row) -> Row:
    """A copy of ``record`` stamped one second after it, in UTC."""
    moment = datetime.fromtimestamp(parse_instant(record["at"]) + 1, timezone.utc)
    return dict(record, at=moment.strftime("%Y-%m-%dT%H:%M:%S+00:00"))


class ApplyEqualsFreshLoadTests(unittest.TestCase):
    """After any live change the answers equal those of a fresh load of the same records."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = shipped_rows()
        cls.questions = shipped_questions()
        cls.reference = answers(Engine.from_folder(SHIPPED))

    def test_sample_covers_every_table(self) -> None:
        held = sample(self.rows, 6)
        self.assertEqual({self.rows[position][0] for position in held}, set(support.TABLES))
        self.assertGreaterEqual(len(held), 6 * len(support.TABLES) - 6)

    def test_added_records_reach_the_answers_of_a_fresh_load(self) -> None:
        held = sample(self.rows, 6)
        kept = [row for position, row in enumerate(self.rows) if position not in set(held)]
        engine = built(kept, self.questions)
        present = list(kept)
        self.assertNotEqual(answers(engine), self.reference)
        random.Random(5).shuffle(held)
        for step, position in enumerate(held, 1):
            table, record = self.rows[position]
            self.assertEqual(engine.apply(table, record).status, ADDED)
            present.append((table, record))
            if step % 12 == 0:
                # Warm answers after a change must match a cold start on the same records.
                self.assertEqual(answers(engine), answers(built(present, self.questions)), step)
        self.assertEqual(answers(engine), self.reference)

    def test_replaced_records_reach_the_answers_of_a_fresh_load(self) -> None:
        moved = 0
        for position in sample(self.rows, 3):
            table, record = self.rows[position]
            changed = altered(table, record)
            if table != "staff":
                # Recorded a second later, so the changed version outranks the original.
                changed = one_second_later(changed)
            parse = PARSERS[table]
            wins = canonical(parse(changed)) > canonical(parse(record)) or table != "staff"
            engine = Engine.from_folder(SHIPPED)
            with self.subTest(table=table, id=record["id"]):
                first = engine.apply(table, changed).status
                self.assertEqual(first, REPLACED if wins else SUPERSEDED)
                rows = list(self.rows)
                rows[position] = (table, changed if wins else record)
                after = answers(engine)
                self.assertEqual(after, answers(built(rows, self.questions)))
                moved += after != self.reference
                # Delivered again, or the losing version again: nothing moves.
                again = engine.apply(table, changed).status
                self.assertEqual(again, DUPLICATE if wins else SUPERSEDED)
                original = engine.apply(table, record).status
                self.assertEqual(original, SUPERSEDED if wins else DUPLICATE)
                self.assertEqual(answers(engine), after)
                # Both versions delivered the other way round end in the same answers.
                both = list(self.rows)
                both.insert(position, (table, changed))
                self.assertEqual(answers(built(both, self.questions)), after)
        # The sample is not inert: a fair share of the replacements move an answer.
        self.assertGreater(moved, 5)

    def test_pilot_records_replayed_one_by_one_follow_the_story(self) -> None:
        in_room = [
            (table, record)
            for table, record in self.rows
            if record.get("org") == "TW" and record.get("room") == PILOT_ROOM
        ]
        others = [row for row in self.rows if row not in in_room]
        engine = built(others, self.questions)
        opening = next(q for q in self.questions if q["id"] == "x29e267e6f08b")
        self.assertEqual(engine.answer(opening), NO_ANSWER)
        in_room.sort(key=lambda row: (parse_instant(row[1]["at"]), row[1]["id"]))
        for table, record in in_room:
            engine.apply(table, record)
        self.assertEqual(answers(engine), self.reference)


def cited(answer: Mapping[str, Any]) -> Set[Tuple[str, str]]:
    """Every ``(group, record id)`` an answer names."""
    fields = {
        "agreement": ("source",),
        "price": ("quote", "letter"),
        "approval": ("instruction", "policy", "vp", "finance"),
        "followup": ("handoff", "receipt"),
        "next": ("ledger",),
    }
    found: Set[Tuple[str, str]] = set()
    for group, names in fields.items():
        if answer[group] is None:
            continue
        found.update((group, answer[group][name]) for name in names if answer[group][name])
    if answer["agreement"] is not None:
        found.update(("agreement", rider_id) for rider_id in answer["agreement"]["riders"])
    return found


_WORD = re.compile(r"[A-Za-z0-9_.@-]+")


def words(trace: Trace) -> Set[str]:
    """Every token a trace would show, items and facts alike."""
    text = json.dumps(
        {"items": [list(item) for item in map(_item_fields, trace.items)], "facts": trace.facts},
        default=str,
    )
    return set(_WORD.findall(text))


def _item_fields(item: Any) -> Tuple[str, str, str, str, str]:
    return item.group, item.table, item.record_id, item.verdict, item.note


class ShippedTraceTests(unittest.TestCase):
    """On the pilot data a trace holds nothing the question could not see."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = Engine.from_folder(SHIPPED)
        cls.fast = answers(Engine.from_folder(SHIPPED))
        cls.rows = [(table, record) for table, record in shipped_rows() if table != "staff"]
        cls.traces = {}
        cls.traced = {}
        for question in cls.engine.questions:
            trace = Trace()
            cls.traced[question["id"]] = cls.engine.answer(question, trace)
            cls.traces[question["id"]] = trace

    def test_traced_answer_equals_fast_answer(self) -> None:
        self.assertEqual(self.traced, self.fast)

    def test_refusal_records_nothing_but_the_refusal(self) -> None:
        refused = [qid for qid, answer in self.fast.items() if answer == NO_ANSWER]
        self.assertEqual(len(refused), 26)
        for question_id in refused:
            trace = self.traces[question_id]
            self.assertEqual(trace.items, [])
            self.assertEqual(trace.facts, {"access": {"granted": False}})

    def test_every_item_is_a_same_org_same_room_record_at_or_before_the_instant(self) -> None:
        store = self.engine.store
        checked = 0
        for question in self.engine.questions:
            now = parse_instant(question["at"])
            room = store.task(question["org"], question["task"]).room
            for item in self.traces[question["id"]].items:
                record = store.record(item.table, question["org"], item.record_id)
                self.assertIsNotNone(record, item)
                self.assertEqual(record.org, question["org"], item)
                self.assertEqual(record.room, room, item)
                self.assertLessEqual(record.at, now, item)
                self.assertIn(item.verdict, (USED, REJECTED))
                self.assertIn(item.group, ("access",) + support.GROUPS)
                checked += 1
        self.assertGreater(checked, 2000)

    def test_no_out_of_scope_id_appears_anywhere_in_a_trace(self) -> None:
        tasks = {record["id"]: record for table, record in self.rows if table == "tasks"}
        for question in self.engine.questions:
            now = parse_instant(question["at"])
            room = tasks[question["task"]]["room"]
            visible, hidden = set(), set()
            for _, record in self.rows:
                in_scope = (
                    record["org"] == question["org"]
                    and record["room"] == room
                    and parse_instant(record["at"]) <= now
                )
                (visible if in_scope else hidden).add(record["id"])
            leaked = words(self.traces[question["id"]]) & (hidden - visible)
            self.assertEqual(leaked, set(), question["id"])

    def test_every_cited_record_is_backed_by_used_evidence(self) -> None:
        for question in self.engine.questions:
            trace = self.traces[question["id"]]
            used = {(item.group, item.record_id) for item in trace.items if item.verdict == USED}
            missing = cited(self.fast[question["id"]]) - used
            self.assertEqual(missing, set(), question["id"])

    def test_the_other_organisations_lookalike_mail_is_never_evidence(self) -> None:
        # A delivered reservation with the right desk and prefix, filed by another organisation.
        for trace in self.traces.values():
            self.assertNotIn("x987d3c8e69cb", words(trace))
            self.assertNotIn("xc18072b0d583", words(trace))


CANARY_ORG, CANARY_ROOM, CANARY_FUTURE = "CANARY-ORG", "CANARY-ROOM", "CANARY-FUTURE"


def marked(rows: Mapping[str, List[Row]], canary: str, **fields: Any) -> Dict[str, List[Row]]:
    """Copies of ``rows`` with a canary in every free-text field, re-filed by ``fields``."""
    text_fields = ("text", "title", "subject", "body", "note", "name", "summary")
    out: Dict[str, List[Row]] = {}
    for table, table_rows in rows.items():
        if table == "questions":
            continue
        out[table] = []
        for row in table_rows:
            copy = dict(row, **fields)
            copy["id"] = f"{canary.lower()}-{row['id']}"
            for name in text_fields:
                if isinstance(copy.get(name), str):
                    copy[name] = f"{copy[name]} {canary}"
            out[table].append(copy)
    return out


def busy() -> Dict[str, Any]:
    """Dataset parts that give every decision something to cite."""
    return {
        "riders": [rider("d-rider")],
        "quotes": [quote(), quote("d-quote-2", 2, at=ist("13:30"))],
        "mails": [
            letter(),
            letter("m-letter-2", "d-quote-2", at=ist("13:35")),
            hold("m-hold", ist("14:00")),
        ],
        "signoffs": [
            signoff("v-fin", FINANCE, "cleared", ist("13:40"), quote="d-quote-2"),
            signoff("v-vp", VP, "approved", ist("13:45"), quote="d-quote-2"),
        ],
        "chats": [chat("c-1", "Keep the buses.", ist("13:00"))],
        "handoffs": [handoff("h-1", ist("14:30"))],
        "reminders": [reminder("r-1", ist("12:00"))],
    }


class SyntheticTraceTests(unittest.TestCase):
    """Other organisations, other rooms and later records never reach a trace."""

    @classmethod
    def setUpClass(cls) -> None:
        base = support.tables(**busy())
        later = {
            "mail": [hold("m-hold-later", ist("16:30"), subject="later")],
            "chat": [chat("c-later", "Pause supplier contact.", ist("16:10"))],
            "policy": [policy("p-later", at=ist("16:20"), note="later")],
            "signoffs": [signoff("v-later", VP, "hold", ist("16:05"), quote="d-quote-2")],
            "handoffs": [handoff("h-later", ist("16:15"), to=ANALYST)],
            "reminders": [reminder("r-later", ist("16:25"), status="closed")],
            "documents": [quote("d-quote-3", 3, at=ist("16:02"))],
            "access": [access("a-later", "revoke", at=ist("16:40"))],
        }
        more: Dict[str, List[Row]] = {table: [] for table in support.TABLES}
        for part in (
            marked(base, CANARY_ORG, org=OTHER_ORG),
            marked({t: r for t, r in base.items() if t not in ("staff", "tasks")}, CANARY_ROOM,
                   room="room-other"),
            marked(later, CANARY_FUTURE),
        ):
            for table, rows in part.items():
                more[table].extend(rows)
        # The other organisation also files rows under this room's very ids.
        for table, rows in base.items():
            if table != "questions":
                more[table].extend(dict(row, org=OTHER_ORG, note=CANARY_ORG) for row in rows)
        cls.engine = support.load(more=more, **busy())
        cls.alone = support.load(**busy())

    def _trace(self, at: str, viewer: str = LEAD) -> Tuple[Dict[str, Any], Trace]:
        trace = Trace()
        return self.engine.answer(support.question(at, viewer=viewer), trace), trace

    def test_answer_is_unmoved_by_the_decoys(self) -> None:
        answer, _ = self._trace(MID)
        self.assertEqual(answer, support.ask(self.alone, MID))
        self.assertEqual(answer["followup"]["receipt"], "m-hold")

    def test_trace_holds_no_decoy(self) -> None:
        _, trace = self._trace(MID)
        seen = words(trace)
        for canary in (CANARY_ORG, CANARY_ROOM, CANARY_FUTURE):
            with self.subTest(canary=canary):
                self.assertEqual({word for word in seen if canary.lower() in word.lower()}, set())
        for later_id in ("m-hold-later", "c-later", "p-later", "v-later", "h-later", "r-later"):
            self.assertNotIn(later_id, seen)

    def test_trace_matches_the_trace_without_decoys(self) -> None:
        _, trace = self._trace(MID)
        clean = Trace()
        self.alone.answer(support.question(MID), clean)
        self.assertEqual(trace.items, clean.items)
        self.assertEqual(trace.facts, clean.facts)

    def test_later_records_appear_once_the_clock_reaches_them(self) -> None:
        _, trace = self._trace(ist("16:30"))
        self.assertIn("canary-future-m-hold-later", words(trace))
        self.assertIn("canary-future-c-later", words(trace))

    def test_refused_viewer_learns_nothing(self) -> None:
        for viewer, at in ((ANALYST, MID), (LEAD, ist("16:40")), ("s-nobody", MID)):
            with self.subTest(viewer=viewer, at=at):
                answer, trace = self._trace(at, viewer)
                self.assertEqual(answer, NO_ANSWER)
                self.assertEqual(trace.items, [])
                self.assertEqual(trace.facts, {"access": {"granted": False}})

    def test_refusals_are_indistinguishable(self) -> None:
        unknown_task, unknown_trace = Trace(), Trace()
        self.engine.answer(support.question(MID, task="t-missing"), unknown_task)
        self.engine.answer(support.question(MID, viewer=ANALYST), unknown_trace)
        self.assertEqual(unknown_task.facts, unknown_trace.facts)
        self.assertEqual(unknown_task.items, unknown_trace.items)

    def test_evidence_backs_every_cited_record(self) -> None:
        answer, trace = self._trace(MID)
        used = {(item.group, item.record_id) for item in trace.items if item.verdict == USED}
        self.assertEqual(cited(answer) - used, set())
        self.assertIn(("access", support.GRANT), used)


if __name__ == "__main__":
    unittest.main()
