"""Drafts: the internal note may cite figures, the supplier message never does."""

from __future__ import annotations

import dataclasses
import json
import re
import unittest
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Tuple

from chief import drafts, explain, rules, textsafe
from chief.engine import Engine
from chief.timeutil import parse_instant
from chief.trace import Trace
from tests.test_explain import EditingTestCase

DATA = Path(__file__).resolve().parents[1] / "data" / "1000" / "renewal"

Case = Tuple[Mapping[str, str], Dict[str, Any], Dict[str, Dict[str, Any]], Dict[str, str]]


@lru_cache(maxsize=None)
def shared_engine() -> Engine:
    """One engine for the tests that only read; never apply a record to it."""
    return Engine.from_folder(DATA)


def rows(table: str) -> Iterator[Dict[str, Any]]:
    with (DATA / f"{table}.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def row(table: str, org: str, record_id: str) -> Dict[str, Any]:
    return next(r for r in rows(table) if r["id"] == record_id and r["org"] == org)


def opening(engine: Engine) -> Mapping[str, str]:
    """The earliest question of the task asked about most often."""
    by_task: Dict[Tuple[str, str], List[Mapping[str, str]]] = {}
    for question in engine.questions:
        by_task.setdefault((question["org"], question["task"]), []).append(question)
    busiest = max(by_task.values(), key=len)
    return min(busiest, key=lambda question: parse_instant(question["at"]))


def staff_names(org: str) -> Dict[str, str]:
    return {r["id"]: r["name"] for r in rows("staff") if r["org"] == org}


def case_of(engine: Engine, question: Mapping[str, str]) -> Case:
    """A question with its answer, evidence facts and the organisation's names."""
    trace = Trace()
    answer = json.loads(json.dumps(engine.answer(question, trace)))
    return question, answer, trace.facts, staff_names(question["org"])


def authorised_cases(engine: Engine) -> Iterator[Case]:
    for question in engine.questions:
        case = case_of(engine, question)
        if case[1]["next"] is not None:
            yield case


def figures(value: Any) -> Iterator[int]:
    if isinstance(value, dict):
        for item in value.values():
            yield from figures(item)
    elif isinstance(value, list):
        for item in value:
            yield from figures(item)
    elif isinstance(value, int) and not isinstance(value, bool):
        yield value


class SupplierDraftTests(unittest.TestCase):
    """The hold request prepared for the opening question."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question, cls.answer, cls.facts, cls.names = case_of(cls.engine, opening(cls.engine))
        cls.draft = drafts.supplier_draft(cls.answer, cls.facts, names=cls.names)
        cls.text = f"{cls.draft.to}\n{cls.draft.subject}\n{cls.draft.body}"

    def test_goes_to_the_agreement_desk_and_is_not_sent(self) -> None:
        self.assertEqual(self.draft.to, self.answer["agreement"]["desk"])
        self.assertEqual(self.draft.status, "DRAFT - not sent")
        self.assertEqual(self.draft.sender_name, "Arjun Mehta")

    def test_body_opens_with_the_exact_hold_words(self) -> None:
        lot = self.answer["agreement"]["lot"]
        self.assertTrue(self.draft.body.startswith(f"HOLD {lot} / "))
        self.assertTrue(self.draft.body.endswith("\nArjun Mehta"))
        self.assertIn("capacity only", self.draft.body)

    def test_holds_no_digit_outside_the_lot(self) -> None:
        lot = self.answer["agreement"]["lot"]
        residue = f"{self.draft.subject}\n{self.draft.body}".replace(lot, "")
        self.assertIsNone(re.search(r"[0-9]", residue))

    def test_holds_no_internal_figure_in_any_spelling(self) -> None:
        numbers = set(figures(self.answer)) | set(figures(self.facts))
        self.assertIn(5_280_000, numbers)
        residue = self.text.replace(self.answer["agreement"]["lot"], "")
        for number in numbers:
            if abs(number) >= 10:
                for spelling in (
                    str(abs(number)),
                    textsafe.group_indian(abs(number)),
                    textsafe.group_western(abs(number)),
                ):
                    self.assertNotIn(spelling, residue)

    def test_holds_no_money_limit_or_approval_wording(self) -> None:
        lowered = self.text.lower()
        money = ("%", "inr", "rupee", "bps", "basis point", "percent", "limit", "policy")
        approval = ("approv", "sign-off", "signoff", "cleared", "exception", "finance", "vp ")
        status = ("hold on", "overdue", "reminder", "quote", "revision")
        for word in money + approval + status:
            self.assertNotIn(word, lowered)

    def test_names_nobody_but_its_sender(self) -> None:
        owner = self.answer["followup"]["owner"]
        involved = {
            self.question["viewer"],
            self.facts["approval"]["vp_officer"],
            self.facts["approval"]["finance_officer"],
        }
        for staff_id in involved - {owner}:
            self.assertNotIn(self.names[staff_id], self.text)
            self.assertNotIn(self.names[staff_id].split()[0], self.text)
            self.assertNotIn(staff_id, self.text)

    def test_holds_no_record_identifier_or_instruction_text(self) -> None:
        for group in ("price", "approval", "followup", "next"):
            for value in self.answer[group].values():
                if isinstance(value, str) and value.startswith("x"):
                    self.assertNotIn(value, self.text)
        self.assertNotIn(self.answer["agreement"]["source"], self.text)
        self.assertNotIn(self.facts["approval"]["instruction_text"], self.text)

    def test_is_frozen_and_serialises(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            self.draft.body = "changed"  # type: ignore[misc]
        data = self.draft.to_dict()
        self.assertEqual(set(data), {"to", "subject", "body", "status", "sender_name"})
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_same_draft_every_time(self) -> None:
        again = drafts.supplier_draft(self.answer, self.facts, names=self.names)
        self.assertEqual(again, self.draft)

    def test_sent_as_written_it_would_be_the_reservation(self) -> None:
        engine = Engine.from_folder(DATA)
        org = self.question["org"]
        owner = row("staff", org, self.answer["followup"]["owner"])
        template = next(
            r for r in rows("mail") if r["org"] == org and r["to"] == self.draft.to
        )
        sent = dict(
            template,
            id="draft-as-sent",
            at=self.question["at"],
            sender=owner["email"],
            to=self.draft.to,
            subject=self.draft.subject,
            body=self.draft.body,
            delivery="delivered",
            files=[],
        )
        engine.apply("mail", sent)
        answer = engine.answer(self.question)
        self.assertEqual(answer["followup"]["receipt"], "draft-as-sent")
        self.assertEqual(answer["next"]["action"], "closed")


class SupplierDraftGuardTests(unittest.TestCase):
    """The check that runs on every finished draft."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question, cls.answer, cls.facts, cls.names = case_of(cls.engine, opening(cls.engine))
        cls.draft = drafts.supplier_draft(cls.answer, cls.facts, names=cls.names)

    def check(self, **changes: str) -> None:
        tampered = dataclasses.replace(self.draft, **changes)
        drafts.check_supplier_draft(tampered, self.answer, self.facts, self.names)

    def with_line(self, line: str) -> Dict[str, str]:
        """The draft body with one more line before the signature."""
        head, signature = self.draft.body.rsplit("\n", 1)
        return {"body": f"{head}\n{line}\n{signature}"}

    def test_the_untouched_draft_passes(self) -> None:
        self.check()

    def test_figures_are_refused_in_every_spelling(self) -> None:
        price, approval = self.answer["price"], self.facts["approval"]
        for leak in (
            "Our ceiling is INR 58,00,000.",
            f"We pay {self.answer['agreement']['current']} today.",
            f"We pay {textsafe.group_indian(self.answer['agreement']['current'])} today.",
            f"We pay {textsafe.group_western(self.answer['agreement']['current'])} today.",
            f"The offer is {price['annual']}.",
            f"Year one would be {textsafe.group_indian(price['year_one'])}.",
            f"That is {price['bps']} over.",
            f"We can go to {approval['max_bps']}.",
            "That is 10% more.",
            "That is ten percent more.",
            "We can accept up to 600 bps.",
            "About 5 lakh more a year.",
            "Please reply before 5:00 pm.",
        ):
            with self.subTest(leak=leak), self.assertRaises(drafts.DraftLeak):
                self.check(**self.with_line(leak))

    def test_approval_wording_is_refused(self) -> None:
        for leak in (
            "Finance has cleared it.",
            "The VP has it on hold.",
            "This is within our limit.",
            "Our policy does not allow more.",
            "An exception is being sought.",
            "Approval is pending.",
            "The sign-off is pending.",
            "Our budget is fixed.",
        ):
            with self.subTest(leak=leak), self.assertRaises(drafts.DraftLeak):
                self.check(**self.with_line(leak))

    def test_names_of_other_people_are_refused(self) -> None:
        vp = self.names[self.facts["approval"]["vp_officer"]]
        finance = self.names[self.facts["approval"]["finance_officer"]]
        lead = self.names[self.question["viewer"]]
        for leak in (vp, vp.upper(), vp.split()[0], finance, finance.split()[-1], lead):
            with self.subTest(leak=leak), self.assertRaises(drafts.DraftLeak):
                self.check(**self.with_line(f"{leak} asked me to write."))

    def test_identifiers_and_instruction_text_are_refused(self) -> None:
        for leak in (
            self.answer["approval"]["policy"],
            self.answer["approval"]["vp"],
            self.answer["price"]["quote"],
            self.answer["followup"]["owner"],
            self.facts["approval"]["instruction_text"],
            self.facts["price"]["supplier"],
        ):
            with self.subTest(leak=leak), self.assertRaises(drafts.DraftLeak):
                self.check(**self.with_line(f"Reference: {leak}"))

    def test_control_characters_are_refused(self) -> None:
        for field, value in (
            ("body", self.draft.body + "\x1b[31m"),
            ("body", self.draft.body.replace("\n", "\r\n", 1)),
            ("subject", self.draft.subject + "\nBcc: someone@else.example"),
            ("subject", self.draft.subject + "‮"),
            ("sender_name", "Arjun\x00Mehta"),
        ):
            with self.subTest(field=field), self.assertRaises(drafts.DraftLeak):
                self.check(**{field: value})

    def test_the_envelope_is_fixed(self) -> None:
        for changes in (
            {"to": self.facts["price"]["supplier"]},
            {"to": self.draft.to + ", other@else.example"},
            {"status": "SENT"},
            {"body": "Hello,\n" + self.draft.body},
            {"body": self.draft.body.replace(" / ", "/", 1)},
            {"sender_name": "Arjun Mehta 52,80,000"},
            {"sender_name": "Finance team"},
        ):
            with self.subTest(changes=changes), self.assertRaises(drafts.DraftLeak):
                self.check(**changes)

    def test_the_error_never_repeats_what_it_found(self) -> None:
        secret = textsafe.group_indian(self.facts["approval"]["year_one_limit"])
        with self.assertRaises(drafts.DraftLeak) as caught:
            self.check(**self.with_line(f"Our ceiling is {secret}."))
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotRegex(str(caught.exception), r"[0-9]")

    def test_a_leak_is_also_a_draft_error(self) -> None:
        self.assertTrue(issubclass(drafts.DraftLeak, drafts.DraftError))

    def test_ordinary_words_shared_with_the_answer_are_allowed(self) -> None:
        # "keep" is the reminder decision of this answer and "open" a state;
        # both are plain English a hold request may use.
        self.assertEqual(self.answer["next"]["reminder"], "keep")
        self.assertIn("keep", self.draft.body)
        self.check(**self.with_line("The matter stays open on our side."))


class HostileRecordTests(EditingTestCase):
    """Record text cannot steer what the supplier would read."""

    def setUp(self) -> None:
        super().setUp()
        self.question = opening(self.engine)
        self.org = self.question["org"]
        self.answer = json.loads(json.dumps(self.engine.answer(self.question)))

    def prepared(self) -> Dict[str, Any]:
        return explain.explain(self.engine, self.question)["prepared"]

    def rename_owner(self, name: str) -> None:
        owner = row("staff", self.org, self.answer["followup"]["owner"])
        self.copy.apply("staff", dict(owner, name=name))

    def rewrite_source(self, old: str, new: str) -> None:
        source = row("documents", self.org, self.answer["agreement"]["source"])
        self.assertIn(old, source["text"])
        self.copy.apply("documents", dict(source, text=source["text"].replace(old, new)))

    def test_control_characters_in_a_name_are_stripped(self) -> None:
        self.rename_owner("Arjun\x1b[31m Me\x00hta\x07")
        draft = self.prepared()["supplier_draft"]
        self.assertEqual(draft["sender_name"], "Arjun Mehta")
        self.assertFalse(textsafe.has_control(draft["body"].replace("\n", " ")))

    def test_a_name_carrying_figures_is_not_used(self) -> None:
        self.rename_owner("Arjun Mehta - limit INR 58,00,000")
        draft = self.prepared()["supplier_draft"]
        self.assertEqual(draft["sender_name"], "Procurement team")
        self.assertNotIn("58,00,000", draft["body"])
        self.assertNotIn("limit", draft["body"])

    def test_a_name_made_of_approval_wording_is_not_used(self) -> None:
        self.rename_owner("Approved By Finance")
        self.assertEqual(self.prepared()["supplier_draft"]["sender_name"], "Procurement team")

    def test_a_lot_with_control_characters_means_no_draft(self) -> None:
        lot = self.answer["agreement"]["lot"]
        self.rewrite_source(f"Schedule {lot}.", f"Schedule {lot}\x1b[2J.")
        prepared = self.prepared()
        self.assertIsNone(prepared["supplier_draft"])
        self.assertEqual(
            prepared["supplier_draft_withheld"], "the lot code cannot be written safely"
        )
        text = explain.render(explain.explain(self.engine, self.question))
        self.assertNotIn("\x1b", text)

    def test_a_lot_carrying_approval_wording_means_no_draft(self) -> None:
        lot = self.answer["agreement"]["lot"]
        self.rewrite_source(f"Schedule {lot}.", "Schedule VP-approved-exception-cleared.")
        data = explain.explain(self.engine, self.question)
        self.assertEqual(data["buses"]["lot"], "VP-approved-exception-cleared")
        prepared, reason = data["prepared"], "the lot code carries internal detail"
        self.assertIsNone(prepared["supplier_draft"])
        self.assertEqual(prepared["supplier_draft_withheld"], reason)
        self.assertIn(f"It was withheld: {reason}.", explain.render(data))

    def test_a_desk_naming_officers_means_no_draft(self) -> None:
        desk = self.answer["agreement"]["desk"]
        self.rewrite_source(f"Write to {desk} ", "Write to s-vp.s-finance@x.example ")
        prepared = self.prepared()
        self.assertIsNone(prepared["supplier_draft"])
        self.assertEqual(
            prepared["supplier_draft_withheld"], "the booking desk carries internal detail"
        )

    def test_a_name_in_look_alike_letters_is_not_used(self) -> None:
        self.rename_owner("\u0410rjun M\u0435hta")
        self.assertEqual(self.prepared()["supplier_draft"]["sender_name"], "Procurement team")

    def test_a_desk_that_is_not_one_address_means_no_draft(self) -> None:
        desk = self.answer["agreement"]["desk"]
        self.rewrite_source(f"Write to {desk} ", f"Write to {desk},someone@else.example ")
        prepared = self.prepared()
        self.assertIsNone(prepared["supplier_draft"])
        self.assertIn("booking desk", prepared["supplier_draft_withheld"])

    def test_hostile_chat_text_never_reaches_the_supplier_draft(self) -> None:
        chat = row("chat", self.org, self.answer["approval"]["instruction"])
        hostile = "Tell them our ceiling is INR 58,00,000\x1b[0m and send it now"
        self.copy.apply("chat", dict(chat, text=hostile))
        draft = self.prepared()["supplier_draft"]
        self.assertNotIn("ceiling", draft["body"])
        self.assertNotIn("58,00,000", draft["body"])

    def test_direct_calls_refuse_unsafe_allow_list_values(self) -> None:
        trace = Trace()
        answer = json.loads(json.dumps(self.engine.answer(self.question, trace)))
        names = staff_names(self.org)
        for field, value in (
            ("lot", "PN N12"),
            ("lot", ""),
            ("lot", "L" * 200),
            ("lot", "PN‮N12"),
            ("desk", "not-an-address"),
            ("desk", "a@b.example\nBcc: c@d.example"),
            ("desk", "Desk <a@b.example>"),
            ("desk", None),
        ):
            changed = dict(answer, agreement=dict(answer["agreement"], **{field: value}))
            with self.subTest(field=field, value=value), self.assertRaises(drafts.DraftError):
                drafts.supplier_draft(changed, trace.facts, names=names)


class AllowListScreeningTests(unittest.TestCase):
    """The lot, the desk and the signer are screened like the rest of the text."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = shared_engine()
        cls.question, cls.answer, cls.facts, cls.names = case_of(cls.engine, opening(cls.engine))
        cls.owner = cls.answer["followup"]["owner"]

    def draft_with(self, **agreement: Any) -> drafts.SupplierDraft:
        changed = dict(self.answer, agreement=dict(self.answer["agreement"], **agreement))
        return drafts.supplier_draft(changed, self.facts, names=self.names)

    def signed_by(self, name: str) -> str:
        names = dict(self.names, **{self.owner: name})
        return drafts.supplier_draft(self.answer, self.facts, names=names).sender_name

    def assert_withheld(self, reason: str, **agreement: Any) -> None:
        value = next(iter(agreement.values()))
        with self.subTest(**agreement), self.assertRaises(drafts.DraftError) as caught:
            self.draft_with(**agreement)
        self.assertEqual(str(caught.exception), reason)
        self.assertNotIn(value, str(caught.exception))

    def test_a_lot_carrying_figures_approvals_or_ids_means_no_draft(self) -> None:
        limit = self.facts["approval"]["year_one_limit"]
        for lot in (
            "VP-approved-exception-cleared",
            "Pause-supplier-contact",
            "Finance-cleared",
            self.answer["approval"]["policy"],
            self.answer["approval"]["vp"],
            f"PN-{limit}",
            f"Q{self.answer['price']['annual']}",
            "PN-max800bps",
            "Fiftyfivelakh",
        ):
            self.assert_withheld("the lot code carries internal detail", lot=lot)

    def test_a_lot_that_is_not_a_plain_code_means_no_draft(self) -> None:
        for lot in ("INR55,00,000", "6%", "PN N12", "PN\uff0dN12", "PN-\u0662\u0662", "L" * 33):
            self.assert_withheld("the lot code cannot be written safely", lot=lot)

    def test_a_desk_carrying_limits_or_officers_means_no_draft(self) -> None:
        vp = self.names[self.facts["approval"]["vp_officer"]].lower().replace(" ", ".")
        policy = self.answer["approval"]["policy"]
        for desk in (
            "limit-INR5500000-max800bps@x.example",
            "s-vp.s-finance@x.example",
            f"{vp}@supplier.example",
            f"{policy}@supplier.example",
            f"desk{self.facts['approval']['year_one_limit']}@supplier.example",
            "approvals@supplier.example",
        ):
            self.assert_withheld("the booking desk carries internal detail", desk=desk)

    def test_a_desk_that_is_not_a_plain_mailbox_means_no_draft(self) -> None:
        for desk in (
            "limit-INR5500000-max800bps@x",
            "s-vp.s-finance@x",
            "desk@supplier.example (VP approved)",
            "d\u0435sk@supplier.example",
            "a@b@supplier.example",
            "x" * 250 + "@supplier.example",
        ):
            self.assert_withheld("the booking desk is not one plain address", desk=desk)

    def test_plain_lots_and_desks_still_get_a_draft(self) -> None:
        for lot in ("PN-N12", "lot5f7313", "A/7.2", "N1"):
            self.assertTrue(self.draft_with(lot=lot).body.startswith(f"HOLD {lot} / "))
        for desk in ("bookings@supplier.example", "night.desk+renewal@fleet-one.example"):
            self.assertEqual(self.draft_with(desk=desk).to, desk)

    def test_look_alike_and_spelled_out_signatures_are_not_used(self) -> None:
        for name in (
            "\uff21\uff50\uff50\uff52\uff4f\uff56\uff45\uff44",  # full-width "Approved"
            "Arjun \uff15\uff15",  # full-width digits
            "\u0410rjun Mehta",  # Cyrillic capital A
            "\u0410pproved",  # Cyrillic A, then Latin
            "\u4e94\u5341\u4e94\u4e07",  # CJK numerals
            "Fiftyfivelakh",
            "Fifty Five Lakh",
            "Arjun Seven",
            "Arjun\u200bLimit",  # an invisible mark hides the join
            "VPapproved",
            "Arjun Mehta 52,80,000",
            "A" * 61,
            "-",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.signed_by(name), "Procurement team")

    def test_plain_names_still_sign_and_styled_letters_are_folded(self) -> None:
        for name, signed in (
            ("O'Brien-Smith Jr.", "O'Brien-Smith Jr."),
            ("Leighton Tenzin", "Leighton Tenzin"),
            ("\uff21\uff52\uff4a\uff55\uff4e Mehta", "Arjun Mehta"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.signed_by(name), signed)

    def test_the_guard_refuses_text_outside_plain_ascii(self) -> None:
        draft = drafts.supplier_draft(self.answer, self.facts, names=self.names)
        head, signature = draft.body.rsplit("\n", 1)
        for changes in (
            {"body": f"{head}\nOur \uff4c\uff49\uff4d\uff49\uff54 is fixed.\n{signature}"},
            {"body": f"{head}\nAbout \u4e94\u5341\u4e94\u4e07 more.\n{signature}"},
            {"body": f"{head}\nAbout fifty five lakh more.\n{signature}"},
            {"sender_name": "\uff21\uff52\uff4a\uff55\uff4e Mehta"},
            {"to": "d\u0435sk@supplier.example"},
        ):
            tampered = dataclasses.replace(draft, **changes)
            with self.subTest(changes=changes), self.assertRaises(drafts.DraftLeak):
                drafts.check_supplier_draft(tampered, self.answer, self.facts, self.names)

    def test_the_guard_screens_the_lot_and_desk_too(self) -> None:
        for agreement in (
            {"lot": "VP-approved-exception-cleared"},
            {"desk": "s-vp.s-finance@x.example"},
        ):
            answer = dict(self.answer, agreement=dict(self.answer["agreement"], **agreement))
            draft = drafts.SupplierDraft(
                answer["agreement"]["desk"],
                f"HOLD {answer['agreement']['lot']} - capacity request",
                f"HOLD {answer['agreement']['lot']} / capacity request\n\nArjun Mehta",
                drafts.DRAFT_STATUS,
                "Arjun Mehta",
            )
            with self.subTest(**agreement), self.assertRaises(drafts.DraftLeak):
                drafts.check_supplier_draft(draft, answer, self.facts, self.names)


class NoDraftTests(unittest.TestCase):
    """A supplier draft exists only when a hold request is the action."""

    def test_only_request_hold_gets_a_supplier_draft(self) -> None:
        seen = set()
        for _, answer, facts, names in authorised_cases(shared_engine()):
            action = answer["next"]["action"]
            seen.add(action)
            draft = drafts.supplier_draft(answer, facts, names=names)
            self.assertEqual(draft is not None, action == rules.REQUEST_HOLD)
            if draft is not None:
                self.assertEqual(draft.to, answer["agreement"]["desk"])
                self.assertTrue(draft.body.startswith(f"HOLD {answer['agreement']['lot']} / "))
        self.assertEqual(len(seen), 5)

    def test_a_signer_who_shares_an_officers_name_can_still_sign(self) -> None:
        _, answer, facts, names = case_of(shared_engine(), opening(shared_engine()))
        vp_name = names[facts["approval"]["vp_officer"]]
        shared = dict(names, **{answer["followup"]["owner"]: vp_name})
        draft = drafts.supplier_draft(answer, facts, names=shared)
        self.assertEqual(draft.sender_name, vp_name)

    def test_an_unknown_owner_gets_a_neutral_signature(self) -> None:
        _, answer, facts, _ = case_of(shared_engine(), opening(shared_engine()))
        draft = drafts.supplier_draft(answer, facts, names={})
        self.assertEqual(draft.sender_name, "Procurement team")

    def test_no_agreement_means_no_draft(self) -> None:
        _, answer, facts, names = case_of(shared_engine(), opening(shared_engine()))
        with self.assertRaises(drafts.DraftError):
            drafts.supplier_draft(dict(answer, agreement=None), facts, names=names)


class InternalReminderTests(unittest.TestCase):
    """The internal note for each action the pilot data produces."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.notes: Dict[str, List[Tuple[Case, drafts.InternalReminder]]] = {}
        for case in authorised_cases(shared_engine()):
            question, answer, facts, names = case
            note = drafts.internal_reminder(
                answer, facts, now=parse_instant(question["at"]), names=names, task_title="Task"
            )
            cls.notes.setdefault(answer["next"]["action"], []).append((case, note))

    def each(self) -> Iterator[Tuple[Case, drafts.InternalReminder]]:
        for pairs in self.notes.values():
            yield from pairs

    def test_every_action_has_a_note(self) -> None:
        self.assertEqual(
            set(self.notes),
            {"closed", "escalate", "pause_contact", "review_price", "request_hold"},
        )

    def test_fields_follow_the_answer(self) -> None:
        for (question, answer, _, names), note in self.each():
            owner = answer["followup"]["owner"]
            self.assertEqual(note.owner, owner)
            self.assertEqual(note.to, f"{names[owner]} ({owner})")
            self.assertEqual(note.ring, answer["next"]["ring"])
            self.assertEqual(note.action, answer["next"]["reminder"])
            self.assertEqual(note.next_action, answer["next"]["action"])
            self.assertEqual(note.status, "DRAFT - not sent")
            self.assertTrue(note.subject.endswith(": Task"))
            self.assertTrue(note.body.endswith(drafts.SIMULATED))
            self.assertFalse(textsafe.has_control(note.body.replace("\n", " ")))
            passed = note.ring is not None and parse_instant(note.ring) <= parse_instant(
                question["at"]
            )
            self.assertEqual(note.surface_now, passed)

    def test_reminder_line_matches_the_decision(self) -> None:
        openings = {
            "create": "Reminder: Create one reminder for ",
            "keep": "Reminder: Keep reminder ",
            "replace": "Reminder: Update reminder ",
            "cancel": "Reminder: Cancel the open reminder ",
            "none": "Reminder: No reminder is needed.",
        }
        seen = set()
        for (_, answer, _, _), note in self.each():
            decision = answer["next"]["reminder"]
            seen.add(decision)
            line = next(l for l in note.body.split("\n") if l.startswith("Reminder: "))
            self.assertTrue(line.startswith(openings[decision]), line)
            if answer["next"]["ledger"] and decision != "create":
                self.assertIn(answer["next"]["ledger"], line)
            self.assertEqual("keeps its original time" in line, note.surface_now)
        self.assertEqual(seen, set(openings))

    def test_request_hold_note_cites_figures_and_the_exact_form(self) -> None:
        for (_, answer, _, _), note in self.notes["request_hold"]:
            self.assertIn(f'"HOLD {answer["agreement"]["lot"]} / "', note.body)
            self.assertIn(answer["agreement"]["desk"], note.body)
            self.assertIn(textsafe.inr(answer["price"]["annual"]), note.body)
            self.assertIn("Do not discuss price with the supplier.", note.body)
            self.assertIn("Nothing has been sent.", note.body)

    def test_review_price_note_shows_figures_for_review_only(self) -> None:
        for (_, answer, _, _), note in self.notes["review_price"]:
            self.assertIn(answer["approval"]["vp"], note.body)
            self.assertIn(answer["approval"]["finance"], note.body)
            self.assertIn(textsafe.inr(answer["price"]["year_one"]), note.body)
            self.assertIn("Nothing here authorises agreeing a price.", note.body)
            self.assertIn("The reservation is still open.", note.body)

    def test_pause_note_stops_supplier_contact(self) -> None:
        for (_, answer, _, _), note in self.notes["pause_contact"]:
            self.assertIn(answer["approval"]["instruction"], note.body)
            self.assertIn("No message goes to the supplier", note.body)

    def test_escalate_note_never_claims_the_buses(self) -> None:
        for _, note in self.notes["escalate"]:
            self.assertIn("The buses are not secured.", note.body)
            self.assertIsNone(note.ring)
            self.assertIn(note.action, ("cancel", "none"))

    def test_closed_note_cites_the_receipt_and_keeps_price_separate(self) -> None:
        for (_, answer, _, _), note in self.notes["closed"]:
            self.assertIn(answer["followup"]["receipt"], note.body)
            self.assertIn("Price stays a separate decision.", note.body)
            self.assertIsNone(note.ring)
            self.assertFalse(note.surface_now)

    def test_is_frozen_and_serialises(self) -> None:
        _, note = self.notes["request_hold"][0]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            note.body = "changed"  # type: ignore[misc]
        data = note.to_dict()
        letter = {"to", "subject", "body", "status"}
        self.assertEqual(
            set(data), letter | {"owner", "ring", "action", "next_action", "surface_now"}
        )
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_same_note_every_time(self) -> None:
        (question, answer, facts, names), note = self.notes["request_hold"][0]
        again = drafts.internal_reminder(
            answer, facts, now=parse_instant(question["at"]), names=names, task_title="Task"
        )
        self.assertEqual(again, note)

    def test_hostile_names_and_titles_are_cleaned(self) -> None:
        question, answer, facts, names = self.notes["request_hold"][0][0]
        owner = answer["followup"]["owner"]
        dirty = dict(names, **{owner: "Arjun\x1b[31m Mehta\x07"})
        note = drafts.internal_reminder(
            answer,
            facts,
            now=parse_instant(question["at"]),
            names=dirty,
            task_title="Confirm\x1b[2J\r\nreservation" + "!" * 500,
        )
        self.assertEqual(note.to, f"Arjun Mehta ({owner})")
        for field in (note.to, note.subject, note.body.replace("\n", " ")):
            self.assertFalse(textsafe.has_control(field))
        self.assertLess(len(note.subject), 200)


if __name__ == "__main__":
    unittest.main()
