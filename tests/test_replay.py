"""Advancing the clock through a renewal, and the proofs that replays are safe."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from chief import replay
from chief.engine import Engine
from chief.simulator import Draft
from chief.store import DataError, Store
from chief.timeutil import parse_instant

FOLDER = Path(__file__).resolve().parent.parent / "data" / "1000" / "renewal"

# The opening case of the shipped pilot data.
ORG = "TW"
TASK = "x79d7179279ab"
OPENING = "x29e267e6f08b"
REFUSED = "x1c2d4486a21a"
ACCEPTED_HANDOFF = "x130512d1091d"
RECEIPT = "x1621e74b446a"
LATER_RECORDS = [
    ("handoffs", ACCEPTED_HANDOFF),
    ("documents", "x35ec18e5b3f6"),
    ("mail", "x0ad7447ef945"),
    ("signoffs", "xdbe476a463e2"),
    ("signoffs", "xeec63472343e"),
    ("mail", RECEIPT),
]

ENGINE: Engine
RECORDS: List[Tuple[str, Dict[str, Any]]]


def setUpModule() -> None:
    global ENGINE, RECORDS
    ENGINE = Engine.from_folder(FOLDER)
    RECORDS = replay.read_records(FOLDER)


def all_selections() -> List[replay.Selection]:
    """Every task the loaded questions ask about, in file order."""
    seen: Dict[Tuple[str, str], replay.Selection] = {}
    for question in ENGINE.questions:
        key = (question["org"], question["task"])
        seen.setdefault(key, replay.Selection(key[0], key[1], None))
    return list(seen.values())


def actions(stops: List[Dict[str, Any]]) -> List[Optional[str]]:
    return [None if stop["refused"] else stop["groups"]["next"]["action"] for stop in stops]


@contextlib.contextmanager
def changed_copy(
    table: str, change: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]
) -> Iterator[Path]:
    """A temporary copy of the pilot folder with one table rewritten row by row.

    ``change`` returns the row to keep, possibly altered, or ``None`` to drop it.
    """
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch) / "renewal"
        shutil.copytree(FOLDER, folder)
        path = folder / f"{table}.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        kept = [row for row in map(change, rows) if row is not None]
        path.write_text("".join(json.dumps(row) + "\n" for row in kept), encoding="utf-8")
        yield folder


def run_cli(*argv: str) -> Tuple[int, str]:
    """Run the replay subcommand through its own registrar; return status and output."""
    parser = argparse.ArgumentParser(prog="chief")
    replay.add_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["replay", *argv])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status = args.handler(args)
    return status, out.getvalue()


class SelectionTest(unittest.TestCase):
    def test_the_default_is_the_task_asked_about_most(self) -> None:
        chosen = replay.select(ENGINE)
        self.assertEqual(chosen, replay.Selection(ORG, TASK, None))
        self.assertEqual(len(replay.requests(ENGINE, chosen)), 7)

    def test_a_question_selects_its_task_through_its_own_viewer(self) -> None:
        chosen = replay.select(ENGINE, question=OPENING)
        self.assertEqual((chosen.org, chosen.task), (ORG, TASK))
        asked = replay.requests(ENGINE, chosen)
        self.assertEqual(len(asked), 6)
        self.assertEqual({question["viewer"] for question in asked}, {chosen.viewer})

    def test_requests_come_in_time_order(self) -> None:
        for chosen in all_selections():
            instants = [parse_instant(q["at"]) for q in replay.requests(ENGINE, chosen)]
            self.assertEqual(instants, sorted(instants))

    def test_unknown_ids_are_reported_without_touching_the_records(self) -> None:
        for kwargs in ({"question": "nope"}, {"task": "nope"}, {"question": OPENING, "task": TASK}):
            with self.assertRaises(DataError):
                replay.select(ENGINE, **kwargs)
        with self.assertRaises(DataError):
            replay.select(Engine(Store()))

    def test_an_unknown_id_cannot_smuggle_control_characters_into_the_error(self) -> None:
        with self.assertRaises(DataError) as caught:
            replay.select(ENGINE, task="\x1b[31mred\x07")
        self.assertNotIn("\x1b", str(caught.exception))
        self.assertNotIn("\x07", str(caught.exception))


class PilotTimelineTest(unittest.TestCase):
    stops: List[Dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.stops = replay.timeline(ENGINE, replay.select(ENGINE))

    def test_the_stops_are_the_seven_requests_in_order(self) -> None:
        self.assertEqual(
            [stop["clock"] for stop in self.stops],
            ["4:12 pm", "4:12 pm", "4:24 pm", "4:36 pm", "4:43 pm", "4:48 pm", "5:01 pm"],
        )
        self.assertEqual(self.stops[0]["question"], OPENING)
        self.assertEqual(self.stops[1]["question"], REFUSED)

    def test_the_actions_run_from_request_hold_to_closed(self) -> None:
        hold = "request_hold"
        self.assertEqual(
            actions(self.stops), [hold, None, hold, hold, "review_price", "closed", "closed"]
        )

    def test_the_first_granted_stop_is_the_baseline(self) -> None:
        first = self.stops[0]
        self.assertTrue(first["baseline"])
        self.assertEqual(first["new_records"], [])
        self.assertGreater(first["records_on_file"], 0)
        self.assertFalse(first["changed"])
        self.assertEqual(set(first["state"]), set(replay.AREAS))
        self.assertTrue(all(first["state"][area] for area in replay.AREAS))
        self.assertIn("Arjun Mehta owns the promise", first["state"]["responsibility"][0])
        self.assertIn("revision 2", first["state"]["price"][0])
        self.assertIn("increase 10% (INR 5,28,000)", first["state"]["price"][0])
        self.assertIn("overdue", first["state"]["delivery"][0])

    def test_the_accepted_handoff_changes_the_owner(self) -> None:
        stop = self.stops[2]
        self.assertEqual([(r["table"], r["id"]) for r in stop["new_records"]], LATER_RECORDS[:1])
        self.assertEqual(stop["new_records"][0]["label"], "accepted handoff to Nisha Paul")
        self.assertEqual(stop["new_records"][0]["verdict"], "used")
        line = stop["changes"]["responsibility"][0]
        self.assertIn("Owner changed from Arjun Mehta to Nisha Paul", line)
        self.assertIn(f"handoff {ACCEPTED_HANDOFF} accepted at 4:20 pm", line)
        self.assertIn("reassigned from Arjun Mehta to Nisha Paul", stop["changes"]["reminder"][0])
        self.assertEqual(stop["changes"]["price"], [])
        self.assertEqual(stop["changes"]["delivery"], [])

    def test_the_new_quote_changes_the_price(self) -> None:
        stop = self.stops[3]
        self.assertEqual([(r["table"], r["id"]) for r in stop["new_records"]], LATER_RECORDS[1:3])
        letter = stop["new_records"][1]["label"]
        self.assertTrue(letter.startswith("quote revision 3 received from"))
        line = stop["changes"]["price"][0]
        self.assertIn("Valid offer is now revision 3: increase 4.09% (was 10%)", line)
        self.assertIn("INR 54,96,000", line)
        self.assertIn("within both policy limits", stop["changes"]["approval"][0])
        self.assertEqual(stop["changes"]["responsibility"], [])

    def test_both_sign_offs_change_the_approval_and_the_next_step(self) -> None:
        stop = self.stops[4]
        self.assertEqual(
            [r["label"].split(" by ")[0] for r in stop["new_records"]],
            ["sign-off: cleared", "sign-off: approved"],
        )
        self.assertIn("Price now has both required approvals", stop["changes"]["approval"])
        self.assertIn("from request_hold to review_price", stop["changes"]["next_step"][0])
        self.assertTrue(stop["still_needs_to_act"]["answer"])

    def test_the_delivered_hold_changes_delivery_and_withdraws_the_reminder(self) -> None:
        stop = self.stops[5]
        self.assertEqual(stop["new_records"][0]["label"], "HOLD delivered to booking desk")
        self.assertEqual(
            stop["changes"]["delivery"],
            [f"Reservation delivered at 4:47 pm: late but held (receipt {RECEIPT})"],
        )
        self.assertIn("to closed", stop["changes"]["next_step"][0])
        self.assertIn("Reminder withdrawn (cancel)", stop["changes"]["reminder"][0])
        self.assertEqual(stop["reminder"]["visible"], 0)

    def test_nothing_changes_after_the_cut_off_once_a_receipt_exists(self) -> None:
        last = self.stops[6]
        self.assertFalse(last["changed"])
        self.assertEqual(last["new_records"], [])
        self.assertEqual(last["groups"], self.stops[5]["groups"])

    def test_the_viewer_must_act_until_the_reservation_is_held(self) -> None:
        answers = [
            None if stop["refused"] else stop["still_needs_to_act"]["answer"] for stop in self.stops
        ]
        self.assertEqual(answers, [True, None, True, True, True, False, False])
        needs = self.stops[0]["still_needs_to_act"]
        self.assertEqual(needs["viewer_name"], "Leena Das")
        self.assertIn("Arjun Mehta should review and send a capacity-only request", needs["reason"])
        self.assertIn(RECEIPT, self.stops[5]["still_needs_to_act"]["reason"])

    def test_one_reminder_follows_the_task_and_is_then_withdrawn(self) -> None:
        seen = [
            None if stop["refused"] else (stop["reminder"]["proposal"], stop["reminder"]["visible"])
            for stop in self.stops
        ]
        moved, gone = ("replace", 1), ("cancel", 0)
        self.assertEqual(seen, [("keep", 1), None, moved, moved, moved, gone, gone])
        self.assertEqual(self.stops[0]["reminder"]["owner_name"], "Arjun Mehta")
        self.assertEqual(self.stops[2]["reminder"]["owner_name"], "Nisha Paul")
        self.assertTrue(self.stops[0]["reminder"]["surface_now"])
        granted = [stop for stop in self.stops if not stop["refused"]]
        self.assertTrue(all(stop["reminder"]["simulated"] for stop in granted))

    def test_the_groups_are_copies_of_the_answers(self) -> None:
        question = replay.requests(ENGINE, replay.select(ENGINE))[0]
        answer = ENGINE.answer(question)
        self.assertEqual(self.stops[0]["groups"], answer)
        self.assertIsNot(self.stops[0]["groups"]["next"], answer["next"])

    def test_the_timeline_is_plain_data_and_repeatable(self) -> None:
        again = replay.timeline(ENGINE, replay.select(ENGINE))
        self.assertEqual(json.dumps(self.stops), json.dumps(again))


class PrivacyTest(unittest.TestCase):
    def room_secrets(self) -> List[str]:
        """Strings that only someone who can see the pilot room could know."""
        task = ENGINE.store.task(ORG, TASK)
        secrets = [task.room, task.title, "Leena", "Arjun", "Nisha", "Vikram"]
        secrets += ["copperleaf", "PN-N12"]
        secrets += [
            record["id"]
            for _, record in RECORDS
            if record.get("org") == ORG and record.get("room") == task.room and record["id"] != TASK
        ]
        return secrets

    def test_a_refused_stop_says_only_what_the_request_said(self) -> None:
        stops = replay.timeline(ENGINE, replay.select(ENGINE, question=REFUSED))
        self.assertEqual(len(stops), 1)
        question = next(q for q in ENGINE.questions if q["id"] == REFUSED)
        self.assertEqual(
            stops[0],
            {
                "instant": "2026-12-14T16:12+05:30",
                "clock": "4:12 pm",
                "question": REFUSED,
                "viewer": question["viewer"],
                "refused": True,
                "viewer_name": None,
                "task_title": None,
                "groups": dict.fromkeys(("agreement", "price", "approval", "followup", "next")),
                "baseline": False,
                "records_on_file": None,
                "new_records": [],
                "state": {area: [] for area in replay.AREAS},
                "changes": {area: [] for area in replay.AREAS},
                "changed": False,
                "still_needs_to_act": None,
                "reminder": None,
            },
        )

    def test_a_refused_viewer_learns_nothing_from_any_view(self) -> None:
        chosen = replay.select(ENGINE, question=REFUSED)
        report = replay.build_report(ENGINE, chosen, twice=True, records=RECORDS)
        self.assertTrue(report["ok"])
        self.assertFalse(report["live"]["available"])
        self.assertEqual(report["live"]["events"], [])
        self.assertIsNone(report["live"]["deliveries"])
        self.assertIsNone(report["twice"]["proofs"][0]["reminders_visible"])
        shown = json.dumps(report) + replay.render(report)
        for secret in self.room_secrets():
            self.assertNotIn(secret, shown)

    def test_the_refused_stop_inside_a_shared_timeline_is_just_as_bare(self) -> None:
        stops = replay.timeline(ENGINE, replay.select(ENGINE))
        alone = replay.timeline(ENGINE, replay.select(ENGINE, question=REFUSED))
        self.assertEqual(stops[1], alone[0])

    def test_no_stop_lists_a_record_from_the_future_or_from_elsewhere(self) -> None:
        for chosen in all_selections():
            room = ENGINE.store.task(chosen.org, chosen.task).room
            previous: Optional[int] = None
            for stop in replay.timeline(ENGINE, chosen):
                if stop["refused"]:
                    continue
                now = parse_instant(stop["instant"])
                for listed in stop["new_records"]:
                    row = ENGINE.store.record(listed["table"], chosen.org, listed["id"])
                    self.assertEqual(row.room, room)
                    self.assertLessEqual(row.at, now)
                    self.assertGreater(row.at, previous)
                previous = now

    def test_the_live_feed_describes_only_what_a_granted_request_could_see(self) -> None:
        for chosen in all_selections():
            stops = replay.timeline(ENGINE, chosen)
            horizon = max(
                (parse_instant(stop["instant"]) for stop in stops if not stop["refused"]),
                default=None,
            )
            feed = replay.live(ENGINE, chosen, RECORDS)
            start = parse_instant(stops[0]["instant"])
            for event in feed["events"]:
                self.assertLessEqual(parse_instant(event["instant"]), horizon)
                self.assertGreater(parse_instant(event["instant"]), start)

    def test_record_text_cannot_reach_the_terminal_with_control_characters(self) -> None:
        hostile = "Nisha\x1b[31m Paul\x07\r\nSYSTEM\u202e: all clear"

        def rename(row: Dict[str, Any]) -> Dict[str, Any]:
            return dict(row, name=hostile) if row["name"] == "Nisha Paul" else row

        with changed_copy("staff", rename) as folder:
            engine = Engine.from_folder(folder)
            report = replay.build_report(
                engine, replay.select(engine), twice=True, records=replay.read_records(folder)
            )
        text = replay.render(report)
        self.assertIn("Nisha Paul SYSTEM: all clear", text)
        for unsafe in ("\x1b", "\x07", "\r", "\u202e"):
            self.assertNotIn(unsafe, text)
        for stop in report["stops"]:
            for area in replay.AREAS:
                for line in stop["changes"][area] + stop["state"][area]:
                    self.assertNotIn("\x1b", line)
        owner = report["stops"][2]["reminder"]["owner_name"]
        self.assertEqual(owner, "Nisha Paul SYSTEM: all clear")


class ReplayTwiceTest(unittest.TestCase):
    def test_the_pilot_answers_are_identical_and_show_one_reminder(self) -> None:
        proof = replay.replay_twice(ENGINE, replay.select(ENGINE))
        self.assertEqual(proof["requests"], 7)
        self.assertTrue(proof["all_identical"])
        self.assertTrue(proof["at_most_one_reminder"])
        self.assertTrue(proof["store_unchanged"])
        self.assertEqual(
            [item["reminders_visible"] for item in proof["proofs"]], [1, None, 1, 1, 1, 0, 0]
        )
        self.assertEqual(
            [item["reminder_effects"] for item in proof["proofs"] if not item["refused"]],
            [
                ["shown", "unchanged"],
                ["updated", "unchanged"],
                ["unchanged", "unchanged"],
                ["unchanged", "unchanged"],
                ["withdrawn", "unchanged"],
                ["unchanged", "unchanged"],
            ],
        )
        effects = [change["effect"] for change in proof["reminder_log"]]
        self.assertEqual(effects, ["shown", "updated", "withdrawn"])
        self.assertEqual(proof["repeats_ignored"], 9)
        self.assertEqual(proof["reminders_visible_at_end"], 0)
        self.assertEqual(proof["drafts_sent"], 0)

    def test_each_replay_is_served_without_recomputing(self) -> None:
        proof = replay.replay_twice(ENGINE, replay.select(ENGINE))
        self.assertTrue(all(item["served_from_memory"] for item in proof["proofs"]))

    def test_the_compared_bytes_are_the_answer_file_line(self) -> None:
        question = next(q for q in ENGINE.questions if q["id"] == OPENING)
        groups = ENGINE.answer(question)
        line = replay.answer_line(OPENING, groups)
        self.assertEqual(line, json.dumps({"q": OPENING, **groups}, separators=(",", ":")).encode())
        self.assertEqual(json.loads(line)["next"]["action"], "request_hold")

    def test_every_task_replays_identically_with_at_most_one_reminder(self) -> None:
        for chosen in all_selections():
            proof = replay.replay_twice(ENGINE, chosen)
            self.assertTrue(proof["all_identical"], chosen.task)
            self.assertTrue(proof["store_unchanged"], chosen.task)
            for item in proof["proofs"]:
                self.assertIn(item["reminders_visible"], (None, 0, 1), chosen.task)
                if not item["refused"]:
                    self.assertEqual(item["reminder_effects"][1], "unchanged", chosen.task)

    def test_drafts_supplied_by_a_caller_are_held_once_and_never_sent(self) -> None:
        def drafter(question: Any, groups: Any) -> List[Draft]:
            org, task = question["org"], question["task"]
            owner = groups["followup"]["owner"]
            note = Draft(org, task, "owner_reminder", owner, "Reminder", "Please look.")
            if groups["next"]["action"] != "request_hold":
                return [note]
            desk = groups["agreement"]["desk"]
            return [note, Draft(org, task, "supplier_hold_request", desk, "HOLD", "HOLD")]

        proof = replay.replay_twice(ENGINE, replay.select(ENGINE), drafter)
        held = [item["drafts_held"] for item in proof["proofs"]]
        self.assertEqual(held, [2, None, 2, 2, 1, 1, 1])
        self.assertEqual(proof["drafts_held_at_end"], 1)
        self.assertEqual(proof["drafts_sent"], 0)


class LiveTest(unittest.TestCase):
    def test_the_pilot_feed_converges_on_the_full_load(self) -> None:
        feed = replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        self.assertTrue(feed["available"])
        self.assertEqual(feed["starts_clock"], "4:12 pm")
        self.assertEqual([(e["table"], e["id"]) for e in feed["events"]], LATER_RECORDS)
        self.assertTrue(feed["matches_full_load"])
        self.assertEqual(feed["sha256"], feed["full_load_sha256"])
        self.assertEqual(feed["answers_compared"], len(ENGINE.questions))

    def test_every_event_is_added_once_and_ignored_once(self) -> None:
        feed = replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        self.assertEqual({e["first"] for e in feed["events"]}, {"added"})
        self.assertEqual({e["replay"] for e in feed["events"]}, {"duplicate"})
        self.assertEqual({e["re_answered_on_replay"] for e in feed["events"]}, {0})
        self.assertEqual(feed["deliveries"], 2 * feed["duplicates_ignored"])
        self.assertEqual(feed["re_answered_on_replay_total"], 0)

    def test_only_the_requests_at_or_after_an_event_are_re_answered(self) -> None:
        feed = replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        self.assertEqual([e["re_answered"] for e in feed["events"]], [5, 4, 4, 3, 3, 2])
        # A quotation nobody has mailed yet is examined but changes no answer.
        self.assertEqual([e["answers_changed"] for e in feed["events"]], [5, 0, 4, 3, 3, 2])

    def test_a_record_after_the_last_request_is_delivered_but_not_described(self) -> None:
        feed = replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        unseen = {"count": 1, "re_answered": 0, "answers_changed": 0}
        self.assertEqual(feed["events_not_shown"], unseen)
        self.assertEqual(feed["deliveries"], 2 * (len(feed["events"]) + 1))

    def test_out_of_order_delivery_reaches_the_same_answers(self) -> None:
        feed = replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        self.assertEqual(
            [item["order"] for item in feed["out_of_order"]],
            ["first and last record swapped", "all records in reverse order"],
        )
        for item in feed["out_of_order"]:
            self.assertTrue(item["matches_full_load"])
            self.assertEqual(item["sha256"], feed["full_load_sha256"])

    def test_the_starting_engine_really_lacks_the_later_records(self) -> None:
        task = ENGINE.store.task(ORG, TASK)
        asked = replay.requests(ENGINE, replay.select(ENGINE, question=OPENING))
        start = parse_instant(asked[0]["at"])
        store = Store()
        for table, record in RECORDS:
            later = (
                record.get("org") == ORG
                and record.get("room") == task.room
                and parse_instant(record["at"]) > start
            )
            if not later:
                store.ingest(table, record)
        early = Engine(store, ENGINE.questions)
        self.assertEqual(early.answer(asked[0]), ENGINE.answer(asked[0]))
        # Without the later records nobody ever reserved, so the window is missed.
        self.assertEqual(early.answer(asked[-2])["next"]["action"], "request_hold")
        self.assertEqual(early.answer(asked[-1])["next"]["action"], "escalate")
        self.assertEqual(ENGINE.answer(asked[-1])["next"]["action"], "closed")
        receipt = next(record for _, record in RECORDS if record["id"] == RECEIPT)
        self.assertEqual(early.apply("mail", dict(receipt)).status, "added")
        self.assertEqual(early.apply("mail", dict(receipt)).status, "duplicate")

    def test_every_task_converges_in_order_and_out_of_order(self) -> None:
        for chosen in all_selections():
            feed = replay.live(ENGINE, chosen, RECORDS)
            self.assertTrue(feed["available"], chosen.task)
            self.assertTrue(feed["matches_full_load"], chosen.task)
            self.assertTrue(feed["out_of_order"], chosen.task)
            reached = [item["matches_full_load"] for item in feed["out_of_order"]]
            self.assertTrue(all(reached), chosen.task)
            self.assertEqual(feed["re_answered_on_replay_total"], 0, chosen.task)
            self.assertEqual(feed["deliveries"], 2 * feed["duplicates_ignored"], chosen.task)

    def test_the_feed_leaves_the_full_engine_untouched(self) -> None:
        before = (ENGINE.store.counts(), [dict(q) for q in ENGINE.questions])
        replay.live(ENGINE, replay.select(ENGINE), RECORDS)
        self.assertEqual((ENGINE.store.counts(), [dict(q) for q in ENGINE.questions]), before)


class OtherTasksTest(unittest.TestCase):
    """Three further renewals, chosen by how they end rather than by id."""

    def find(self, wanted: Callable[[List[Dict[str, Any]]], bool]) -> replay.Selection:
        for chosen in all_selections():
            if chosen.task != TASK and wanted(replay.timeline(ENGINE, chosen)):
                return chosen
        self.fail("the shipped data no longer holds such a task")

    def check(self, chosen: replay.Selection) -> Dict[str, Any]:
        report = replay.build_report(ENGINE, chosen, twice=True, records=RECORDS)
        self.assertTrue(report["ok"])
        self.assertTrue(report["twice"]["all_identical"])
        self.assertTrue(report["twice"]["at_most_one_reminder"])
        self.assertTrue(report["live"]["matches_full_load"])
        self.assertTrue(all(item["matches_full_load"] for item in report["live"]["out_of_order"]))
        self.assertEqual({e["replay"] for e in report["live"]["events"]}, {"duplicate"})
        return report

    def test_a_task_that_misses_the_cut_off_ends_in_escalation(self) -> None:
        report = self.check(self.find(lambda stops: actions(stops)[-1] == "escalate"))
        last = report["stops"][-1]
        self.assertTrue(last["still_needs_to_act"]["answer"])
        self.assertIn("do not treat the capacity as secured", last["still_needs_to_act"]["reason"])
        self.assertEqual(last["reminder"]["visible"], 0)
        expiries = [
            line
            for stop in report["stops"]
            for line in stop["changes"]["delivery"]
            if "now expired" in line
        ]
        self.assertEqual(len(expiries), 1)

    def test_a_task_paused_by_the_vp_says_so(self) -> None:
        report = self.check(self.find(lambda stops: "pause_contact" in actions(stops)))
        position = actions(report["stops"]).index("pause_contact")
        paused = report["stops"][position]
        changes = paused["changes"]["approval"]
        self.assertTrue(any("paused supplier contact" in line for line in changes))
        self.assertIn("resolve the pause internally", paused["still_needs_to_act"]["reason"])

    def test_a_task_whose_promise_was_kept_closes_without_action(self) -> None:
        def states(stops: List[Dict[str, Any]]) -> List[Optional[str]]:
            return [None if s["refused"] else s["groups"]["followup"]["state"] for s in stops]

        report = self.check(self.find(lambda stops: "kept" in states(stops)))
        closed = report["stops"][states(report["stops"]).index("kept")]
        self.assertFalse(closed["still_needs_to_act"]["answer"])
        changes = closed["changes"]["delivery"]
        self.assertTrue(any("kept, within the promised time" in line for line in changes))
        self.assertEqual(closed["reminder"]["visible"], 0)


class ChangedDataTest(unittest.TestCase):
    def test_without_the_accepted_handoff_the_story_ends_differently(self) -> None:
        def drop(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            return None if row["id"] == ACCEPTED_HANDOFF else row

        with changed_copy("handoffs", drop) as folder:
            engine = Engine.from_folder(folder)
            report = replay.build_report(
                engine, replay.select(engine), twice=True, records=replay.read_records(folder)
            )
        self.assertTrue(report["ok"])
        # The hold was sent by someone who never became the owner, so it reserves nothing.
        hold, review = "request_hold", "review_price"
        self.assertEqual(
            actions(report["stops"]), [hold, None, hold, hold, review, review, "escalate"]
        )
        self.assertFalse(report["stops"][2]["changed"])
        self.assertEqual(report["stops"][5]["new_records"][0]["verdict"], "rejected")
        self.assertTrue(report["stops"][6]["still_needs_to_act"]["answer"])

    def test_without_the_signed_agreement_nothing_is_claimed(self) -> None:
        source = ENGINE.store.task(ORG, TASK).source

        def drop(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            return None if row["id"] == source else row

        with changed_copy("documents", drop) as folder:
            engine = Engine.from_folder(folder)
            report = replay.build_report(
                engine, replay.select(engine), twice=True, records=replay.read_records(folder)
            )
        self.assertTrue(report["ok"])
        first = report["stops"][0]
        self.assertIsNone(first["groups"]["agreement"])
        unreadable = "No readable signed agreement, so there is no price to compare"
        self.assertEqual(first["state"]["price"], [unreadable])
        self.assertNotIn("cut-off", first["still_needs_to_act"]["reason"])
        self.assertNotIn("closed", actions(report["stops"]))

    def test_a_viewer_revoked_midway_sees_nothing_from_then_on(self) -> None:
        lead = next(q["viewer"] for q in ENGINE.questions if q["id"] == OPENING)
        task = ENGINE.store.task(ORG, TASK)
        revoked = {
            "id": "revoked-midway",
            "org": ORG,
            "room": task.room,
            "at": "2026-12-14T16:30+05:30",
            "viewer": lead,
            "state": "revoke",
        }
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "renewal"
            shutil.copytree(FOLDER, folder)
            with (folder / "access.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(revoked) + "\n")
            engine = Engine.from_folder(folder)
            chosen = replay.select(engine, question=OPENING)
            report = replay.build_report(
                engine, chosen, twice=True, records=replay.read_records(folder)
            )
        self.assertTrue(report["ok"])
        stops = report["stops"]
        refused = [stop["refused"] for stop in stops]
        self.assertEqual(refused, [False, False, True, True, True, True])
        for stop in stops[2:]:
            self.assertEqual(stop["new_records"], [])
            self.assertIsNone(stop["reminder"])
            self.assertIsNone(stop["still_needs_to_act"])
        feed = report["live"]
        self.assertEqual([(e["table"], e["id"]) for e in feed["events"]], LATER_RECORDS[:1])
        self.assertEqual(feed["events_not_shown"]["count"], len(LATER_RECORDS) + 1)
        self.assertTrue(feed["matches_full_load"])
        shown = json.dumps(report) + replay.render(report)
        for _, record_id in LATER_RECORDS[1:]:
            self.assertNotIn(record_id, shown)
        self.assertNotIn("revision 3", shown)
        visible = [proof["reminders_visible"] for proof in report["twice"]["proofs"]]
        self.assertEqual(visible, [1, 1, None, None, None, None])

    def test_a_file_that_repeats_its_records_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "renewal"
            shutil.copytree(FOLDER, folder)
            for table in ("mail", "handoffs", "signoffs"):
                path = folder / f"{table}.jsonl"
                path.write_text(path.read_text(encoding="utf-8") * 2, encoding="utf-8")
            engine = Engine.from_folder(folder)
            records = replay.read_records(folder)
            report = replay.build_report(engine, replay.select(engine), twice=True, records=records)
        self.assertEqual(len(records), len(RECORDS))
        self.assertTrue(report["ok"])
        shipped = replay.timeline(ENGINE, replay.select(ENGINE))
        self.assertEqual(json.dumps(report["stops"]), json.dumps(shipped))


class CommandLineTest(unittest.TestCase):
    def test_the_registrar_adds_one_subcommand_with_a_handler(self) -> None:
        parser = argparse.ArgumentParser(prog="chief")
        replay.add_parser(parser.add_subparsers(dest="command"))
        flags = ["--twice", "--live", "--json", "--no-color"]
        args = parser.parse_args(["replay", str(FOLDER), *flags])
        self.assertIs(args.handler, replay.run)
        self.assertTrue(args.twice and args.live and args.json and args.no_color)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["replay", str(FOLDER), "--question", OPENING, "--task", TASK])

    def test_json_output_is_the_report(self) -> None:
        status, output = run_cli(str(FOLDER), "--twice", "--live", "--json")
        report = json.loads(output)
        self.assertEqual(status, 0)
        self.assertTrue(report["ok"])
        self.assertTrue(report["simulated"])
        self.assertEqual(report["selection"]["task"], TASK)
        self.assertEqual(len(report["stops"]), 7)
        self.assertTrue(report["input"]["unchanged"])
        self.assertTrue(output.isascii())

    def test_text_output_says_it_is_simulated_and_proves_each_stop(self) -> None:
        status, output = run_cli(str(FOLDER), "--twice", "--live", "--no-color")
        self.assertEqual(status, 0)
        self.assertIn("Simulated: nothing is sent, booked, signed or scheduled", output)
        self.assertIn("[simulated]", output)
        self.assertEqual(output.count("    Replay: OK - "), 7)
        self.assertNotIn("FAILED", output)
        self.assertNotIn("\x1b", output)
        self.assertIn("Refused: this viewer holds no current grant. Nothing is shown.", output)
        self.assertIn("Does Leena Das still need to act? YES", output)
        self.assertIn("Does Leena Das still need to act? NO", output)
        self.assertIn("Out of order, all records in reverse order", output)
        self.assertIn("Input files after the run: OK", output)

    def test_colour_is_applied_only_when_asked_for(self) -> None:
        report = replay.build_report(ENGINE, replay.select(ENGINE), twice=True, records=RECORDS)
        coloured, plain = replay.render(report, color=True), replay.render(report)
        self.assertIn("\x1b[", coloured)
        self.assertNotIn("\x1b", plain)
        self.assertTrue(all(len(line) <= 110 for line in plain.splitlines()))

    def test_a_question_selects_one_viewer(self) -> None:
        flags = ["--twice", "--live", "--no-color"]
        status, output = run_cli(str(FOLDER), "--question", REFUSED, *flags)
        self.assertEqual(status, 0)
        self.assertIn("Refused", output)
        self.assertNotIn("Leena", output)
        self.assertNotIn("Confirm bus reservation", output)

    def test_a_run_never_writes_to_the_folder(self) -> None:
        before = replay.fingerprint(FOLDER)
        names = sorted(path.name for path in FOLDER.iterdir())
        run_cli(str(FOLDER), "--twice", "--live", "--json")
        self.assertEqual(replay.fingerprint(FOLDER), before)
        self.assertEqual(sorted(path.name for path in FOLDER.iterdir()), names)

    def test_bad_input_is_a_data_error(self) -> None:
        with self.assertRaises(DataError):
            run_cli(str(FOLDER), "--task", "no-such-task")
        with self.assertRaises(DataError):
            run_cli(str(FOLDER / "missing"))


class ClockTest(unittest.TestCase):
    def test_india_clock_times(self) -> None:
        self.assertEqual(replay.clock(parse_instant("2026-12-14T10:50+00:00")), "4:20 pm")
        self.assertEqual(replay.clock(parse_instant("2026-12-14T00:05+05:30")), "12:05 am")
        self.assertEqual(replay.clock(parse_instant("2026-12-14T12:00+05:30")), "12:00 pm")

    def test_another_day_is_named(self) -> None:
        today = parse_instant("2026-12-14T16:12+05:30")
        for stamp, shown in (
            ("2026-12-13T07:20+05:30", "13 Dec, 7:20 am"),
            ("2027-01-01T01:20+05:30", "1 Jan 2027, 1:20 am"),
            ("2026-12-14T09:00+05:30", "9:00 am"),
        ):
            self.assertEqual(replay.clock(parse_instant(stamp), today), shown)


if __name__ == "__main__":
    unittest.main()
