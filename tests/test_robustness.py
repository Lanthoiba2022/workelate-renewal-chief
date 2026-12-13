"""Unreadable rows and conflicting versions: what is skipped, what fails closed.

A folder is loaded leniently: a row that cannot be read is skipped and
counted, so one organisation's broken row never costs anyone else an answer.
Skipping must never widen access, so an unreadable access row closes the room
to its viewer and an unreadable task row withholds that task's answers. Of two
versions of one record the later wins, then the one whose content sorts
higher, so delivery order never matters. The unindexed reference answerer
follows the same contract and must agree question by question.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from chief import baseline
from chief.engine import Engine
from chief.records import PARSERS
from chief.timeutil import parse_instant
from chief.store import (
    ADDED,
    DUPLICATE,
    REPLACED,
    SUPERSEDED,
    DataError,
    LoadReport,
    Store,
    canonical,
    read_jsonl,
    text_digest,
)
from tests import support
from tests.support import (
    ANALYST,
    LEAD,
    ORG,
    OTHER_ORG,
    access,
    chat,
    hold,
    ist,
    letter,
    policy,
    quote,
    utc,
)
from tests.test_baseline_agreement import normalised, sweep

Row = Dict[str, Any]
Tables = Dict[str, List[Row]]
NO_ANSWER: Dict[str, None] = dict.fromkeys(support.GROUPS)


def theirs(row: Row) -> Row:
    """The same row filed under the other organisation."""
    return dict(row, org=OTHER_ORG)


class Folder:
    """A dataset written to a scratch folder, with room for raw lines."""

    def __init__(self, case: unittest.TestCase, rows: Tables) -> None:
        scratch = tempfile.TemporaryDirectory(prefix="chief-test-")
        case.addCleanup(scratch.cleanup)
        self.path = support.write_tables(Path(scratch.name), rows)

    def append(self, table: str, *lines: str) -> "Folder":
        """Add raw lines, written exactly as given, to one table file."""
        with open(self.path / f"{table}.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            for line in lines:
                handle.write(line + "\n")
        return self

    def add(self, table: str, *rows: Row) -> "Folder":
        """Add rows, which need not be readable, to one table file."""
        return self.append(table, *(json.dumps(row) for row in rows))

    def engine(self, strict: bool = False) -> Engine:
        return Engine.from_folder(self.path, strict=strict)

    def engine_answers(self) -> Dict[str, Any]:
        return {qid: normalised(groups) for qid, groups in self.engine().answer_all()}

    def baseline_run(self) -> Tuple[Dict[str, Any], List[Optional[str]]]:
        out = io.StringIO()
        notes: List[Optional[str]] = []
        baseline.run(self.path, out, notes)
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        return {row["q"]: normalised(row) for row in rows}, notes


def swept(rows: Tables, viewers: Sequence[str] = (LEAD,)) -> Tables:
    """``rows`` with questions at every instant they mention, a second either side."""
    rows = dict(rows)
    rows["questions"] = sweep(rows, viewers)
    return rows


class RobustCase(unittest.TestCase):
    maxDiff = None

    def assertSameAnswers(self, folder: Folder) -> Dict[str, Any]:
        """Engine and baseline give the same lines, for the same ids, in order."""
        fast = folder.engine_answers()
        slow, notes = folder.baseline_run()
        self.assertEqual(list(slow), list(fast))
        for question_id, groups in fast.items():
            self.assertEqual(groups, slow[question_id], question_id)
        self.assertEqual(len(notes), folder.engine().report.count)
        return fast


class ForeignUnreadableRowTests(RobustCase):
    """The examples that once stopped a whole run now cost nobody an answer."""

    BROKEN: Mapping[str, Tuple[str, Row]] = {
        "document instant without an offset": (
            "documents",
            theirs(dict(support.agreement(), at="2026-12-14T14:00")),
        ),
        "document with a null status": ("documents", theirs(dict(quote(), status=None))),
        "quotation revision as text": ("documents", theirs(dict(quote(), revision="8"))),
        "policy limit as text": ("policy", theirs(dict(policy(), max_bps="800"))),
        "mail instant with a fraction of a second": (
            "mail",
            theirs(hold("m-x", "2026-12-14T14:00:00.5+05:30")),
        ),
        "staff without an id": ("staff", theirs({"org": ORG, "name": "Nobody"})),
    }

    def setUp(self) -> None:
        self.rows = swept(support.tables(mails=[letter(), hold("m-hold", ist("14:00"))]))
        self.clean = Folder(self, self.rows).engine_answers()

    def test_each_example_is_skipped_and_counted(self) -> None:
        for name, (table, row) in self.BROKEN.items():
            with self.subTest(case=name):
                folder = Folder(self, self.rows).add(table, row)
                with self.assertRaises(DataError):
                    folder.engine(strict=True)
                engine = folder.engine()
                self.assertEqual(engine.report.count, 1)
                self.assertTrue(engine.report.notes[0].startswith(f"{table}.jsonl:"))
                self.assertEqual(self.assertSameAnswers(folder), self.clean)

    def test_lines_that_are_not_records_are_skipped_and_counted(self) -> None:
        folder = Folder(self, self.rows)
        folder.append("documents", '{"id": "d-cut", "org": "', "[1, 2, 3]", "null", "\x0c")
        folder.append("access", '{"id": "a-cut", "org": "AC", "room": "room-main", "viewer"')
        notes = folder.engine().report.notes
        self.assertEqual([note.split(": ", 1)[0] for note in notes], [
            "access.jsonl:2", "documents.jsonl:3", "documents.jsonl:4", "documents.jsonl:5"
        ])
        self.assertIn("invalid JSON", notes[0])
        self.assertIn("expected a JSON object", notes[2])
        self.assertEqual(self.assertSameAnswers(folder), self.clean)

    def test_every_example_at_once(self) -> None:
        folder = Folder(self, self.rows)
        for table, row in self.BROKEN.values():
            folder.add(table, row)
        folder.append("chat", "{not json")
        report = folder.engine().report
        self.assertEqual(report.count, len(self.BROKEN) + 1)
        self.assertEqual(self.assertSameAnswers(folder), self.clean)
        summary = report.summary()
        self.assertTrue(summary.startswith(f"skipped {report.count} unreadable rows; first: "))

    def test_a_report_keeps_a_few_short_printable_notes_and_counts_the_rest(self) -> None:
        report = LoadReport()
        self.assertIsNone(report.summary())
        for number in range(1, 101):
            report.add(f"mail.jsonl:{number}", "bad \x1b[31m‮ value " + "9" * 500)
        self.assertEqual(report.count, 100)
        self.assertEqual(len(report.notes), 20)
        for text in report.notes:
            self.assertTrue(text.isprintable(), repr(text))
            self.assertLess(len(text), 220)
        self.assertTrue(
            report.summary().startswith("skipped 100 unreadable rows; first: mail.jsonl:1: bad")
        )


class SameRoomUnreadableRowTests(RobustCase):
    """A skipped row in the question's own room is simply not there."""

    def test_a_later_policy_that_cannot_be_read_leaves_the_earlier_one(self) -> None:
        rows = swept(support.tables())
        folder = Folder(self, rows).add("policy", policy("p-broken", at=ist("13:00"), max_bps="1"))
        answers = self.assertSameAnswers(folder)
        policies = {group["policy"] for group in groups_of(answers, "approval")}
        self.assertEqual(policies, {support.POLICY})

    def test_a_quotation_that_cannot_be_read_is_never_chosen(self) -> None:
        rows = swept(support.tables(mails=[letter(), letter("m-l8", "d-q8", at=ist("13:05"))]))
        folder = Folder(self, rows).add("documents", quote("d-q8", at=ist("13:00"), revision="8"))
        answers = self.assertSameAnswers(folder)
        quotes = {group["quote"] for group in groups_of(answers, "price")}
        self.assertEqual(quotes, {support.QUOTE})


class AccessFailsClosedTests(RobustCase):
    """An access row that cannot be read may have been a revocation."""

    def ask(self, folder: Folder, at: str, viewer: str = LEAD) -> Dict[str, Any]:
        return support.ask(folder.engine(), at, viewer=viewer)

    def test_an_unreadable_entry_refuses_its_viewer_from_its_instant(self) -> None:
        rows = support.tables(access=[access(), access("a-back", at=ist("16:00"))])
        broken = dict(access("a-broken", at=ist("15:00")), state=None)
        folder = Folder(self, swept(rows, (LEAD, ANALYST))).add("access", broken)
        self.assertIsNotNone(self.ask(folder, ist("14:59:59"))["agreement"])
        self.assertEqual(self.ask(folder, ist("15:00")), NO_ANSWER)
        self.assertEqual(self.ask(folder, ist("15:59:59")), NO_ANSWER)
        # A later readable grant decides, as it would after a real revocation.
        self.assertIsNotNone(self.ask(folder, ist("16:00"))["agreement"])
        self.assertSameAnswers(folder)

    def test_a_tie_with_an_unreadable_entry_is_refused(self) -> None:
        rows = support.tables(access=[access(), access("a-tie", at=ist("15:00"))])
        broken = {"org": ORG, "room": support.ROOM, "viewer": LEAD, "at": ist("15:00")}
        folder = Folder(self, swept(rows)).add("access", broken)
        self.assertEqual(self.ask(folder, ist("15:30")), NO_ANSWER)
        self.assertSameAnswers(folder)

    def test_an_entry_without_a_readable_instant_refuses_its_viewer_always(self) -> None:
        rows = support.tables(access=[access(), access("a-late", at=ist("17:00"))])
        folder = Folder(self, swept(rows, (LEAD, ANALYST))).add(
            "access", access("a-when", at="soon")
        )
        for at in (ist("09:00", "2026-12-10"), ist("14:00"), ist("18:00")):
            self.assertEqual(self.ask(folder, at), NO_ANSWER)
        self.assertSameAnswers(folder)

    def test_a_grant_that_cannot_be_read_grants_nothing(self) -> None:
        no_id = access("x", at=ist("13:00"), viewer=ANALYST)
        del no_id["id"]
        folder = Folder(self, swept(support.tables(), (LEAD, ANALYST))).add("access", no_id)
        self.assertEqual(self.ask(folder, ist("14:00"), viewer=ANALYST), NO_ANSWER)
        self.assertIsNotNone(self.ask(folder, ist("14:00"))["agreement"])
        self.assertSameAnswers(folder)

    def test_only_that_viewer_that_room_and_that_organisation_are_closed(self) -> None:
        elsewhere = [
            dict(access("b-1", at="soon"), viewer=ANALYST),
            dict(access("b-2", at="soon"), room="room-other"),
            dict(access("b-3", at="soon"), org=OTHER_ORG),
        ]
        folder = Folder(self, swept(support.tables(), (LEAD, ANALYST))).add("access", *elsewhere)
        self.assertEqual(self.ask(folder, ist("14:00")), support.expected_answer())
        self.assertEqual(folder.engine().report.count, 3)
        self.assertSameAnswers(folder)

    def test_an_entry_naming_no_readable_viewer_cannot_be_placed(self) -> None:
        cases = [
            dict(access("c-1"), viewer=7),
            dict(access("c-2"), room=""),
            dict(access("c-3"), org=None),
        ]
        folder = Folder(self, swept(support.tables())).add("access", *cases)
        self.assertEqual(self.ask(folder, ist("14:00")), support.expected_answer())
        self.assertSameAnswers(folder)

    def test_a_stand_in_entry_never_disturbs_a_real_one_of_the_same_id(self) -> None:
        engine = Folder(self, support.tables()).add(
            "access", dict(access("a-x", at=ist("15:00")), state=7)
        ).engine()
        store = engine.store
        self.assertEqual(store.counts()["access"], 1)
        self.assertEqual(store.ingest("access", access("a-x", at=ist("15:00"))).status, ADDED)
        self.assertEqual(support.ask(engine, ist("15:10")), NO_ANSWER)
        # Replacing the real entry must take out the real one, not its stand-in.
        self.assertEqual(store.ingest("access", access("a-x", at=ist("15:05"))).status, REPLACED)
        self.assertEqual(support.ask(engine, ist("15:02")), NO_ANSWER)
        self.assertIsNotNone(support.ask(engine, ist("15:10"))["agreement"])
        self.assertIsNotNone(support.ask(engine, ist("14:59"))["agreement"])


class TaskFailsClosedTests(RobustCase):
    """A task with an unreadable row cannot be answered about."""

    def test_an_unreadable_version_of_the_task_withholds_every_answer(self) -> None:
        folder = Folder(self, swept(support.tables())).add("tasks", support.task(due=None))
        engine = folder.engine()
        self.assertEqual(engine.report.count, 1)
        self.assertEqual(support.ask(engine, ist("14:00")), NO_ANSWER)
        self.assertIsNone(engine.store.task(ORG, support.TASK))
        self.assertEqual(engine.store.counts()["tasks"], 1)
        answers = self.assertSameAnswers(folder)
        self.assertEqual(set(map(json.dumps, answers.values())), {json.dumps(NO_ANSWER)})

    def test_another_organisations_unreadable_task_changes_nothing_here(self) -> None:
        rows = swept(support.tables())
        clean = Folder(self, rows).engine_answers()
        folder = Folder(self, rows).add("tasks", theirs(support.task(at="yesterday")))
        self.assertEqual(self.assertSameAnswers(folder), clean)

    def test_a_task_row_without_a_readable_id_cannot_be_placed(self) -> None:
        rows = swept(support.tables())
        clean = Folder(self, rows).engine_answers()
        folder = Folder(self, rows).add("tasks", dict(support.task(), id=None))
        self.assertEqual(self.assertSameAnswers(folder), clean)


class QuestionLineTests(RobustCase):
    """One output line per usable question id, from both answerers."""

    def test_both_answerers_treat_question_lines_alike(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        questions = [
            good,
            dict(good, id="q-2", at="2026-12-14T14:00"),
            dict(good, id="q-3", viewer=None),
            dict(good, id=""),
            {key: value for key, value in good.items() if key != "id"},
            dict(good, id="q-4", at=utc("08:30:00")),
            dict(good, text="Asked again."),
            dict(good, id="q-2", at="2026-12-14T14:00"),
            dict(good, id="q-5", at="2026-12-14T14:00:00.5+05:30"),
        ]
        folder = Folder(self, support.tables(questions=questions))
        folder.append("questions", '{"id": "q-6", ', '"q-7"')
        answers = self.assertSameAnswers(folder)
        self.assertEqual(list(answers), ["q-1", "q-2", "q-3", "q-4", "q-5"])
        self.assertEqual(answers["q-1"], support.expected_answer())
        self.assertEqual(answers["q-4"], support.expected_answer())
        for nulls in ("q-2", "q-3", "q-5"):
            self.assertEqual(answers[nulls], NO_ANSWER)
        # The replayed unreadable line is counted too, though it adds no line.
        self.assertEqual(folder.engine().report.count, 8)

    def test_both_answerers_refuse_an_id_reused_for_another_question(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        for second in (dict(good, at=ist("15:00")), dict(good, at="noon")):
            with self.subTest(second=second):
                folder = Folder(self, support.tables(questions=[good, second]))
                with self.assertRaises(DataError):
                    folder.engine()
                with self.assertRaises(baseline.DataError):
                    folder.baseline_run()


class FileLevelErrorTests(RobustCase):
    """Without a whole, readable file there is nothing to skip to."""

    def test_a_file_that_is_not_utf8_is_refused_at_its_line(self) -> None:
        folder = Folder(self, support.tables()).append("chat", "")
        with open(folder.path / "chat.jsonl", "ab") as handle:
            handle.write(b'{"id": "\xff"}\n')
        for strict in (False, True):
            with self.subTest(strict=strict), self.assertRaises(DataError) as raised:
                folder.engine(strict=strict)
            self.assertEqual(str(raised.exception), "chat.jsonl:2: not valid UTF-8")
        with self.assertRaises(baseline.DataError):
            folder.baseline_run()

    def test_a_byte_order_mark_is_tolerated(self) -> None:
        folder = Folder(self, support.tables(questions=[support.question(ist("14:00"))]))
        path = folder.path / "tasks.jsonl"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        self.assertEqual(folder.engine().report.count, 0)
        self.assertEqual(self.assertSameAnswers(folder)["q-1"], support.expected_answer())

    def test_report_mode_of_read_jsonl(self) -> None:
        folder = Folder(self, {"rows": []})
        folder.append("rows", '{"id": "a"}', "", "[1]", "{", '{"id": "b"}')
        report = LoadReport()
        got = list(read_jsonl(folder.path / "rows.jsonl", report))
        self.assertEqual(got, [(1, {"id": "a"}), (5, {"id": "b"})])
        self.assertEqual(report.count, 2)
        self.assertEqual(
            [note.split(": ", 1)[0] for note in report.notes], ["rows.jsonl:3", "rows.jsonl:4"]
        )


def groups_of(answers: Mapping[str, Any], name: str) -> List[Dict[str, Any]]:
    """Every non-null group ``name`` among ``answers``."""
    return [groups[name] for groups in answers.values() if groups[name] is not None]


def parsed(table: str, row: Row) -> Any:
    return PARSERS[table](row)


class VersionPrecedenceTests(RobustCase):
    """Two versions of one record end in the same state whichever arrives first."""

    def both_orders(self, table: str, first: Row, second: Row) -> Tuple[str, str, Store, Store]:
        one, two = Store(), Store()
        a = (one.ingest(table, first).status, one.ingest(table, second).status)
        b = (two.ingest(table, second).status, two.ingest(table, first).status)
        self.assertEqual(a[0], ADDED)
        self.assertEqual(b[0], ADDED)
        self.assertEqual(one.record(table, ORG, first["id"]), two.record(table, ORG, first["id"]))
        return a[1], b[1], one, two

    def test_the_later_version_wins_in_either_order(self) -> None:
        early = hold("m-hold", ist("14:00"), delivery="bounced")
        late = hold("m-hold", ist("14:00:01"))
        forward, backward, store, _ = self.both_orders("mail", early, late)
        self.assertEqual((forward, backward), (REPLACED, SUPERSEDED))
        self.assertEqual(store.record("mail", ORG, "m-hold").delivery, "delivered")

    def test_on_the_same_instant_the_higher_content_wins_in_either_order(self) -> None:
        one = hold("m-hold", ist("14:00"), delivery="bounced")
        two = hold("m-hold", ist("14:00"))
        if canonical(parsed("mail", one)) > canonical(parsed("mail", two)):
            high, low = one, two
        else:
            high, low = two, one
        forward, backward, store, _ = self.both_orders("mail", low, high)
        self.assertEqual((forward, backward), (REPLACED, SUPERSEDED))
        self.assertEqual(store.record("mail", ORG, "m-hold"), parsed("mail", high))

    def test_staff_versions_are_ranked_by_content(self) -> None:
        one = support.staff(support.OWNER, email="a@buyer.example")
        two = support.staff(support.OWNER, email="b@buyer.example")
        forward, backward, store, other = self.both_orders("staff", one, two)
        self.assertEqual((forward, backward), (REPLACED, SUPERSEDED))
        self.assertEqual(store.staff_by_email(ORG, "b@buyer.example").id, support.OWNER)
        self.assertIsNone(other.staff_by_email(ORG, "a@buyer.example"))

    def test_documents_differing_only_in_text_are_ranked_by_its_digest(self) -> None:
        plain = quote()
        noted = dict(plain, text=plain["text"] + "\nThank you.")
        self.assertEqual(parsed("documents", plain), parsed("documents", noted))
        forward, backward, store, _ = self.both_orders("documents", plain, noted)
        self.assertEqual({forward, backward}, {REPLACED, SUPERSEDED})
        winner = plain if text_digest(plain["text"]) > text_digest(noted["text"]) else noted
        self.assertEqual(forward == REPLACED, winner is noted)
        self.assertEqual(store.ingest("documents", winner).status, DUPLICATE)

    def test_three_versions_converge_in_every_order(self) -> None:
        base = quote()
        versions = [
            base,
            dict(base, text=base["text"] + "\nThank you."),
            dict(base, title="Renewal FINAL r1 (resent)"),
        ]
        orders = [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)]
        held = set()
        for order in orders:
            store = Store()
            for position in order:
                store.ingest("documents", versions[position])
            kept = store.record("documents", ORG, support.QUOTE)
            held.add((kept, store._orgs[ORG].digests[support.QUOTE]))
        self.assertEqual(len(held), 1)

    def test_a_folder_with_two_versions_answers_alike_in_both_orders(self) -> None:
        early = chat("c-1", "Pause supplier contact until Friday.", ist("13:00"))
        late = chat("c-1", "Go ahead.", ist("13:30"))
        tie = chat("c-1", "Go ahead with the capacity request.", ist("13:30"))
        cases = {"later instant": (early, late), "same instant": (late, tie)}
        for name, (first, second) in cases.items():
            with self.subTest(case=name):
                got = []
                for chats in ([first, second], [second, first]):
                    rows = swept(support.tables(chats=chats))
                    got.append(self.assertSameAnswers(Folder(self, rows)))
                self.assertEqual(got[0], got[1])
                paused = {group["paused"] for group in groups_of(got[0], "approval")}
                self.assertEqual(paused, {False})

    def test_a_superseded_version_affects_no_question(self) -> None:
        engine = support.load(chats=[chat("c-1", "Go ahead.", ist("13:30"))])
        engine = Engine(engine.store, [support.question(ist("14:00"))])
        change = engine.apply("chat", chat("c-1", "Pause supplier contact.", ist("13:00")))
        self.assertEqual(change.status, SUPERSEDED)
        self.assertFalse(change.applies_at(parse_instant(ist("18:00"))))
        self.assertEqual(engine.affected(change), [])


if __name__ == "__main__":
    unittest.main()
