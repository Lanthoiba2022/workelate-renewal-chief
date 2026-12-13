"""The indexed engine and the unindexed reference answerer must agree.

The two share no code: the reference re-scans plain lists for every question.
Agreement on the shipped pilot shows the indexes lose nothing; agreement on
synthetic datasets, asked at every recorded instant and one second either
side of it, shows the two also draw every boundary in the same place.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Set

from chief import baseline
from chief.engine import Engine
from chief.terms import parse_agreement
from chief.timeutil import parse_instant
from tests import support
from tests.support import (
    ANALYST,
    BACKUP,
    FINANCE,
    LEAD,
    OLD_VP,
    OTHER_ORG,
    OWNER,
    VP,
    access,
    chat,
    handoff,
    hold,
    ist,
    letter,
    mail,
    policy,
    quote,
    quote_lines,
    reminder,
    rider,
    signoff,
    utc,
)

SHIPPED = support.REPO / "data" / "1000" / "renewal"
ROLLOUT = support.REPO / "data" / "10000" / "renewal"
_STAMP_FIELDS = ("at", "effective", "due", "access_ends")

Row = Dict[str, Any]
Answers = Dict[str, Dict[str, Any]]


def normalised(groups: Mapping[str, Any]) -> Dict[str, Any]:
    """An answer with the one field whose order is left open put in order."""
    out = {group: groups[group] for group in support.GROUPS}
    if out["agreement"] is not None:
        out["agreement"] = dict(out["agreement"], riders=sorted(out["agreement"]["riders"]))
    return out


def engine_answers(folder: Path) -> Answers:
    return {qid: normalised(groups) for qid, groups in Engine.from_folder(folder).answer_all()}


def baseline_answers(folder: Path) -> Answers:
    """Run the reference answerer the way its command line does."""
    out = io.StringIO()
    baseline.run(folder, out)
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    return {row["q"]: normalised(row) for row in rows}


def instants(rows: Mapping[str, Sequence[Row]]) -> Set[int]:
    """Every instant a dataset mentions: record stamps and contract cut-offs."""
    found: Set[int] = set()
    for _, row in support.each_table(rows):
        found.update(parse_instant(row[name]) for name in _STAMP_FIELDS if row.get(name))
        terms = parse_agreement(row["text"]) if row.get("kind") == "agreement" else None
        if terms is not None:
            found.add(terms.cutoff)
    return found


def spelled(epoch: int) -> str:
    """An epoch second as a UTC stamp with seconds."""
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def sweep(rows: Mapping[str, Sequence[Row]], viewers: Sequence[str]) -> List[Row]:
    """Questions at every mentioned instant and one second before and after it."""
    moments = sorted({moment + shift for moment in instants(rows) for shift in (-1, 0, 1)})
    return [
        support.question(spelled(moment), f"q-{viewer}-{moment}", viewer=viewer)
        for viewer in viewers
        for moment in moments
    ]


class AgreementCase(unittest.TestCase):
    """Compares the two answerers on one synthetic dataset, question by question."""

    maxDiff = None

    def assertAgreement(
        self, viewers: Sequence[str] = (LEAD,), minimum: int = 20, **overrides: Any
    ) -> Answers:
        rows = support.tables(**overrides)
        rows["questions"] = sweep(rows, viewers)
        self.assertGreaterEqual(len(rows["questions"]), minimum)
        with tempfile.TemporaryDirectory(prefix="chief-test-") as scratch:
            folder = support.write_tables(Path(scratch), rows)
            fast, slow = engine_answers(folder), baseline_answers(folder)
        self.assertEqual(list(fast), [question["id"] for question in rows["questions"]])
        self.assertEqual(list(slow), list(fast))
        asked = {question["id"]: question for question in rows["questions"]}
        for question_id, groups in fast.items():
            for group in support.GROUPS:
                if groups[group] != slow[question_id][group]:
                    self.fail(
                        f"{group} differs for {asked[question_id]}:\n"
                        f"  engine   {groups[group]}\n  baseline {slow[question_id][group]}"
                    )
        return fast

    def assertSeen(self, answers: Answers, group: str, field: str, *values: Any) -> None:
        """The sweep must actually reach each outcome it was built to exercise."""
        seen = {
            json.dumps(groups[group][field]) for groups in answers.values() if groups[group]
        }
        for value in values:
            self.assertIn(json.dumps(value), seen, f"{group}.{field} never took this value")


class ShippedAgreementTests(unittest.TestCase):
    """Identical answers on the shipped data."""

    maxDiff = None

    def test_pilot_answers_are_identical(self) -> None:
        fast, slow = engine_answers(SHIPPED), baseline_answers(SHIPPED)
        self.assertEqual(len(fast), 121)
        self.assertEqual(list(slow), list(fast))
        self.assertEqual(slow, fast)

    def test_rollout_sample_is_identical(self) -> None:
        if not ROLLOUT.is_dir():
            self.skipTest(f"{ROLLOUT} is not available")
        engine = Engine.from_folder(ROLLOUT)
        tables = baseline.load(ROLLOUT)
        # A full unindexed pass over the rollout takes too long for a unit test.
        picked = engine.questions[::48]
        self.assertGreaterEqual(len(picked), 25)
        for question in picked:
            with self.subTest(question=question["id"]):
                self.assertEqual(
                    normalised(baseline.answer(question, tables)),
                    normalised(engine.answer(question)),
                )


R2_LINES = quote_lines(fleet=("Fleet", 410000, "month"))
PAUSE = "Pause supplier contact until Finance replies."


class SyntheticAgreementTests(AgreementCase):
    """Boundary datasets, swept one second either side of every instant."""

    def test_default_dataset(self) -> None:
        answers = self.assertAgreement(viewers=(LEAD, ANALYST))
        self.assertSeen(answers, "followup", "state", "open", "overdue", "expired")
        self.assertSeen(answers, "next", "action", "request_hold", "escalate")

    def test_access_changes(self) -> None:
        rows = [
            access(),
            access("a-revoke", "revoke", at=ist("13:00")),
            access("a-again", "grant", at=ist("13:30")),
            access("a-tie-1", "grant", at=ist("15:00")),
            access("a-tie-2", "revoke", at=ist("15:00")),
            access("a-back", "grant", at=utc("10:30")),
            access("a-analyst", "grant", at=ist("14:00"), viewer=ANALYST),
            access("a-analyst-out", "revoke", at=ist("16:30"), viewer=ANALYST),
            access("a-elsewhere", "grant", at=ist("12:00"), viewer=BACKUP, room="room-other"),
        ]
        answers = self.assertAgreement(viewers=(LEAD, ANALYST, BACKUP), access=rows)
        refused = sum(groups["next"] is None for groups in answers.values())
        self.assertGreater(refused, 20)
        self.assertGreater(len(answers) - refused, 20)

    def test_riders(self) -> None:
        riders = [
            rider("d-b1", (("Standby vehicles", 60000, "month"),), at=ist("17:40", "2026-12-10")),
            rider("d-b2", (("Standby vehicles", 10000, "month"),), at=ist("13:00"),
                  effective=ist("13:30")),
            rider("d-b3", (("Standby vehicles", 75000, "month"),), at=ist("13:10"), status="draft"),
            rider("d-b4", (("Standby vehicles", 90000, "year"),), at=ist("14:00"),
                  effective=ist("12:00")),
            rider("d-c1", (("Service credit", 5000, "month"),), series="C", at=ist("13:20"),
                  effective=ist("15:00")),
            rider("d-f1", (("Standby vehicles", 80000, "month"),), series="F",
                  effective=ist("01:20", "2027-01-01")),
            rider("d-x1", (("Standby vehicles", 110000, "month"),), parent="d-draft-copy"),
        ]
        answers = self.assertAgreement(riders=riders)
        self.assertSeen(
            answers, "agreement", "riders", ["d-b1"], ["d-b4"], ["d-b4", "d-c1"]
        )

    def test_quotes_and_letters(self) -> None:
        quotes = [
            quote(),
            quote("d-q2", 2, R2_LINES, at=ist("13:00"), access_ends=ist("14:30")),
            quote("d-q3", 3, quote_lines(fleet=("Fleet", 5200000, "year")), at=ist("13:10"),
                  effective=ist("14:00")),
            quote("d-q4", 4, at=ist("13:20"), lot=support.LOT + "-B"),
            quote("d-q5", 5, at=ist("13:25"), status="draft"),
            quote("d-q6", 6, at=ist("13:30")),
            quote("d-q7", 7, at=ist("13:35")),
            quote("d-q8", 8, quote_lines(fleet=("Fleet", 390000, "month")), at=ist("15:00"),
                  effective=ist("15:10")),
        ]
        mails = [
            letter(),
            letter("m-l1b", at=ist("13:50")),
            letter("m-l2", "d-q2", at=ist("13:05")),
            letter("m-l3", "d-q3", at=ist("13:15")),
            letter("m-l3b", "d-q3", at=ist("14:20"), sender=support.email_of(ANALYST)),
            letter("m-l4", "d-q4", at=ist("13:22")),
            letter("m-l5", "d-q5", at=ist("13:27")),
            letter("m-l6", "d-q6", at=ist("13:32"), sender="offers@supplier-freight.example"),
            letter("m-l8", "d-q8", at=ist("15:20"), delivery="bounced"),
            mail("m-l8b", at=ist("15:40"), files=["d-q1", "d-q8"]),
        ]
        answers = self.assertAgreement(quotes=quotes, mails=mails)
        self.assertSeen(answers, "price", "quote", support.QUOTE, "d-q2", "d-q3", "d-q8")
        self.assertSeen(answers, "price", "letter", support.LETTER, "m-l2", "m-l3", "m-l8b")

    def test_rounding_halves(self) -> None:
        for current, increases in ((20000, (1, 5, -1, -5, 2)), (4800000, (3120, -3120, 3119))):
            contract = support.agreement_text(lines=(("Fleet", current, "year"),))
            for increase in increases:
                with self.subTest(current=current, increase=increase):
                    lines = [("Fleet", current + increase, "year")]
                    answers = self.assertAgreement(
                        minimum=10, agreement={"text": contract}, quotes=[quote(lines=lines)]
                    )
                    self.assertSeen(answers, "price", "increase", increase)

    def test_limits_at_equality(self) -> None:
        policies = [
            policy("p-loose", at=ist("09:00", "2026-12-08"), max_bps=1500, year_one_limit=12000000),
            policy("p-rate-equal", at=ist("13:00"), max_bps=625),
            policy("p-rate-under", at=ist("13:30"), max_bps=624),
            policy("p-year-equal", at=ist("14:00"), max_bps=5000, year_one_limit=5200000),
            policy("p-year-under", at=ist("14:30"), max_bps=5000, year_one_limit=5199999),
        ]
        votes = [
            signoff("v-fin", FINANCE, "cleared", ist("13:05")),
            signoff("v-vp", VP, "approved", ist("13:10")),
            signoff("v-vp-2", VP, "exception", ist("14:40")),
        ]
        answers = self.assertAgreement(policies=policies, signoffs=votes)
        self.assertSeen(answers, "approval", "over_limit", True, False)
        self.assertSeen(answers, "approval", "cleared", True, False)

    def test_signoffs_policies_and_instructions(self) -> None:
        policies = [
            policy("p-old", at=ist("10:40", "2026-12-08"), vp=OLD_VP, max_bps=1500),
            policy(max_bps=600),
            policy("p-later", at=ist("16:30"), vp=OLD_VP),
        ]
        votes = [
            signoff("v-1", FINANCE, "cleared", ist("13:10")),
            signoff("v-2", VP, "approved", ist("13:20")),
            signoff("v-3", VP, "exception", ist("13:40")),
            signoff("v-4", OLD_VP, "exception", ist("13:45")),
            signoff("v-5", FINANCE, "withdrawn", ist("14:10")),
            signoff("v-6", FINANCE, "cleared", ist("14:20")),
            signoff("v-7", VP, "hold", ist("14:40")),
            signoff("v-8", VP, "exception", ist("14:50"), quote="d-quote-0"),
            signoff("v-9", VP, "exception", utc("09:30")),
        ]
        chats = [
            chat("c-1", "Keep those buses available.", ist("13:00")),
            chat("c-2", PAUSE, ist("13:30"), writer=OLD_VP),
            chat("c-3", PAUSE, ist("13:50"), link="t-comparison"),
            chat("c-4", PAUSE, ist("14:15")),
            chat("c-5", "Done.", ist("14:25"), writer=OWNER),
            chat("c-6", "Go ahead with the capacity request.", utc("09:15")),
            chat("c-7", "pause supplier contact", ist("15:20")),
        ]
        answers = self.assertAgreement(policies=policies, signoffs=votes, chats=chats)
        self.assertSeen(answers, "approval", "paused", True, False)
        self.assertSeen(answers, "approval", "cleared", True, False)
        self.assertSeen(answers, "approval", "policy", support.POLICY, "p-later")
        self.assertSeen(answers, "next", "action", "pause_contact", "review_price", "request_hold")

    def test_handoffs_holds_and_reminders(self) -> None:
        handoffs = [
            handoff("h-1", ist("13:45"), status="proposed"),
            handoff("h-2", ist("15:50")),
            handoff("h-3", ist("16:10"), task="t-comparison", to=ANALYST),
        ]
        backup = support.email_of(BACKUP)
        mails = [
            letter(),
            hold("m-1", ist("15:27"), delivery="draft"),
            hold("m-2", ist("15:32"), delivery="bounced"),
            hold("m-3", ist("15:40"), body=f"STATUS {support.LOT} / Monday night shift"),
            hold("m-4", ist("15:43"), body=f"HOLD {support.LOT}-B / Monday night shift"),
            hold("m-5", ist("15:48"), sender=support.email_of(ANALYST)),
            hold("m-6", ist("15:49"), to="desk@supplier.example"),
            hold("m-7", ist("15:49:30"), sender=backup),
            hold("m-8", ist("15:55")),
            hold("m-9", ist("16:20"), sender=backup),
            hold("m-10", ist("16:40"), sender=support.email_of(LEAD)),
        ]
        reminders = [
            reminder("r-1", ist("12:00")),
            reminder("r-2", ist("16:30"), status="closed"),
        ]
        answers = self.assertAgreement(handoffs=handoffs, mails=mails, reminders=reminders)
        self.assertSeen(answers, "followup", "receipt", None, "m-9")
        self.assertSeen(answers, "followup", "state", "open", "overdue", "late")
        self.assertSeen(answers, "next", "reminder", "keep", "replace", "cancel", "none")

    def test_hold_at_the_edges(self) -> None:
        cases = {
            "kept at the due time": ist("15:30:00"),
            "late one second after": ist("15:30:01"),
            "last second before the cut-off": ist("16:59:59"),
            "at the cut-off": ist("17:00:00"),
            "at task creation": ist("22:00:00", "2026-12-11"),
            "before task creation": ist("21:59:59", "2026-12-11"),
        }
        for name, at in cases.items():
            with self.subTest(case=name):
                self.assertAgreement(mails=[letter(), hold("m-hold", at)])

    def test_expiry_with_and_without_a_live_reminder(self) -> None:
        answers = self.assertAgreement(
            reminders=[reminder("r-1", ist("12:00"), owner=BACKUP, due=ist("15:00"))],
            chats=[chat("c-1", PAUSE, ist("16:50"))],
        )
        self.assertSeen(answers, "next", "reminder", "replace", "cancel")
        self.assertSeen(answers, "next", "action", "request_hold", "pause_contact", "escalate")

    def test_cutoff_before_the_due_time(self) -> None:
        text = support.agreement_text(cutoff=utc("09:30"))
        answers = self.assertAgreement(agreement={"text": text}, task={"due": utc("10:00:30")})
        self.assertSeen(answers, "followup", "state", "open", "expired")

    def test_records_tied_on_one_instant(self) -> None:
        tied = {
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
            "chats": [chat("c-a", PAUSE, ist("13:00")), chat("c-b", "Go ahead.", ist("13:00"))],
            "signoffs": [
                signoff("v-a", VP, "approved", ist("13:20")),
                signoff("v-b", VP, "hold", ist("13:20")),
            ],
        }
        self.assertAgreement(**tied)
        self.assertAgreement(**{name: rows[::-1] for name, rows in tied.items()})

    def test_another_organisation_reusing_every_id(self) -> None:
        theirs = support.tables(
            task={"owner": BACKUP, "due": ist("12:00")},
            agreement={"text": support.agreement_text(desk="other-desk@supplier.example")},
            quotes=[quote(revision=9, lines=[("Fleet", 150000, "month")])],
            mails=[letter(at=ist("13:55")), hold("m-hold", ist("14:00"))],
            policies=[policy(at=ist("13:00"), max_bps=1, year_one_limit=1)],
            chats=[chat("c-pause", PAUSE, ist("13:00"))],
            handoffs=[handoff("h-1", ist("13:00"), to=VP)],
            access=[access(), access("a-revoke", "revoke", at=ist("13:00"))],
        )
        more = {
            table: [dict(row, org=OTHER_ORG) for row in rows]
            for table, rows in theirs.items()
            if table != "questions"
        }
        more["mail"].append(dict(hold("m-decoy", ist("14:05")), room="room-other"))
        more["chat"].append(dict(chat("c-decoy", PAUSE, ist("14:05")), room="room-other"))
        answers = self.assertAgreement(more=more)
        self.assertSeen(answers, "followup", "receipt", None)
        self.assertSeen(answers, "approval", "paused", False)
        self.assertSeen(answers, "followup", "owner", OWNER)


class IncompleteRecordAgreementTests(AgreementCase):
    """Records the published cases never contain: the two answerers differ here.

    Each case is a known disagreement, kept so that it is noticed the day the
    two are brought into line (the test then reports an unexpected success).
    """

    @unittest.expectedFailure  # no policy: engine fills approval with nulls, baseline returns null
    def test_room_without_a_policy(self) -> None:
        self.assertAgreement(policies=[])

    @unittest.expectedFailure  # no contract: engine still reports followup and next, baseline null
    def test_task_whose_source_is_not_a_signed_agreement(self) -> None:
        self.assertAgreement(agreement={"status": "draft"})

    @unittest.expectedFailure  # engine prices without the unreadable line, baseline withholds price
    def test_quote_with_an_unreadable_mandatory_amount(self) -> None:
        text = "Tariff letter.\nFleet | INR 4,20,000 | month\nDispatch | INR 5,000.50 | month"
        self.assertAgreement(quotes=[quote(text=text)])

    @unittest.expectedFailure  # engine counts the rider at zero, baseline withholds the agreement
    def test_rider_with_an_unreadable_amount(self) -> None:
        self.assertAgreement(riders=[rider("d-rider", text="Standby vehicles | INR 40k | month")])


if __name__ == "__main__":
    unittest.main()
