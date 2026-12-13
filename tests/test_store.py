"""The store: idempotent ingest, organisation isolation, versions, load order."""

from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Sequence, Tuple

from chief.engine import Engine
from chief.store import (
    ADDED,
    DUPLICATE,
    REPLACED,
    SUPERSEDED,
    Change,
    DataError,
    Store,
    Timeline,
    read_jsonl,
)
from chief.timeutil import parse_instant
from tests import support
from tests.support import (
    BACKUP,
    LEAD,
    ORG,
    OTHER_ORG,
    OWNER,
    ROOM,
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
    staff,
    utc,
)

SHIPPED = support.REPO / "data" / "1000" / "renewal"
MID = ist("16:00")


class Stamped(NamedTuple):
    """The least a timeline needs of a row."""

    id: str
    at: int


class TimelineTests(unittest.TestCase):
    """Rows stay ordered by instant, then id, however they arrive."""

    ROWS = [Stamped(*pair) for pair in (("b", 10), ("a", 10), ("c", 5), ("d", 20), ("e", 10))]
    ORDERED = [Stamped(*pair) for pair in (("c", 5), ("a", 10), ("b", 10), ("e", 10), ("d", 20))]

    def _line(self, rows: Sequence[Stamped]) -> Timeline:
        line = Timeline()
        for row in rows:
            line.add(row)
        return line

    def test_order_is_independent_of_arrival(self) -> None:
        for seed in range(6):
            rows = list(self.ROWS)
            random.Random(seed).shuffle(rows)
            with self.subTest(seed=seed):
                line = self._line(rows)
                self.assertEqual(line.rows, self.ORDERED)
                self.assertEqual(line.ats, [5, 10, 10, 10, 20])

    def test_visible_includes_the_instant_itself(self) -> None:
        line = self._line(self.ROWS)
        self.assertEqual(line.visible(4), [])
        self.assertEqual(line.visible(5), self.ORDERED[:1])
        self.assertEqual(line.visible(9), self.ORDERED[:1])
        self.assertEqual(line.visible(10), self.ORDERED[:4])
        self.assertEqual(line.visible(19), self.ORDERED[:4])
        self.assertEqual(line.visible(20), self.ORDERED)

    def test_latest_breaks_ties_on_the_id(self) -> None:
        line = self._line(self.ROWS)
        self.assertIsNone(line.latest(4))
        self.assertEqual(line.latest(5), Stamped("c", 5))
        self.assertEqual(line.latest(10), Stamped("e", 10))
        self.assertEqual(line.latest(99), Stamped("d", 20))

    def test_latest_tied_returns_every_row_of_the_latest_instant(self) -> None:
        line = self._line(self.ROWS)
        self.assertEqual(line.latest_tied(4), [])
        self.assertEqual(line.latest_tied(7), [Stamped("c", 5)])
        self.assertEqual(line.latest_tied(15), self.ORDERED[1:4])
        self.assertEqual(line.latest_tied(20), [Stamped("d", 20)])

    def test_remove_takes_out_exactly_that_row(self) -> None:
        line = self._line(self.ROWS)
        line.remove(Stamped("b", 10))
        self.assertEqual(line.rows, [row for row in self.ORDERED if row.id != "b"])
        self.assertEqual(len(line), 4)
        self.assertEqual(line.ats, [5, 10, 10, 20])


def snapshot(store: Store) -> Tuple[Dict[str, int], int, List[str], int]:
    """Everything observable about a store that an ingest could move."""
    return store.counts(), store.version(ORG, ROOM), store.orgs(), store.room_count()


class IngestTests(unittest.TestCase):
    """A replayed record changes nothing; a changed one replaces; a new one is added."""

    def setUp(self) -> None:
        # At least one row in every table, so each can be replayed.
        parts = {
            "mails": [letter(), hold("m-hold", ist("14:00"))],
            "signoffs": [signoff("v-fin", support.FINANCE, "cleared", ist("13:10"))],
            "chats": [chat("c-1", "Keep the buses.", ist("13:00"))],
            "handoffs": [handoff("h-1", ist("13:00"), status="proposed")],
            "reminders": [reminder("r-1", ist("12:00"))],
            "riders": [rider("d-rider")],
        }
        self.rows = support.tables(**parts)
        self.engine = support.load(**parts)
        self.store = self.engine.store

    def test_every_table_has_a_row_to_replay(self) -> None:
        self.assertEqual({table for table, _ in support.each_table(self.rows)}, set(support.TABLES))

    def test_replaying_any_record_is_a_duplicate_that_moves_nothing(self) -> None:
        before = snapshot(self.store)
        answer = support.ask(self.engine, MID)
        for table, row in support.each_table(self.rows):
            with self.subTest(table=table, id=row["id"]):
                change = self.store.ingest(table, row)
                self.assertEqual(change.status, DUPLICATE)
                self.assertEqual(
                    (change.table, change.record_id, change.org), (table, row["id"], ORG)
                )
                self.assertFalse(change.applies_at(parse_instant(MID)))
        self.assertEqual(snapshot(self.store), before)
        self.assertEqual(support.recalled(self.engine, MID), (answer, True))

    def test_same_instant_in_another_spelling_is_still_a_duplicate(self) -> None:
        before = snapshot(self.store)
        respelled = hold("m-hold", utc("08:30:00"))
        self.assertEqual(self.store.ingest("mail", respelled).status, DUPLICATE)
        self.assertEqual(snapshot(self.store), before)

    def test_a_field_no_answer_depends_on_does_not_make_a_new_version(self) -> None:
        before = snapshot(self.store)
        noisy = dict(hold("m-hold", ist("14:00")), folder="Sent", flags=["seen"])
        self.assertEqual(self.store.ingest("mail", noisy).status, DUPLICATE)
        self.assertEqual(snapshot(self.store), before)

    def test_changed_content_recorded_later_replaces_the_earlier_copy(self) -> None:
        counts, version, _, _ = snapshot(self.store)
        self.assertEqual(support.ask(self.engine, MID)["followup"]["receipt"], "m-hold")
        bounced = hold("m-hold", ist("14:00:01"), delivery="bounced")
        change = self.store.ingest("mail", bounced)
        self.assertEqual(
            change, Change(REPLACED, "mail", "m-hold", ORG, ROOM, parse_instant(ist("14:00")))
        )
        self.assertEqual(self.store.counts(), counts)
        self.assertEqual(self.store.version(ORG, ROOM), version + 1)
        self.assertIsNone(support.ask(self.engine, MID)["followup"]["receipt"])
        self.assertEqual(self.store.ingest("mail", bounced).status, DUPLICATE)
        self.assertEqual(self.store.version(ORG, ROOM), version + 1)

    def test_replacement_takes_effect_from_the_earlier_of_the_two_instants(self) -> None:
        later = self.store.ingest("mail", hold("m-hold", ist("14:30")))
        self.assertEqual((later.status, later.since), (REPLACED, parse_instant(ist("14:00"))))
        self.assertTrue(later.applies_at(parse_instant(ist("14:00"))))
        self.assertFalse(later.applies_at(parse_instant(ist("13:59:59"))))

    def test_a_version_recorded_earlier_than_the_one_held_is_superseded(self) -> None:
        before = snapshot(self.store)
        answer = support.ask(self.engine, MID)
        earlier = self.store.ingest("mail", hold("m-hold", ist("13:30"), delivery="bounced"))
        self.assertEqual(
            earlier, Change(SUPERSEDED, "mail", "m-hold", ORG, ROOM, parse_instant(ist("13:30")))
        )
        self.assertFalse(earlier.applies_at(parse_instant(ist("18:00"))))
        self.assertEqual(snapshot(self.store), before)
        self.assertEqual(support.recalled(self.engine, MID), (answer, True))

    def test_a_new_id_is_added(self) -> None:
        counts, version, _, _ = snapshot(self.store)
        change = self.store.ingest("chat", chat("c-2", "Go ahead.", ist("13:30")))
        self.assertEqual(
            change, Change(ADDED, "chat", "c-2", ORG, ROOM, parse_instant(ist("13:30")))
        )
        self.assertEqual(self.store.counts(), dict(counts, chat=counts["chat"] + 1))
        self.assertEqual(self.store.version(ORG, ROOM), version + 1)
        self.assertEqual(support.ask(self.engine, MID)["approval"]["instruction"], "c-2")

    def test_same_id_in_another_table_is_a_different_record(self) -> None:
        change = self.store.ingest("chat", chat("m-hold", "Sent it.", ist("14:05"), writer=OWNER))
        self.assertEqual(change.status, ADDED)
        self.assertEqual(support.ask(self.engine, MID)["followup"]["receipt"], "m-hold")

    def test_a_record_that_moves_room_touches_both_rooms(self) -> None:
        version = self.store.version(ORG, ROOM)
        other_room = self.store.version(ORG, "room-other")
        moved = dict(hold("m-hold", ist("14:00")), room="room-other")
        change = self.store.ingest("mail", moved)
        self.assertEqual((change.status, change.room), (REPLACED, None))
        self.assertEqual(self.store.version(ORG, ROOM), version + 1)
        self.assertEqual(self.store.version(ORG, "room-other"), other_room + 1)
        self.assertIsNone(support.ask(self.engine, MID)["followup"]["receipt"])

    def test_staff_changes_reach_every_room_of_the_organisation(self) -> None:
        version = self.store.version(ORG, ROOM)
        other_room = self.store.version(ORG, "room-other")
        same = self.store.ingest("staff", staff(OWNER))
        self.assertEqual((same.status, same.room, same.since), (DUPLICATE, None, None))
        self.assertEqual(self.store.version(ORG, ROOM), version)
        # Staff carry no instant, so content ranks the versions: this address
        # sorts after the old one and wins in any delivery order.
        moved = self.store.ingest("staff", staff(OWNER, email="z-owner@new.example"))
        self.assertEqual(moved, Change(REPLACED, "staff", OWNER, ORG, None, None))
        self.assertTrue(moved.applies_at(0))
        self.assertEqual(self.store.version(ORG, ROOM), version + 1)
        self.assertEqual(self.store.version(ORG, "room-other"), other_room + 1)
        # The reservation was sent from the old address, which is nobody's now.
        self.assertIsNone(support.ask(self.engine, MID)["followup"]["receipt"])
        added = self.store.ingest("staff", staff("s-new"))
        self.assertEqual(added, Change(ADDED, "staff", "s-new", ORG, None, None))
        self.assertEqual(self.store.version(ORG, ROOM), version + 2)

    def test_malformed_input_is_refused_and_leaves_the_store_as_it_was(self) -> None:
        before = snapshot(self.store)
        good = hold("m-new", ist("14:10"))
        bad: List[Tuple[Any, Any]] = [
            ("letters", good),
            (None, good),
            ("mail", [good]),
            ("mail", "m-new"),
            ("mail", {key: value for key, value in good.items() if key != "id"}),
            ("mail", dict(good, id="")),
            ("mail", dict(good, id=7)),
            ("mail", dict(good, org=None)),
            ("mail", dict(good, room=None)),
            ("mail", dict(good, at="2026-12-14T14:10")),
            ("mail", dict(good, at=None)),
            ("mail", dict(good, files="d-quote-1")),
            ("mail", dict(good, body=["HOLD"])),
            ("policy", dict(policy("p-new"), max_bps="600")),
            ("policy", dict(policy("p-new"), year_one_limit=5.5)),
            ("documents", dict(quote("d-new"), revision="2")),
            ("documents", dict(quote("d-new"), effective="soon")),
            ("tasks", dict(support.task("t-new"), due=None)),
            ("reminders", dict(reminder("r-new", ist("12:00")), due="15:15")),
        ]
        for table, record in bad:
            with self.subTest(table=table, record=record), self.assertRaises(DataError):
                self.store.ingest(table, record)
        self.assertEqual(snapshot(self.store), before)

    def test_change_applies_from_its_instant_onwards(self) -> None:
        change = self.store.ingest("chat", chat("c-2", "Go ahead.", ist("13:30")))
        self.assertFalse(change.applies_at(parse_instant(ist("13:29:59"))))
        self.assertTrue(change.applies_at(parse_instant(ist("13:30:00"))))
        self.assertTrue(change.applies_at(parse_instant(ist("18:00"))))


def foreign(rows: Dict[str, List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    """Re-file every row of a dataset under the other organisation."""
    return {
        table: [dict(row, org=OTHER_ORG) for row in table_rows]
        for table, table_rows in rows.items()
        if table != "questions"
    }


def lookalike() -> Dict[str, List[Dict[str, Any]]]:
    """A dataset reusing every id of the default one, with a different story.

    Its contract names another desk and price, its quotation is a higher
    revision, its officers have cleared it, its VP has paused contact, the
    task has changed hands, a reservation has been delivered and the lead's
    access is revoked.
    """
    text = support.agreement_text(
        desk="other-desk@supplier.example", lines=(("Fleet", 100000, "month"),)
    )
    return support.tables(
        task={"owner": BACKUP, "due": ist("12:00")},
        agreement={"text": text},
        riders=[rider("d-rider")],
        quotes=[quote(revision=9, lines=[("Fleet", 150000, "month")])],
        mails=[letter(at=ist("13:55")), hold("m-hold", ist("14:00"))],
        policies=[policy(at=ist("13:00"), max_bps=1, year_one_limit=1, vp=LEAD, finance=OWNER)],
        signoffs=[
            signoff("v-fin", OWNER, "cleared", ist("13:10")),
            signoff("v-vp", LEAD, "exception", ist("13:20")),
        ],
        chats=[chat("c-pause", "Pause supplier contact.", ist("13:00"), writer=LEAD)],
        handoffs=[handoff("h-1", ist("13:00"), to=VP)],
        reminders=[reminder("r-1", ist("12:00"), owner=VP)],
        access=[access(), access("a-revoke", "revoke", at=ist("13:00"))],
        staff=[staff(person, email=f"{person}@other.example") for person in (LEAD, OWNER, VP)],
    )


class OrganisationIsolationTests(unittest.TestCase):
    """Another organisation may reuse the room and every id without any effect."""

    maxDiff = None

    def setUp(self) -> None:
        self.other = foreign(lookalike())
        self.engine = support.load(more=self.other)
        self.alone = support.load()

    def test_answers_ignore_the_other_organisation(self) -> None:
        for asked in (ist("14:00"), MID, ist("17:00"), ist("18:00")):
            with self.subTest(asked=asked):
                self.assertEqual(
                    support.ask(self.engine, asked), support.ask(self.alone, asked)
                )
        self.assertEqual(
            support.ask(self.engine, ist("14:00")), support.expected_answer()
        )

    def test_a_perfect_reservation_in_the_other_organisation_is_not_a_receipt(self) -> None:
        mine_but_theirs = dict(hold("m-foreign", ist("14:00")), org=OTHER_ORG)
        engine = support.load(more={"mail": [mine_but_theirs]})
        self.assertIsNone(support.ask(engine, MID)["followup"]["receipt"])
        self.assertEqual(support.ask(engine, MID)["followup"]["state"], "overdue")

    def test_the_other_organisation_gets_its_own_answer(self) -> None:
        theirs = support.ask(self.engine, MID, org=OTHER_ORG)
        self.assertEqual(theirs, dict.fromkeys(support.GROUPS))
        # With the revocation gone, its answer is built from its own records only.
        other = {
            table: [row for row in rows if row["id"] != "a-revoke"]
            for table, rows in self.other.items()
        }
        engine = support.load(more=other)
        theirs = support.ask(engine, MID, org=OTHER_ORG)
        self.assertEqual(theirs["agreement"]["desk"], "other-desk@supplier.example")
        self.assertEqual(theirs["agreement"]["current"], 1200000 + 480000)
        self.assertEqual(theirs["price"]["annual"], 1800000)
        self.assertEqual(theirs["approval"]["cleared"], True)
        self.assertEqual(theirs["followup"]["owner"], VP)
        self.assertEqual(support.ask(engine, MID), support.ask(self.alone, MID))

    def test_a_grant_in_the_other_organisation_opens_nothing_here(self) -> None:
        theirs = dict(access("a-theirs", at=ist("13:30")), org=OTHER_ORG)
        engine = support.load(
            access=[access(), access("a-revoke", "revoke", at=ist("13:00"))],
            more={"access": [theirs]},
        )
        self.assertEqual(support.ask(engine, MID), dict.fromkeys(support.GROUPS))

    def test_records_are_held_per_organisation(self) -> None:
        store = self.engine.store
        self.assertEqual(store.orgs(), sorted([ORG, OTHER_ORG]))
        self.assertEqual(store.room_count(), 2)
        mine = store.record("documents", ORG, support.AGREEMENT)
        theirs = store.record("documents", OTHER_ORG, support.AGREEMENT)
        self.assertEqual(mine.terms.desk, support.DESK)
        self.assertEqual(theirs.terms.desk, "other-desk@supplier.example")
        self.assertEqual(store.task(ORG, support.TASK).owner, OWNER)
        self.assertEqual(store.task(OTHER_ORG, support.TASK).owner, BACKUP)
        self.assertIsNone(store.task("nobody", support.TASK))
        self.assertIsNone(store.staff(OTHER_ORG, support.FINANCE))
        self.assertEqual(store.staff_by_email(ORG, support.email_of(OWNER)).id, OWNER)
        self.assertIsNone(store.staff_by_email(OTHER_ORG, support.email_of(OWNER)))
        self.assertIsNone(store.staff_by_email(ORG, f"{OWNER}@other.example"))

    def test_counts_cover_both_organisations(self) -> None:
        alone, both = self.alone.store.counts(), self.engine.store.counts()
        for table, rows in self.other.items():
            with self.subTest(table=table):
                self.assertEqual(both[table], alone[table] + len(rows))

    def test_ingest_for_one_organisation_never_replaces_or_moves_the_other(self) -> None:
        store = self.alone.store
        version = store.version(ORG, ROOM)
        answer = support.ask(self.alone, MID)
        for table, rows in self.other.items():
            for row in rows:
                with self.subTest(table=table, id=row["id"]):
                    change = store.ingest(table, row)
                    self.assertEqual((change.status, change.org), (ADDED, OTHER_ORG))
        self.assertEqual(store.version(ORG, ROOM), version)
        self.assertEqual(support.recalled(self.alone, MID), (answer, True))
        self.assertEqual(support.ask(self.alone, MID), support.ask(support.load(), MID))


class RoomIsolationTests(unittest.TestCase):
    """Records of another room of the same organisation never count."""

    def test_records_in_another_room_change_nothing(self) -> None:
        elsewhere = lookalike()
        more = {
            table: [dict(row, id="x-" + row["id"], room="room-other") for row in rows]
            for table, rows in elsewhere.items()
            if table not in ("questions", "staff", "tasks")
        }
        engine = support.load(more=more)
        alone = support.load()
        for asked in (ist("14:00"), MID, ist("17:00")):
            with self.subTest(asked=asked):
                self.assertEqual(support.ask(engine, asked), support.ask(alone, asked))

    def test_quote_and_letter_must_be_in_the_task_room(self) -> None:
        second = dict(quote("d-quote-2", 2, at=ist("13:30")), room="room-other")
        its_letter = dict(letter("m-letter-2", "d-quote-2", at=ist("13:35")), room="room-other")
        engine = support.load(more={"documents": [second], "mail": [its_letter]})
        self.assertEqual(support.ask(engine, MID)["price"], support.expected("price"))


class VersionTests(unittest.TestCase):
    """The version of a room moves exactly when an answer for it may."""

    def test_unknown_places_are_at_version_zero(self) -> None:
        store = support.load().store
        self.assertEqual(store.version("nobody", ROOM), 0)
        self.assertEqual(store.version(ORG, "room-none"), store.version(ORG, "room-void"))

    def test_only_the_touched_room_moves(self) -> None:
        store = support.load().store
        main, other = store.version(ORG, ROOM), store.version(ORG, "room-other")
        store.ingest("chat", dict(chat("c-9", "Hello.", ist("13:00")), room="room-other"))
        self.assertEqual(store.version(ORG, ROOM), main)
        self.assertEqual(store.version(ORG, "room-other"), other + 1)
        store.ingest("chat", chat("c-1", "Hello.", ist("13:00")))
        self.assertEqual(store.version(ORG, ROOM), main + 1)
        self.assertEqual(store.version(ORG, "room-other"), other + 1)

    def test_version_counts_changes_and_ignores_replays(self) -> None:
        store = support.load().store
        start = store.version(ORG, ROOM)
        rows = [chat(f"c-{number}", "Hello.", ist("13:00")) for number in range(5)]
        for row in rows + rows:
            store.ingest("chat", row)
        self.assertEqual(store.version(ORG, ROOM), start + 5)


def shuffled_copy(source: Path, target: Path, seed: int) -> Path:
    """Copy a data folder with the lines of every file in another order."""
    target.mkdir(parents=True)
    rng = random.Random(seed)
    for path in sorted(source.glob("*.jsonl")):
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if seed < 0:
            lines.reverse()
        else:
            rng.shuffle(lines)
        (target / path.name).write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return target


def answers(engine: Engine) -> Dict[str, Any]:
    """Every loaded question's answer, by question id."""
    return dict(engine.answer_all())


class LoadOrderTests(unittest.TestCase):
    """Arrival order proves nothing: any order of the same records answers alike."""

    def test_shuffled_shipped_data_gives_identical_answers(self) -> None:
        reference = answers(Engine.from_folder(SHIPPED))
        self.assertEqual(len(reference), 121)
        with tempfile.TemporaryDirectory(prefix="chief-test-") as scratch:
            for seed in (-1, 7, 2026):
                with self.subTest(seed=seed):
                    folder = shuffled_copy(SHIPPED, Path(scratch) / f"seed{seed}", seed)
                    self.assertEqual(answers(Engine.from_folder(folder)), reference)

    def test_live_ingest_in_any_order_matches_a_folder_load(self) -> None:
        reference = Engine.from_folder(SHIPPED)
        rows = [
            (table, record)
            for table in support.TABLES
            for _, record in read_jsonl(SHIPPED / f"{table}.jsonl")
        ]
        random.Random(11).shuffle(rows)
        live = Engine(Store(), reference.questions)
        for table, record in rows:
            self.assertEqual(live.apply(table, record).status, ADDED)
        self.assertEqual(answers(live), answers(reference))
        self.assertEqual(live.store.counts(), reference.store.counts())

    def test_records_tied_on_the_instant_are_ordered_by_id_not_arrival(self) -> None:
        tied: Dict[str, List[Dict[str, Any]]] = {
            "riders": [
                rider("d-rider-a", (("Standby vehicles", 10000, "month"),)),
                rider("d-rider-b", (("Standby vehicles", 20000, "month"),)),
            ],
            "policies": [policy("p-a"), policy("p-b", max_bps=100)],
            "mails": [
                letter("m-letter-a"),
                letter("m-letter-b"),
                hold("m-hold-b", ist("14:00"), sender=support.email_of(LEAD)),
                hold("m-hold-a", ist("14:00"), sender=support.email_of(LEAD)),
            ],
            "handoffs": [handoff("h-a", ist("13:00")), handoff("h-b", ist("13:00"), to=VP)],
            "reminders": [
                reminder("r-a", ist("12:00")),
                reminder("r-b", ist("12:00"), status="closed"),
            ],
            "chats": [
                chat("c-a", "Pause supplier contact.", ist("13:00")),
                chat("c-b", "Go ahead.", ist("13:00")),
            ],
            "signoffs": [
                signoff("v-a", VP, "approved", ist("13:20")),
                signoff("v-b", VP, "hold", ist("13:20")),
            ],
        }
        forward = support.load(**tied)
        backward = support.load(**{name: rows[::-1] for name, rows in tied.items()})
        for asked in (ist("13:30"), MID):
            with self.subTest(asked=asked):
                self.assertEqual(support.ask(forward, asked), support.ask(backward, asked))
        got = support.ask(forward, MID)
        # "Latest" is the higher id of a tie; "first" is the lower.
        self.assertEqual(got["agreement"]["riders"], ["d-rider-b"])
        self.assertEqual(got["price"]["letter"], "m-letter-b")
        self.assertEqual(got["approval"]["policy"], "p-b")
        self.assertEqual(got["approval"]["instruction"], "c-b")
        self.assertEqual(got["approval"]["vp"], "v-b")
        self.assertEqual(got["followup"]["handoff"], "h-b")
        self.assertEqual(got["followup"]["receipt"], "m-hold-a")
        self.assertEqual(got["next"]["ledger"], "r-b")


class ReadTests(unittest.TestCase):
    """Problems with the input are reported by file and line, in one line."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory(prefix="chief-test-")
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)

    def _file(self, name: str, content: bytes) -> Path:
        path = self.folder / name
        path.write_bytes(content)
        return path

    def test_blank_lines_are_skipped_and_numbers_are_file_lines(self) -> None:
        path = self._file("rows.jsonl", b'{"id":"a"}\n\n   \n{"id":"b"}\r\n')
        self.assertEqual(list(read_jsonl(path)), [(1, {"id": "a"}), (4, {"id": "b"})])

    def test_last_line_needs_no_newline(self) -> None:
        path = self._file("rows.jsonl", b'{"id":"a"}\n{"id":"b"}')
        self.assertEqual([record["id"] for _, record in read_jsonl(path)], ["a", "b"])

    def test_invalid_json_names_the_file_and_line(self) -> None:
        path = self._file("rows.jsonl", b'{"id":"a"}\n{"id":\n')
        with self.assertRaises(DataError) as raised:
            list(read_jsonl(path))
        self.assertTrue(str(raised.exception).startswith("rows.jsonl:2:"), raised.exception)
        self.assertNotIn("\n", str(raised.exception))

    def test_a_line_that_is_not_an_object_is_refused(self) -> None:
        for content in (b"[1, 2]\n", b'"text"\n', b"7\n", b"null\n"):
            with self.subTest(content=content):
                path = self._file("rows.jsonl", content)
                with self.assertRaises(DataError) as raised:
                    list(read_jsonl(path))
                self.assertTrue(str(raised.exception).startswith("rows.jsonl:1:"))

    def test_bad_encoding_is_reported_at_its_line(self) -> None:
        path = self._file("rows.jsonl", b'{"id":"a"}\n{"id":"\xff\xfe"}\n')
        with self.assertRaises(DataError) as raised:
            list(read_jsonl(path))
        self.assertTrue(str(raised.exception).startswith("rows.jsonl:2:"))

    def test_missing_file_is_a_data_error(self) -> None:
        with self.assertRaises(DataError):
            list(read_jsonl(self.folder / "absent.jsonl"))

    def test_missing_folder_is_a_data_error(self) -> None:
        with self.assertRaises(DataError) as raised:
            Store.from_folder(self.folder / "absent")
        self.assertIn("absent", str(raised.exception))

    def test_missing_table_file_is_named(self) -> None:
        support.write_dataset(self.folder)
        (self.folder / "signoffs.jsonl").unlink()
        with self.assertRaises(DataError) as raised:
            Store.from_folder(self.folder)
        self.assertIn("signoffs.jsonl", str(raised.exception))

    def test_bad_record_names_file_line_and_field(self) -> None:
        support.write_dataset(self.folder, mails=[letter(), hold("m-hold", "14:00")])
        with self.assertRaises(DataError) as raised:
            Store.from_folder(self.folder, strict=True)
        message = str(raised.exception)
        self.assertTrue(message.startswith("mail.jsonl:2: field 'at':"), message)
        self.assertNotIn("\n", message)
        lenient = Store.from_folder(self.folder)
        self.assertEqual(lenient.report.count, 1)
        self.assertEqual(lenient.report.notes, [message])
        self.assertEqual(lenient.counts()["mail"], 1)

    def test_unknown_extra_fields_are_ignored(self) -> None:
        rows = support.tables()
        for table, row in support.each_table(rows):
            row["unexpected"] = {"nested": [1, 2, 3]}
        support.write_tables(self.folder, rows)
        engine = Engine.from_folder(self.folder)
        self.assertEqual(support.ask(engine, ist("14:00")), support.expected_answer())

    def test_empty_tables_load(self) -> None:
        support.write_tables(self.folder, {table: [] for table in support.TABLES + ("questions",)})
        engine = Engine.from_folder(self.folder)
        self.assertEqual(sum(engine.store.counts().values()), 0)
        self.assertEqual(support.ask(engine, ist("14:00")), dict.fromkeys(support.GROUPS))

    def test_duplicate_lines_in_a_file_are_held_once(self) -> None:
        rows = support.tables()
        doubled = {table: list(table_rows) * 2 for table, table_rows in rows.items()}
        support.write_tables(self.folder, doubled)
        engine = Engine.from_folder(self.folder)
        self.assertEqual(engine.store.counts(), support.load().store.counts())
        self.assertEqual(support.ask(engine, ist("14:00")), support.expected_answer())


class StaffAddressTests(unittest.TestCase):
    """Addresses resolve inside the organisation, deterministically."""

    def test_shared_address_resolves_to_the_lowest_id_in_any_order(self) -> None:
        shared = "shared@buyer.example"
        people = [staff(person, email=shared) for person in ("s-b", "s-a", "s-c")]
        for order in (people, people[::-1]):
            store = Store()
            for person in order:
                store.ingest("staff", person)
            self.assertEqual(store.staff_by_email(ORG, shared).id, "s-a")

    def test_address_follows_a_replaced_staff_record(self) -> None:
        store = Store()
        store.ingest("staff", staff("s-a", email="one@buyer.example"))
        store.ingest("staff", staff("s-b", email="one@buyer.example"))
        store.ingest("staff", staff("s-a", email="two@buyer.example"))
        self.assertEqual(store.staff_by_email(ORG, "one@buyer.example").id, "s-b")
        self.assertEqual(store.staff_by_email(ORG, "two@buyer.example").id, "s-a")
        store.ingest("staff", staff("s-b", email=None))
        self.assertIsNone(store.staff_by_email(ORG, "one@buyer.example"))

    def test_json_round_trip_of_builder_rows(self) -> None:
        rows = support.tables()
        self.assertEqual(json.loads(json.dumps(rows)), rows)


if __name__ == "__main__":
    unittest.main()
