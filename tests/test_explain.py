"""Explanations: what the person asking reads, and what they must never see."""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import re
import shutil
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Set, Tuple

from chief import explain, rules, textsafe, wording
from chief.explaining import model, render
from chief.engine import Engine
from chief.timeutil import parse_instant

DATA = Path(__file__).resolve().parents[1] / "data" / "1000" / "renewal"
ROOM_TABLES = (
    "access",
    "chat",
    "documents",
    "handoffs",
    "mail",
    "policy",
    "reminders",
    "signoffs",
    "tasks",
)
SECTIONS = (
    "QUESTION ",
    "VERDICT ON THE BUSES",
    "BUSES - ",
    "PRICE - ",
    "WHO NEEDS TO DO WHAT NOW",
    "EVIDENCE - ",
    "EVIDENCE SET ASIDE",
    "PREPARED FOR REVIEW",
)
ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Past this a function is doing more than one thing.
MAX_FUNCTION_LINES = 40


@lru_cache(maxsize=None)
def shared_engine() -> Engine:
    """One engine for the tests that only read; never apply a record to it."""
    return Engine.from_folder(DATA)


class EditableData:
    """A private copy of the pilot data whose rows a test may rewrite.

    Each rewrite lands in the files and the engine is loaded afresh, so a
    test states the records it wants without relying on how the store ranks
    two versions of one record.
    """

    def __init__(self) -> None:
        self._scratch = tempfile.TemporaryDirectory()
        self.folder = Path(self._scratch.name) / "renewal"
        shutil.copytree(DATA, self.folder)
        self._engine: Optional[Engine] = None

    def close(self) -> None:
        self._scratch.cleanup()

    def apply(self, table: str, record: Mapping[str, Any]) -> None:
        """Replace the row with the record's organisation and id, or add it."""
        path = self.folder / f"{table}.jsonl"
        lines, replaced = [], False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not replaced:
                held = json.loads(line)
                if (held["org"], held["id"]) == (record["org"], record["id"]):
                    line, replaced = json.dumps(record), True
            lines.append(line)
        if not replaced:
            lines.append(json.dumps(record))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._engine = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = Engine.from_folder(self.folder)
        return self._engine


class EditingTestCase(unittest.TestCase):
    """A test that rewrites records of its own copy of the pilot data."""

    def setUp(self) -> None:
        self.copy = EditableData()
        self.addCleanup(self.copy.close)

    @property
    def engine(self) -> Engine:
        return self.copy.engine


def rows(table: str) -> Iterator[Dict[str, Any]]:
    with (DATA / f"{table}.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def row(table: str, org: str, record_id: str) -> Dict[str, Any]:
    return next(r for r in rows(table) if r["id"] == record_id and r["org"] == org)


def pilot_questions(engine: Engine) -> List[Mapping[str, str]]:
    """The questions of the task asked about most often, earliest first."""
    by_task: Dict[Tuple[str, str], List[Mapping[str, str]]] = {}
    for question in engine.questions:
        by_task.setdefault((question["org"], question["task"]), []).append(question)
    busiest = max(by_task.values(), key=len)
    return sorted(busiest, key=lambda question: parse_instant(question["at"]))


def opening(engine: Engine) -> Mapping[str, str]:
    return pilot_questions(engine)[0]


def refused(engine: Engine) -> Mapping[str, str]:
    """The first question of the pilot task whose viewer holds no grant."""
    return next(q for q in pilot_questions(engine) if engine.answer(q)["next"] is None)


def room_of(question: Mapping[str, str]) -> str:
    return row("tasks", question["org"], question["task"])["room"]


def strings(value: Any) -> Iterator[str]:
    """Every string anywhere inside a JSON-like value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def control_characters(text: str) -> List[str]:
    return [char for char in text if textsafe.has_control(char) and char != "\n"]


def run_cli(*argv: str) -> Tuple[int, str, str]:
    """Run the explain subcommand through its own registrar."""
    parser = argparse.ArgumentParser(prog="chief")
    commands = parser.add_subparsers(dest="command")
    explain.add_parser(commands)
    args = parser.parse_args(["explain", *argv])
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = args.handler(args)
    return status, out.getvalue(), err.getvalue()


class OpeningQuestionTests(unittest.TestCase):
    """The first question of the pilot task, end to end."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question = opening(cls.engine)
        cls.data = explain.explain(cls.engine, cls.question)
        cls.text = explain.render(cls.data)

    def test_it_is_the_question_the_guide_starts_from(self) -> None:
        self.assertEqual(self.question["id"], "x29e267e6f08b")

    def test_question_header(self) -> None:
        question = self.data["question"]
        self.assertEqual(question["text"], self.question["text"])
        self.assertEqual(question["asked_by"]["name"], "Leena Das")
        self.assertEqual(question["asked"]["text"], "4:12 pm")
        self.assertEqual(question["asked"]["day"], "Mon 14 Dec 2026")
        self.assertEqual(question["cutoff"]["text"], "5:00 pm")
        self.assertEqual(question["minutes_to_cutoff"], 48)
        flat = " ".join(self.text.split())
        self.assertIn("at 4:12 pm on Mon 14 Dec 2026. All times are India time.", flat)
        self.assertIn("48 minutes left", self.text)

    def test_verdict_says_not_reserved_and_what_is_missing(self) -> None:
        verdict = self.data["verdict"]
        self.assertEqual(verdict["status"], "not_reserved")
        self.assertIn("NOT RESERVED", self.text)
        self.assertIn("42 minutes overdue", verdict["summary"])
        missing = " ".join(verdict["missing"])
        self.assertIn("pune.nights@copperleaf.example", missing)
        self.assertIn('"HOLD PN-N12 / "', missing)
        self.assertIn("owner at that moment or by the procurement lead", missing)

    def test_exact_hold_words_survive_line_wrapping(self) -> None:
        for line in self.text.splitlines():
            if "HOLD PN-N12 /" in line and "starts with exactly" in line:
                self.assertIn('"HOLD PN-N12 / "', line)

    def test_buses_section(self) -> None:
        buses = self.data["buses"]
        self.assertEqual(buses["owner"], {"id": "x3a55a8c76652", "name": "Arjun Mehta"})
        self.assertIsNone(buses["handoff"])
        self.assertEqual(buses["promise"]["state"], "overdue")
        self.assertEqual(buses["promise"]["due"]["text"], "3:30 pm")
        self.assertEqual(buses["desk"], "pune.nights@copperleaf.example")
        self.assertEqual(buses["hold_prefix"], "HOLD PN-N12 / ")
        self.assertIsNone(buses["receipt"])
        self.assertEqual(buses["attempts_set_aside"], 6)

    def test_price_section_shows_the_real_increase(self) -> None:
        price = self.data["price"]
        self.assertEqual(price["charges"]["original_annual"], 4_800_000)
        self.assertEqual(price["charges"]["current_annual"], 5_280_000)
        self.assertEqual([r["id"] for r in price["charges"]["riders"]], ["xf193cf1f065f"])
        offer = price["offer"]
        self.assertEqual(offer["annual"], 5_808_000)
        self.assertEqual(offer["increase"], {"amount": 528_000, "bps": 1000, "percent": "10%"})
        self.assertEqual(offer["increase_over_original"]["percent"], "21%")
        self.assertEqual(offer["mobilisation_once"], 120_000)
        self.assertEqual(offer["year_one_total"], 5_928_000)
        for shown in ("INR 48,00,000", "INR 52,80,000", "INR 58,08,000", "INR 59,28,000"):
            self.assertIn(shown, self.text)

    def test_supplier_headline_is_called_out(self) -> None:
        headline = self.data["price"]["offer"]["headline"]
        self.assertEqual(headline["fleet_only"]["percent"], "8%")
        self.assertEqual(headline["real"]["percent"], "10%")
        self.assertEqual(headline["left_out_annual"], 105_600)
        self.assertTrue(headline["stated_in_letter"])
        flat = " ".join(self.text.split())
        self.assertIn("The supplier's letter says 8%.", flat)
        self.assertIn("leaves out the mandatory dispatch charge", flat)

    def test_policy_and_sign_offs_for_this_exact_quote(self) -> None:
        price = self.data["price"]
        self.assertTrue(price["policy"]["over_limit"])
        self.assertEqual(price["policy"]["max_percent"], "6%")
        self.assertEqual(price["policy"]["year_one_excess"], 128_000)
        votes = price["sign_offs"]
        self.assertEqual(votes["quote"], self.data["answer"]["price"]["quote"])
        self.assertEqual(votes["vp"]["decision"], "hold")
        self.assertFalse(votes["vp"]["counts"])
        self.assertEqual(votes["vp"]["must_say"], ["exception"])
        self.assertTrue(votes["finance"]["counts"])
        self.assertFalse(price["cleared"])
        self.assertFalse(price["contact"]["paused"])
        self.assertFalse(price["authorises_agreement"])
        self.assertIn("Nothing here authorises agreeing a price.", self.text)

    def test_next_step_names_the_person_and_the_reminder(self) -> None:
        step = self.data["next"]
        self.assertEqual(step["action"], "request_hold")
        self.assertEqual(step["responsible"]["id"], "x3a55a8c76652")
        self.assertEqual(step["responsible"]["role"], "owner")
        reminder = step["reminder"]
        self.assertEqual(reminder["decision"], "keep")
        self.assertEqual(reminder["ring"]["at"], "2026-12-14T15:15+05:30")
        self.assertTrue(reminder["surface_now"])
        self.assertIn("keeps its original time", reminder["text"])

    def test_every_cited_record_of_the_answer_is_in_the_evidence(self) -> None:
        cited = {claim["record_id"] for claim in self.data["evidence"]}
        answer = self.data["answer"]
        expected: Set[Optional[str]] = {
            answer["agreement"]["source"],
            *answer["agreement"]["riders"],
            answer["price"]["quote"],
            answer["price"]["letter"],
            answer["approval"]["policy"],
            answer["approval"]["vp"],
            answer["approval"]["finance"],
            answer["approval"]["instruction"],
            answer["next"]["ledger"],
            self.question["task"],
        }
        self.assertLessEqual(expected - {None}, cited)
        for claim in self.data["evidence"]:
            self.assertTrue(claim["table"] and claim["record_id"] and claim["claim"])

    def test_tempting_mistake_is_the_hold_that_came_closest(self) -> None:
        mistake = self.data["set_aside"]["tempting_mistake"]
        self.assertEqual(mistake["kind"], "hold_like_message")
        self.assertEqual(mistake["record_id"], "x4c1a9cfbfebc")
        self.assertIn("neither owner at that time nor lead", mistake["why_set_aside"])
        self.assertIn("TEMPTING MISTAKE", self.text)

    def test_set_aside_is_grouped_and_capped(self) -> None:
        aside = self.data["set_aside"]
        keys = [group["key"] for group in aside["groups"]]
        self.assertEqual(keys[0], "reservation_attempts")
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(aside["total"], sum(group["total"] for group in aside["groups"]))
        for group in aside["groups"]:
            self.assertEqual(group["total"], sum(r["count"] for r in group["reasons"]))
            for reason in group["reasons"]:
                self.assertLessEqual(len(reason["records"]), 5)

    def test_prepared_wording_is_marked_as_unsent(self) -> None:
        prepared = self.data["prepared"]
        self.assertTrue(prepared["simulated"])
        self.assertEqual(prepared["reminder"]["status"], "DRAFT - not sent")
        self.assertEqual(prepared["supplier_draft"]["status"], "DRAFT - not sent")
        self.assertEqual(prepared["supplier_draft"]["to"], "pune.nights@copperleaf.example")
        self.assertIn("simulated, nothing has been sent", self.text)

    def test_sections_come_in_the_required_order(self) -> None:
        headings = [line for line in self.text.splitlines() if line and line[0] != " "]
        self.assertEqual(len(headings), len(SECTIONS))
        for heading, expected in zip(headings, SECTIONS):
            self.assertTrue(heading.startswith(expected), heading)

    def test_answer_is_the_engine_answer(self) -> None:
        self.assertEqual(self.data["answer"], self.engine.answer(self.question))


class EveryActionTests(unittest.TestCase):
    """Each action the pilot data produces reads correctly."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.by_action: Dict[str, List[Dict[str, Any]]] = {}
        for question in cls.engine.questions:
            data = explain.explain(cls.engine, question)
            if data["access"]["granted"]:
                cls.by_action.setdefault(data["next"]["action"], []).append(data)

    def test_the_pilot_data_has_every_action(self) -> None:
        self.assertEqual(
            set(self.by_action),
            {"closed", "escalate", "pause_contact", "review_price", "request_hold"},
        )

    def test_explanation_agrees_with_the_answer(self) -> None:
        for cases in self.by_action.values():
            for data in cases:
                answer = data["answer"]
                self.assertEqual(data["next"]["action"], answer["next"]["action"])
                self.assertEqual(data["next"]["reminder"]["decision"], answer["next"]["reminder"])
                self.assertEqual(data["next"]["reminder"]["ledger"], answer["next"]["ledger"])
                self.assertEqual(data["buses"]["owner"]["id"], answer["followup"]["owner"])
                self.assertEqual(data["price"]["cleared"], answer["approval"]["cleared"])
                self.assertEqual(data["price"]["contact"]["paused"], answer["approval"]["paused"])
                reminder = data["prepared"]["reminder"]
                self.assertEqual(reminder["ring"], answer["next"]["ring"])
                self.assertEqual(reminder["action"], answer["next"]["reminder"])

    def test_closed_shows_the_receipt_and_stops_the_reminder(self) -> None:
        for data in self.by_action["closed"]:
            receipt = data["answer"]["followup"]["receipt"]
            self.assertEqual(data["verdict"]["status"], "reserved")
            self.assertIn(receipt, data["verdict"]["summary"])
            self.assertEqual(data["buses"]["receipt"]["id"], receipt)
            self.assertIn(data["next"]["reminder"]["decision"], ("cancel", "none"))
            self.assertIsNone(data["next"]["reminder"]["ring"])
            self.assertIn("separate decision", data["next"]["meaning"])

    def test_escalate_never_claims_the_buses_are_secured(self) -> None:
        for data in self.by_action["escalate"]:
            self.assertEqual(data["verdict"]["status"], "window_missed")
            self.assertIn("The buses are not secured.", data["verdict"]["summary"])
            self.assertLess(data["question"]["minutes_to_cutoff"], 1)
            self.assertIsNone(data["buses"]["receipt"])
            self.assertEqual(data["next"]["responsible"]["role"], "procurement lead")

    def test_pause_contact_asks_the_owner_to_resolve_it(self) -> None:
        for data in self.by_action["pause_contact"]:
            self.assertTrue(data["price"]["contact"]["paused"])
            self.assertEqual(data["next"]["responsible"]["id"], data["buses"]["owner"]["id"])
            self.assertIn("PAUSED by the VP", explain.render(data))

    def test_review_price_shows_cleared_figures_and_an_open_reservation(self) -> None:
        for data in self.by_action["review_price"]:
            self.assertTrue(data["price"]["cleared"])
            self.assertTrue(data["price"]["sign_offs"]["vp"]["counts"])
            self.assertTrue(data["price"]["sign_offs"]["finance"]["counts"])
            self.assertEqual(data["verdict"]["status"], "not_reserved")
            self.assertTrue(data["next"]["reservation_open"])
            self.assertIn("reservation is still open", data["next"]["meaning"])
            self.assertFalse(data["price"]["authorises_agreement"])

    def test_supplier_draft_only_for_a_hold_request(self) -> None:
        for action, cases in self.by_action.items():
            for data in cases:
                draft = data["prepared"]["supplier_draft"]
                self.assertEqual(draft is not None, action == "request_hold")
                self.assertIsNone(data["prepared"]["supplier_draft_withheld"])

    def test_every_explanation_renders_with_all_sections(self) -> None:
        for cases in self.by_action.values():
            for data in cases:
                text = explain.render(data)
                headings = [line for line in text.splitlines() if line and line[0] != " "]
                self.assertEqual(len(headings), len(SECTIONS))
                self.assertEqual(control_characters(text), [])
                self.assertIn("Nothing here authorises agreeing a price.", text)

    def test_later_stops_of_the_pilot_task(self) -> None:
        stops = [
            explain.explain(self.engine, question)
            for question in pilot_questions(self.engine)
            if self.engine.answer(question)["next"] is not None
        ]
        actions = [stop["next"]["action"] for stop in stops]
        self.assertEqual(
            actions,
            ["request_hold", "request_hold", "request_hold", "review_price", "closed", "closed"],
        )
        self.assertEqual(stops[1]["buses"]["handoff"]["accepted"]["text"], "4:20 pm")
        self.assertEqual(stops[1]["next"]["reminder"]["decision"], "replace")
        self.assertEqual(stops[2]["price"]["offer"]["increase"]["percent"], "4.09%")
        self.assertFalse(stops[2]["price"]["offer"]["headline"]["stated_in_letter"])
        self.assertEqual(stops[4]["buses"]["receipt"]["timing"], "late")
        self.assertEqual(stops[4]["buses"]["receipt"]["sender_role"], "owner at that moment")
        self.assertEqual(stops[5]["verdict"]["status"], "reserved")


class NoAccessTests(unittest.TestCase):
    """A viewer without a current grant learns nothing about the task."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question = refused(cls.engine)
        cls.data = explain.explain(cls.engine, cls.question)

    def room_identifiers(self) -> Set[str]:
        """Every id filed in the refused room, with the room and the task."""
        org, room = self.question["org"], room_of(self.question)
        found = {room, self.question["task"]}
        for table in ROOM_TABLES:
            for record in rows(table):
                if record["org"] == org and record["room"] == room:
                    found.add(record["id"])
                    found.update(
                        value
                        for key, value in record.items()
                        if key in ("source", "parent", "owner", "to", "by", "writer", "quote")
                        and isinstance(value, str)
                    )
        found.discard(self.question["viewer"])
        return found

    def test_text_is_one_sentence(self) -> None:
        self.assertEqual(explain.render(self.data), explain.NO_ACCESS + "\n")

    def test_json_form_carries_no_task_detail(self) -> None:
        self.assertEqual(set(self.data), {"access", "simulated", "question", "message"})
        self.assertEqual(self.data["access"], {"granted": False})
        self.assertEqual(set(self.data["question"]), {"id", "asked"})
        self.assertEqual(self.data["question"]["id"], self.question["id"])

    def test_no_identifier_of_the_room_appears(self) -> None:
        identifiers = self.room_identifiers()
        self.assertGreater(len(identifiers), 50)
        shown = json.dumps(self.data) + explain.render(self.data)
        for identifier in identifiers:
            self.assertNotIn(identifier, shown)

    def test_command_exits_zero_and_prints_only_the_refusal(self) -> None:
        status, out, err = run_cli(str(DATA), self.question["id"], "--no-color")
        self.assertEqual((status, out, err), (0, explain.NO_ACCESS + "\n", ""))

    def test_json_command_leaks_nothing_either(self) -> None:
        status, out, _ = run_cli(str(DATA), self.question["id"], "--json")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out), self.data)
        for identifier in self.room_identifiers():
            self.assertNotIn(identifier, out)

    def test_an_unknown_task_reads_exactly_like_a_refusal(self) -> None:
        unknown = dict(self.question, task="no-such-task")
        data = explain.explain(self.engine, unknown)
        self.assertEqual(data["message"], self.data["message"])
        self.assertEqual(set(data), set(self.data))

    def test_every_refused_question_gets_the_same_bare_answer(self) -> None:
        count = 0
        for question in self.engine.questions:
            data = explain.explain(self.engine, question)
            if not data["access"]["granted"]:
                count += 1
                self.assertEqual(explain.render(data), explain.NO_ACCESS + "\n")
                self.assertNotIn(question["task"], json.dumps(data))
        self.assertGreater(count, 0)


class PrivacyTests(unittest.TestCase):
    """Nothing later than the question, and nothing from elsewhere, is shown."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question = opening(cls.engine)
        cls.shown = json.dumps(explain.explain(cls.engine, cls.question))
        cls.room = room_of(cls.question)
        cls.now = parse_instant(cls.question["at"])

    def test_no_later_record_of_the_room_appears(self) -> None:
        later = [
            record["id"]
            for table in ROOM_TABLES
            for record in rows(table)
            if record["org"] == self.question["org"]
            and record["room"] == self.room
            and parse_instant(record["at"]) > self.now
        ]
        self.assertGreater(len(later), 5)
        for identifier in later:
            self.assertNotIn(identifier, self.shown)

    def test_no_record_of_another_organisation_or_room_appears(self) -> None:
        foreign = [
            record["id"]
            for table in ROOM_TABLES
            for record in rows(table)
            if record["org"] != self.question["org"] or record["room"] != self.room
        ]
        self.assertGreater(len(foreign), 100)
        for identifier in foreign:
            self.assertNotIn(identifier, self.shown)

    def test_a_same_room_record_of_another_organisation_exists_and_is_hidden(self) -> None:
        twins = [
            record["id"]
            for record in rows("mail")
            if record["room"] == self.room and record["org"] != self.question["org"]
        ]
        self.assertTrue(twins)
        for identifier in twins:
            self.assertNotIn(identifier, self.shown)


class SanitisingTests(EditingTestCase):
    """Record text cannot drive the terminal or outgrow its line."""

    def setUp(self) -> None:
        super().setUp()
        self.question = opening(self.engine)
        org = self.question["org"]
        answer = self.engine.answer(self.question)
        owner = row("staff", org, answer["followup"]["owner"])
        self.copy.apply("staff", dict(owner, name="Arjun\x1b[31m Me\x00hta\x07‮"))
        chat = row("chat", org, answer["approval"]["instruction"])
        hostile = "Keep\x1b[2J the\x9b1m buses \x1b]0;title\x07" + "A" * 5000
        self.copy.apply("chat", dict(chat, text=hostile))
        task = row("tasks", org, self.question["task"])
        self.copy.apply("tasks", dict(task, title="Confirm\x1b[1;31m bus\r\nreservation"))
        self.data = explain.explain(self.engine, self.question)

    def test_rendered_text_has_no_control_characters(self) -> None:
        text = explain.render(self.data)
        self.assertEqual(control_characters(text), [])
        self.assertNotIn("\x1b", text)

    def test_data_has_no_control_characters(self) -> None:
        for value in strings(self.data):
            self.assertEqual(control_characters(value), [], value)

    def test_names_and_titles_are_cleaned_not_dropped(self) -> None:
        self.assertEqual(self.data["buses"]["owner"]["name"], "Arjun Mehta")
        self.assertEqual(self.data["question"]["task"]["title"], "Confirm bus reservation")

    def test_long_record_text_is_capped(self) -> None:
        quoted = self.data["price"]["contact"]["text"]
        self.assertLessEqual(len(quoted), 200)
        self.assertTrue(quoted.startswith("Keep the buses"))
        self.assertTrue(quoted.endswith("..."))

    def test_unknown_question_id_is_echoed_safely(self) -> None:
        status, out, err = run_cli(str(DATA), "nope\x1b[31m\nsecond line")
        self.assertEqual(status, 2)
        self.assertEqual(out, "")
        self.assertEqual(err, "chief: error: unknown question id: nope second line\n")


class DeterminismTests(unittest.TestCase):
    """The same question gives the same bytes, however often it is asked."""

    def test_same_bytes_twice_and_from_a_fresh_engine(self) -> None:
        first, second = shared_engine(), Engine.from_folder(DATA)
        for question in pilot_questions(first):
            one = explain.explain(first, question)
            again = explain.explain(first, question)
            fresh = explain.explain(second, question)
            self.assertEqual(json.dumps(one).encode(), json.dumps(again).encode())
            self.assertEqual(json.dumps(one).encode(), json.dumps(fresh).encode())
            self.assertEqual(explain.render(one).encode(), explain.render(fresh).encode())

    def test_json_round_trip_for_every_question(self) -> None:
        engine = shared_engine()
        for question in engine.questions:
            data = explain.explain(engine, question)
            self.assertEqual(json.loads(json.dumps(data)), data)

    def test_explaining_does_not_change_the_answer(self) -> None:
        engine = Engine.from_folder(DATA)
        question = opening(engine)
        before = json.dumps(engine.answer(question))
        data = explain.explain(engine, question)
        data["answer"]["next"]["action"] = "tampered"
        self.assertEqual(json.dumps(engine.answer(question)), before)

    def test_colour_changes_no_wording(self) -> None:
        data = explain.explain(shared_engine(), opening(shared_engine()))
        plain, coloured = explain.render(data), explain.render(data, color=True)
        self.assertNotIn("\x1b", plain)
        self.assertIn("\x1b[", coloured)
        self.assertEqual(ANSI.sub("", coloured), plain)


class CommandTests(unittest.TestCase):
    """The ``explain`` subcommand."""

    def test_text_output_matches_the_renderer(self) -> None:
        engine = shared_engine()
        question = opening(engine)
        status, out, err = run_cli(str(DATA), question["id"], "--no-color")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(out, explain.render(explain.explain(engine, question)))

    def test_json_output_is_the_data(self) -> None:
        engine = shared_engine()
        question = opening(engine)
        status, out, _ = run_cli(str(DATA), question["id"], "--json")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out), explain.explain(engine, question))

    def test_unknown_question_is_one_line_and_exit_two(self) -> None:
        status, out, err = run_cli(str(DATA), "not-a-question")
        self.assertEqual(status, 2)
        self.assertEqual(out, "")
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("unknown question id", err)

    def test_registrar_sets_the_handler(self) -> None:
        parser = argparse.ArgumentParser()
        explain.add_parser(parser.add_subparsers())
        args = parser.parse_args(["explain", "folder", "question"])
        self.assertIs(args.handler, explain.run)
        self.assertFalse(args.as_json)
        self.assertFalse(args.no_color)


class TemptingMistakeTests(EditingTestCase):
    """The highlighted mistake follows one fixed order of preference."""

    def setUp(self) -> None:
        super().setUp()
        self.question = opening(self.engine)
        self.org = self.question["org"]

    def mistake(self) -> Optional[Dict[str, Any]]:
        return explain.explain(self.engine, self.question)["set_aside"]["tempting_mistake"]

    def set_aside(self, key: str) -> List[str]:
        groups = explain.explain(self.engine, self.question)["set_aside"]["groups"]
        return [
            record["record_id"]
            for group in groups
            if group["key"] == key
            for reason in group["reasons"]
            for record in reason["records"]
        ]

    def test_order_hold_then_revision_then_sign_off_then_chat(self) -> None:
        self.assertEqual(self.mistake()["kind"], "hold_like_message")

        for mail_id in self.set_aside("reservation_attempts"):
            mail = row("mail", self.org, mail_id)
            self.copy.apply("mail", dict(mail, body="STATUS please confirm"))
        mistake = self.mistake()
        self.assertEqual(mistake["kind"], "higher_revision")
        self.assertEqual(mistake["record_id"], "x1620943281ba")
        self.assertEqual(mistake["why_set_aside"], "never attached to a mail")

        for quote_id in self.set_aside("quotes"):
            quote = row("documents", self.org, quote_id)
            self.copy.apply("documents", dict(quote, revision=1))
        mistake = self.mistake()
        self.assertEqual(mistake["kind"], "sign_off_does_not_count")
        self.assertEqual(mistake["why_set_aside"], "for an older quote")

        for sign_off_id in self.set_aside("sign_offs"):
            sign_off = row("signoffs", self.org, sign_off_id)
            self.copy.apply("signoffs", dict(sign_off, decision="hold"))
        mistake = self.mistake()
        self.assertEqual(mistake["kind"], "chat_does_not_count")
        self.assertIn("Pause supplier contact", mistake["why_tempting"])

    def test_the_choice_is_stable(self) -> None:
        self.assertEqual(self.mistake(), self.mistake())


class IncompleteRecordsTests(EditingTestCase):
    """Where the records fall short the explanation says so and still renders."""

    def setUp(self) -> None:
        super().setUp()
        self.question = opening(self.engine)
        self.org = self.question["org"]
        self.answer = json.loads(json.dumps(self.engine.answer(self.question)))

    def test_unusable_agreement(self) -> None:
        source = row("documents", self.org, self.answer["agreement"]["source"])
        self.copy.apply("documents", dict(source, status="draft"))
        data = explain.explain(self.engine, self.question)
        self.assertEqual(data["verdict"]["status"], "unknown")
        self.assertFalse(data["buses"]["known"])
        self.assertIsNone(data["buses"]["hold_prefix"])
        self.assertFalse(data["price"]["charges"]["available"])
        self.assertFalse(data["price"]["offer"]["available"])
        self.assertIsNone(data["prepared"]["supplier_draft"])
        self.assertIn("unknown", data["prepared"]["supplier_draft_withheld"])
        self.assertIn("Find the task's signed agreement first", data["next"]["meaning"])
        text = explain.render(data)
        self.assertIn("CANNOT CONFIRM A RESERVATION", text)
        self.assertIn("It was withheld", text)

    def test_no_eligible_offer(self) -> None:
        for quote in rows("documents"):
            if quote["org"] == self.org and quote["kind"] == "quotation":
                if quote.get("parent") == self.answer["agreement"]["source"]:
                    self.copy.apply("documents", dict(quote, status="draft"))
        data = explain.explain(self.engine, self.question)
        offer = data["price"]["offer"]
        self.assertEqual(offer, {"available": False, "reason": "no eligible quotation"})
        self.assertFalse(data["price"]["cleared"])
        self.assertIsNotNone(data["prepared"]["supplier_draft"])
        self.assertIn("none: no eligible quotation", explain.render(data))

    def test_no_policy(self) -> None:
        room = room_of(self.question)
        for policy in rows("policy"):
            if policy["org"] == self.org and policy["room"] == room:
                self.copy.apply("policy", dict(policy, at="2027-01-01T00:00+05:30"))
        data = explain.explain(self.engine, self.question)
        self.assertFalse(data["price"]["policy"]["available"])
        self.assertIsNone(data["price"]["sign_offs"])
        self.assertIsNone(data["price"]["contact"]["instruction"])
        self.assertIn("no policy recorded for this room", explain.render(data))


class WordingTests(unittest.TestCase):
    """What a person reads: labels instead of codes, plain plurals, one id style."""

    @classmethod
    def setUpClass(cls) -> None:
        engine = shared_engine()
        cls.explained = [
            (data, explain.render(data))
            for data in (explain.explain(engine, question) for question in engine.questions)
            if data["access"]["granted"]
        ]

    def test_no_lazy_plurals_or_broken_agreement(self) -> None:
        for _, text in self.explained:
            flat = " ".join(text.split())
            self.assertNotIn("(s)", flat)
            self.assertNotIn(" are left", flat)
            self.assertNotRegex(flat, r"\b1 (records|messages|minutes)\b")

    def test_time_left_reads_right_for_any_count(self) -> None:
        self.assertEqual(model._time_left(1), "The supplier cut-off is 1 minute away.")
        self.assertEqual(model._time_left(48), "The supplier cut-off is 48 minutes away.")
        self.assertEqual(model._time_left(0), "The supplier cut-off is now.")

    def test_decision_codes_are_shown_as_labels(self) -> None:
        codes = ("request_hold", "review_price", "pause_contact")
        for data, text in self.explained:
            step = data["next"]
            for code in codes:
                self.assertNotIn(code, text)
            flat = " ".join(text.split())
            self.assertIn(f"Action: {wording.action_label(step['action'])}. ", flat)
            label = wording.REMINDER_LABELS[step["reminder"]["decision"]]
            self.assertIn(f"Reminder: {label[0].upper()}{label[1:]}", flat)
            self.assertEqual(step["action_label"], wording.action_label(step["action"]))
            self.assertEqual(step["reminder"]["label"], label)

    def test_people_are_always_name_then_id_in_round_brackets(self) -> None:
        for data, text in self.explained:
            self.assertNotRegex(text, r"\[x[0-9a-f]{12}\]")
            for value in strings(data):
                self.assertNotRegex(value, r"\[x[0-9a-f]{12}\]")

    def test_records_are_named_with_nouns_not_table_names(self) -> None:
        # Table names that are not also the reader's plural noun.
        tables = r"\b(signoffs|access|chat) x[0-9a-f]{12}"
        for data, text in self.explained:
            self.assertNotRegex(" ".join(text.split()), tables)
            for claim in data["evidence"]:
                ref = wording.record_ref(claim["table"], claim["record_id"])
                self.assertIn(f"  {ref[0].upper()}{ref[1:]}: ", text)

    def test_india_time_is_said_once_for_the_whole_page(self) -> None:
        for _, text in self.explained:
            flat = " ".join(text.split())
            self.assertEqual(flat.count("India time"), 1)
            self.assertNotRegex(flat, r"\bIST\b")

    def test_json_keys_stay_stable(self) -> None:
        data, _ = self.explained[0]
        self.assertEqual(
            set(data),
            {
                "access", "simulated", "question", "verdict", "buses", "price", "next",
                "evidence", "set_aside", "prepared", "answer",
            },
        )
        self.assertLessEqual(
            {"action", "meaning", "why", "responsible", "owner", "reservation_open", "reminder"},
            set(data["next"]),
        )
        self.assertLessEqual(
            {"decision", "text", "ring", "surface_now", "ledger", "live", "ledger_owner"},
            set(data["next"]["reminder"]),
        )
        self.assertEqual(
            set(data["prepared"]),
            {"simulated", "note", "reminder", "supplier_draft", "supplier_draft_withheld"},
        )


class LayoutTests(unittest.TestCase):
    """The public entry point and the size of the parts behind it."""

    def test_the_entry_point_re_exports_the_parts(self) -> None:
        self.assertIs(explain.explain, model.explain)
        self.assertIs(explain.find_question, model.find_question)
        self.assertIs(explain.render, render.render)
        for name in ("add_parser", "run", "explain", "render", "find_question"):
            self.assertTrue(callable(getattr(explain, name)), name)

    def test_every_function_is_short(self) -> None:
        chief = Path(explain.__file__).resolve().parent
        paths = sorted((chief / "explaining").glob("*.py"))
        paths += [chief / name for name in ("explain.py", "drafts.py", "textsafe.py")]
        for path in paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    length = node.end_lineno - node.lineno + 1  # type: ignore[operator]
                    with self.subTest(path=path.name, function=node.name):
                        self.assertLessEqual(length, MAX_FUNCTION_LINES)


class VocabularyTests(unittest.TestCase):
    """The explanation keeps to the engine's own vocabulary."""

    def test_every_action_has_plain_words(self) -> None:
        engine = shared_engine()
        seen = set()
        for question in engine.questions:
            data = explain.explain(engine, question)
            if data["access"]["granted"]:
                seen.add(data["next"]["action"])
                self.assertTrue(data["next"]["meaning"].endswith("."))
        expected = {rules.CLOSED, rules.ESCALATE, rules.PAUSE_CONTACT}
        self.assertEqual(seen, expected | {rules.REVIEW_PRICE, rules.REQUEST_HOLD})


if __name__ == "__main__":
    unittest.main()
