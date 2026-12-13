"""Boundary semantics of the access gate and the five decisions.

The shipped questions never land exactly on a boundary, so each case here
moves one synthetic record onto one and compares the whole answer. Start
times are inclusive; end times, revocations and the cut-off are exclusive.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict, List, Mapping, Optional

from tests import support
from tests.support import (
    ANALYST,
    BACKUP,
    FINANCE,
    LEAD,
    OLD_VP,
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

Changes = Dict[str, Dict[str, Any]]

# The reference instant and its neighbours, one second either side.
BEFORE, NOW, AFTER = ist("13:59:59"), ist("14:00:00"), ist("14:00:01")
# Past the promise (15:30) but ahead of the cut-off (17:00).
MID = ist("16:00")

NO_ANSWER: Dict[str, None] = dict.fromkeys(support.GROUPS)

OVERDUE: Changes = {"followup": {"state": "overdue"}}
EXPIRED: Changes = {
    "followup": {"state": "expired"},
    "next": {"action": "escalate", "reminder": "none", "ring": None},
}
CLEARED: Changes = {
    "approval": {"vp": "v-vp", "finance": "v-fin", "cleared": True},
    "next": {"action": "review_price"},
}


def settled(receipt: str, state: str = "kept") -> Changes:
    """Group changes once a valid reservation has reached the desk."""
    return {
        "followup": {"state": state, "receipt": receipt},
        "next": {"action": "closed", "reminder": "none", "ring": None},
    }


def merged(*parts: Mapping[str, Mapping[str, Any]]) -> Changes:
    """Combine per-group field changes; later parts win field by field."""
    combined: Changes = {}
    for part in parts:
        for group, fields in part.items():
            combined.setdefault(group, {}).update(fields)
    return combined


class RuleCase(unittest.TestCase):
    """Compares complete answers against the default answer plus stated changes."""

    maxDiff = None

    def assertAnswer(
        self,
        got: Mapping[str, Any],
        changes: Optional[Mapping[str, Mapping[str, Any]]] = None,
        **absent: None,
    ) -> None:
        """``changes`` alters fields of a group; ``group=None`` expects it null."""
        want: Dict[str, Any] = support.expected_answer(**dict(changes or {}))
        for group, value in absent.items():
            self.assertIsNone(value)
            want[group] = None
        found = copy.deepcopy(dict(got))
        if found.get("agreement"):
            # The published format leaves rider order open.
            found["agreement"]["riders"] = sorted(found["agreement"]["riders"])
        self.assertEqual(found, want)


class DefaultDatasetTests(RuleCase):
    """The builder's own answer, so every other case starts from a known point."""

    def test_default_answer(self) -> None:
        self.assertAnswer(support.answer(NOW))

    def test_answer_has_exactly_the_five_groups(self) -> None:
        self.assertEqual(tuple(support.answer(NOW)), support.GROUPS)


class AccessGateTests(RuleCase):
    """Without a current grant nothing about the task is revealed."""

    def test_no_grant_gives_five_nulls(self) -> None:
        self.assertEqual(support.answer(NOW, viewer=ANALYST), NO_ANSWER)

    def test_no_access_rows_at_all(self) -> None:
        self.assertEqual(support.answer(NOW, access=[]), NO_ANSWER)

    def test_grant_exactly_at_the_question_instant_admits(self) -> None:
        self.assertAnswer(support.answer(NOW, access=[access(at=NOW)]))

    def test_grant_one_second_after_the_question_denies(self) -> None:
        self.assertEqual(support.answer(NOW, access=[access(at=AFTER)]), NO_ANSWER)

    def test_revoke_exactly_at_the_question_instant_denies(self) -> None:
        rows = [access(), access("a-revoke", "revoke", at=NOW)]
        self.assertEqual(support.answer(NOW, access=rows), NO_ANSWER)

    def test_revoke_one_second_after_the_question_still_admits(self) -> None:
        rows = [access(), access("a-revoke", "revoke", at=AFTER)]
        self.assertAnswer(support.answer(NOW, access=rows))

    def test_grant_and_revoke_at_the_same_instant_deny(self) -> None:
        # Whichever id sorts last, the revocation wins the tie.
        for grant_id, revoke_id in (("a-1", "a-2"), ("a-2", "a-1")):
            with self.subTest(grant=grant_id, revoke=revoke_id):
                rows = [
                    access(grant_id, "grant", at=ist("13:00")),
                    access(revoke_id, "revoke", at=ist("13:00")),
                ]
                self.assertEqual(support.answer(NOW, access=rows), NO_ANSWER)

    def test_tie_is_found_across_offsets(self) -> None:
        rows = [access("a-1", "grant", at=ist("13:00")), access("a-2", "revoke", at=utc("07:30"))]
        self.assertEqual(support.answer(NOW, access=rows), NO_ANSWER)

    def test_tie_with_an_earlier_grant_still_denies(self) -> None:
        rows = [
            access(),
            access("a-1", "grant", at=ist("13:00")),
            access("a-2", "revoke", at=ist("13:00")),
        ]
        self.assertEqual(support.answer(NOW, access=rows), NO_ANSWER)

    def test_latest_entry_wins(self) -> None:
        revoked = [access(), access("a-revoke", "revoke", at=ist("13:00"))]
        self.assertEqual(support.answer(NOW, access=revoked), NO_ANSWER)
        regranted = revoked + [access("a-again", "grant", at=ist("13:30"))]
        self.assertAnswer(support.answer(NOW, access=regranted))

    def test_revocation_recorded_in_utc_is_not_in_the_future(self) -> None:
        # 08:00 UTC is 13:30 in India, before the 14:00 question.
        rows = [access(), access("a-revoke", "revoke", at=utc("08:00"))]
        self.assertEqual(support.answer(NOW, access=rows), NO_ANSWER)

    def test_an_unknown_state_is_not_a_grant(self) -> None:
        self.assertEqual(support.answer(NOW, access=[access(state="pending")]), NO_ANSWER)

    def test_grant_for_another_room_does_not_count(self) -> None:
        self.assertEqual(support.answer(NOW, access=[access(room="room-other")]), NO_ANSWER)

    def test_grant_for_another_viewer_does_not_count(self) -> None:
        self.assertEqual(support.answer(NOW, viewer=BACKUP), NO_ANSWER)

    def test_unknown_task_gives_five_nulls(self) -> None:
        engine = support.load()
        self.assertEqual(support.ask(engine, NOW, task="t-missing"), NO_ANSWER)

    def test_question_from_another_organisation_gives_five_nulls(self) -> None:
        engine = support.load()
        self.assertEqual(support.ask(engine, NOW, org=support.OTHER_ORG), NO_ANSWER)

    def test_task_not_yet_recorded_gives_five_nulls(self) -> None:
        engine = support.load()
        created = ist("22:00:00", "2026-12-11")
        self.assertEqual(support.ask(engine, ist("21:59:59", "2026-12-11")), NO_ANSWER)
        # From its own instant the task exists; the quotation does not yet.
        self.assertAnswer(support.ask(engine, created), price=None)


class VisibilityTests(RuleCase):
    """A record stamped at the question instant is visible; a second later it is not."""

    def _both_sides(self, changes: Changes, **overrides: Any) -> None:
        engine = support.load(**overrides)
        self.assertAnswer(support.ask(engine, BEFORE))
        self.assertAnswer(support.ask(engine, NOW), changes)

    def test_mail(self) -> None:
        self._both_sides(settled("m-hold"), mails=[letter(), hold("m-hold", NOW)])

    def test_mail_stamped_with_another_offset(self) -> None:
        self._both_sides(settled("m-hold"), mails=[letter(), hold("m-hold", utc("08:30"))])

    def test_policy(self) -> None:
        self._both_sides(
            {"approval": {"policy": "p-new"}}, policies=[policy(), policy("p-new", at=NOW)]
        )

    def test_signoff(self) -> None:
        self._both_sides(
            {"approval": {"finance": "v-fin"}},
            signoffs=[signoff("v-fin", FINANCE, "cleared", NOW)],
        )

    def test_chat(self) -> None:
        self._both_sides(
            {"approval": {"instruction": "c-1"}}, chats=[chat("c-1", "Keep the buses.", NOW)]
        )

    def test_handoff(self) -> None:
        self._both_sides(
            {"followup": {"owner": BACKUP, "handoff": "h-1"}}, handoffs=[handoff("h-1", NOW)]
        )

    def test_reminder(self) -> None:
        self._both_sides(
            {"next": {"reminder": "keep", "ledger": "r-1"}}, reminders=[reminder("r-1", NOW)]
        )

    def test_quotation_and_its_letter(self) -> None:
        self._both_sides(
            {"price": R2},
            quotes=[quote(), quote("d-quote-2", 2, R2_LINES, at=NOW)],
            mails=[letter(), letter("m-letter-2", "d-quote-2", at=NOW)],
        )

    def test_rider(self) -> None:
        self._both_sides(
            WITH_RIDER,
            riders=[rider("d-rider", RIDER_LINES, at=NOW, effective=ist("09:00"))],
        )


# One signed rider of 10,000 a month lifts the current charge by 120,000.
RIDER_LINES = (("Standby vehicles", 10000, "month"),)
# Any other copy of the series carries a different amount, so a wrong pick shows.
OLDER_LINES = (("Standby vehicles", 60000, "month"),)
WITH_RIDER: Changes = {
    "agreement": {"riders": ["d-rider"], "current": 4920000},
    "price": {"increase": 180000, "bps": 366},
}

# A second revision: Fleet 4,10,000 a month plus the default Dispatch and Mobilisation.
R2_LINES = quote_lines(fleet=("Fleet", 410000, "month"))
R2 = {
    "quote": "d-quote-2",
    "letter": "m-letter-2",
    "annual": 4980000,
    "increase": 180000,
    "bps": 375,
    "year_one": 5080000,
}


class RiderTests(RuleCase):
    """Per series, the latest signed copy that is recorded and in effect."""

    def test_rider_effective_exactly_now_counts(self) -> None:
        got = support.answer(NOW, riders=[rider("d-rider", RIDER_LINES, effective=NOW)])
        self.assertAnswer(got, WITH_RIDER)

    def test_rider_effective_one_second_later_does_not_count(self) -> None:
        got = support.answer(NOW, riders=[rider("d-rider", RIDER_LINES, effective=AFTER)])
        self.assertAnswer(got)

    def test_rider_effective_in_utc_spelling(self) -> None:
        # 08:30 UTC is 14:00 in India: in effect at the question, not before.
        engine = support.load(riders=[rider("d-rider", RIDER_LINES, effective=utc("08:30"))])
        self.assertAnswer(support.ask(engine, BEFORE))
        self.assertAnswer(support.ask(engine, NOW), WITH_RIDER)

    def test_rider_without_an_effective_time_is_not_in_force(self) -> None:
        got = support.answer(NOW, riders=[rider("d-rider", RIDER_LINES, effective=None)])
        self.assertAnswer(got)

    def test_draft_rider_is_ignored(self) -> None:
        got = support.answer(NOW, riders=[rider("d-rider", RIDER_LINES, status="draft")])
        self.assertAnswer(got)

    def test_rider_on_another_document_is_ignored(self) -> None:
        got = support.answer(NOW, riders=[rider("d-rider", RIDER_LINES, parent="d-draft-copy")])
        self.assertAnswer(got)

    def test_latest_signed_copy_of_a_series_replaces_the_older(self) -> None:
        riders = [
            rider("d-rider-old", OLDER_LINES, at=ist("17:40", "2026-12-10")),
            rider("d-rider", RIDER_LINES, at=ist("22:00", "2026-12-12")),
        ]
        self.assertAnswer(support.answer(NOW, riders=riders), WITH_RIDER)

    def test_recording_order_decides_not_effective_order(self) -> None:
        # The later-recorded copy took effect earlier and still replaces the other.
        riders = [
            rider("d-rider-old", OLDER_LINES,
                  at=ist("17:40", "2026-12-10"), effective=ist("09:00", "2026-12-13")),
            rider("d-rider", RIDER_LINES,
                  at=ist("22:00", "2026-12-12"), effective=ist("09:00", "2026-12-11")),
        ]
        self.assertAnswer(support.answer(NOW, riders=riders), WITH_RIDER)

    def test_newer_copy_not_yet_effective_leaves_the_older_in_force(self) -> None:
        riders = [
            rider("d-rider", RIDER_LINES, at=ist("17:40", "2026-12-10")),
            rider("d-rider-new", OLDER_LINES,
                  at=ist("22:00", "2026-12-12"), effective=AFTER),
        ]
        self.assertAnswer(support.answer(NOW, riders=riders), WITH_RIDER)

    def test_newer_copy_not_yet_recorded_leaves_the_older_in_force(self) -> None:
        riders = [
            rider("d-rider", RIDER_LINES, at=ist("17:40", "2026-12-10")),
            rider("d-rider-new", OLDER_LINES,
                  at=AFTER, effective=ist("09:00", "2026-12-11")),
        ]
        self.assertAnswer(support.answer(NOW, riders=riders), WITH_RIDER)

    def test_later_draft_copy_does_not_displace_the_signed_copy(self) -> None:
        riders = [
            rider("d-rider", RIDER_LINES, at=ist("22:00", "2026-12-12")),
            rider("d-rider-draft", (("Standby vehicles", 75000, "month"),),
                  at=ist("15:40", "2026-12-13"), status="draft"),
        ]
        self.assertAnswer(support.answer(NOW, riders=riders), WITH_RIDER)

    def test_each_series_contributes_and_credit_is_subtracted(self) -> None:
        riders = [
            rider("d-rider", RIDER_LINES),
            rider("d-credit", (("Service credit", 5000, "month"),), series="C"),
        ]
        changes = {
            "agreement": {"riders": ["d-credit", "d-rider"], "current": 4860000},
            "price": {"increase": 240000, "bps": 494},
        }
        self.assertAnswer(support.answer(NOW, riders=riders), changes)

    def test_yearly_standby_is_not_multiplied(self) -> None:
        riders = [rider("d-rider", (("Standby vehicles", 90000, "year"),))]
        changes = {
            "agreement": {"riders": ["d-rider"], "current": 4890000},
            "price": {"increase": 210000, "bps": 429},
        }
        self.assertAnswer(support.answer(NOW, riders=riders), changes)

    def test_one_off_standby_changes_nothing_but_the_rider_is_listed(self) -> None:
        riders = [rider("d-rider", (("Standby vehicles", 90000, "once"),))]
        got = support.answer(NOW, riders=riders)
        self.assertAnswer(got, {"agreement": {"riders": ["d-rider"]}})


class AgreementTextTests(RuleCase):
    """The contract's own figures and clauses."""

    def test_yearly_fleet_is_not_multiplied(self) -> None:
        text = support.agreement_text(lines=(("Fleet", 4800000, "year"),))
        self.assertAnswer(support.answer(NOW, agreement={"text": text}))

    def test_cutoff_written_in_utc_is_reported_in_india_time(self) -> None:
        text = support.agreement_text(cutoff="2026-12-14T11:30+00:00")
        engine = support.load(agreement={"text": text})
        self.assertAnswer(support.ask(engine, NOW))
        self.assertAnswer(support.ask(engine, ist("16:59:59")), OVERDUE)
        self.assertAnswer(support.ask(engine, ist("17:00:00")), EXPIRED)

    def test_title_naming_another_lot_proves_nothing(self) -> None:
        got = support.answer(NOW, agreement={"title": "Schedule ZZ-99 renewal SIGNED"})
        self.assertAnswer(got)


class QuoteEligibilityTests(RuleCase):
    """A higher revision that fails any one test leaves the price where it was."""

    def _with_second(
        self, letters: Optional[List[Dict[str, Any]]] = None, **fields: Any
    ) -> Dict[str, Any]:
        """Answer at the reference instant with a second revision described by ``fields``."""
        second = quote("d-quote-2", 2, R2_LINES, **dict({"at": ist("13:30")}, **fields))
        if letters is None:
            letters = [letter("m-letter-2", "d-quote-2", at=ist("13:35"))]
        return support.answer(NOW, quotes=[quote(), second], mails=[letter(), *letters])

    def test_highest_eligible_revision_wins(self) -> None:
        self.assertAnswer(self._with_second(), {"price": R2})

    def test_revision_number_decides_not_recording_order(self) -> None:
        got = self._with_second(
            letters=[letter("m-letter-2", "d-quote-2", at=ist("12:05"))], at=ist("12:00")
        )
        self.assertAnswer(got, {"price": R2})

    def test_access_ends_exactly_now_blocks(self) -> None:
        self.assertAnswer(self._with_second(access_ends=NOW))

    def test_access_ends_one_second_later_does_not_block(self) -> None:
        self.assertAnswer(self._with_second(access_ends=AFTER), {"price": R2})

    def test_access_ended_earlier_blocks_even_though_still_attached(self) -> None:
        self.assertAnswer(self._with_second(access_ends=ist("13:40")))

    def test_access_ends_in_utc_spelling(self) -> None:
        # 08:30 UTC is 14:00 in India, the question instant itself.
        self.assertAnswer(self._with_second(access_ends=utc("08:30")))
        self.assertAnswer(self._with_second(access_ends=utc("08:30:01")), {"price": R2})

    def test_draft_status_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(status="draft"))

    def test_wrong_typed_lot_is_ineligible(self) -> None:
        # Its title and letter text still name the right lot; the field decides.
        self.assertAnswer(self._with_second(lot=support.LOT + "-B"))

    def test_missing_typed_lot_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(lot=None))

    def test_effective_exactly_now_is_eligible(self) -> None:
        self.assertAnswer(self._with_second(effective=NOW), {"price": R2})

    def test_not_yet_effective_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(effective=AFTER))

    def test_no_effective_time_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(effective=None))

    def test_never_mailed_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(letters=[]))

    def test_attached_only_to_mail_from_another_sender_is_ineligible(self) -> None:
        for sender in (
            "offers@supplier-freight.example",
            support.SUPPLIER + ".in",
            support.email_of(ANALYST),
            None,
        ):
            with self.subTest(sender=sender):
                letters = [letter("m-letter-2", "d-quote-2", at=ist("13:35"), sender=sender)]
                self.assertAnswer(self._with_second(letters=letters))

    def test_supplier_mail_that_was_not_received_is_ineligible(self) -> None:
        for delivery in ("bounced", "draft", "delivered"):
            with self.subTest(delivery=delivery):
                letters = [letter("m-letter-2", "d-quote-2", at=ist("13:35"), delivery=delivery)]
                self.assertAnswer(self._with_second(letters=letters))

    def test_letter_recorded_after_the_question_is_ineligible(self) -> None:
        letters = [letter("m-letter-2", "d-quote-2", at=AFTER)]
        self.assertAnswer(self._with_second(letters=letters))

    def test_letter_recorded_exactly_now_is_eligible(self) -> None:
        letters = [letter("m-letter-2", "d-quote-2", at=NOW)]
        self.assertAnswer(self._with_second(letters=letters), {"price": R2})

    def test_quote_on_another_parent_is_ineligible(self) -> None:
        self.assertAnswer(self._with_second(parent="d-draft-copy"))

    def test_quote_named_only_in_the_subject_is_ineligible(self) -> None:
        letters = [mail("m-letter-2", at=ist("13:35"), subject="Renewal FINAL r2 d-quote-2")]
        self.assertAnswer(self._with_second(letters=letters))

    def test_only_quote_blocked_leaves_no_price(self) -> None:
        got = support.answer(NOW, quotes=[quote(access_ends=NOW)])
        self.assertAnswer(got, price=None)


class LetterTests(RuleCase):
    """The letter is the most recent qualifying mail for the chosen revision."""

    def test_most_recent_supplier_mail_is_cited(self) -> None:
        mails = [
            letter(),
            letter("m-letter-again", at=ist("13:10")),
            letter("m-forward", at=ist("13:20"), sender=support.email_of(ANALYST)),
            letter("m-bounced", at=ist("13:30"), delivery="bounced"),
        ]
        self.assertAnswer(support.answer(NOW, mails=mails), {"price": {"letter": "m-letter-again"}})

    def test_later_letter_counts_from_its_own_instant(self) -> None:
        engine = support.load(mails=[letter(), letter("m-letter-again", at=NOW)])
        self.assertAnswer(support.ask(engine, BEFORE))
        self.assertAnswer(support.ask(engine, NOW), {"price": {"letter": "m-letter-again"}})

    def test_letter_carrying_several_files_still_counts(self) -> None:
        mails = [mail("m-bundle", files=["d-other", support.QUOTE, "d-third"])]
        self.assertAnswer(support.answer(NOW, mails=mails), {"price": {"letter": "m-bundle"}})

    def test_older_revision_resent_later_does_not_win(self) -> None:
        quotes = [quote(), quote("d-quote-2", 2, R2_LINES, at=ist("13:00"))]
        mails = [
            letter("m-letter-2", "d-quote-2", at=ist("13:05")),
            letter(at=ist("13:45")),
        ]
        self.assertAnswer(support.answer(NOW, quotes=quotes, mails=mails), {"price": R2})


class PriceFigureTests(RuleCase):
    """Annual is Fleet plus Dispatch; year one adds Mobilisation once."""

    def _priced(self, lines: List[Any], **overrides: Any) -> Dict[str, Any]:
        return support.answer(NOW, quotes=[quote(lines=lines)], **overrides)

    def test_yearly_fleet_is_not_multiplied(self) -> None:
        lines = quote_lines(
            fleet=("Fleet", 5040000, "year"),
            dispatch=("Dispatch", 0, "month"),
            mobilisation=("Mobilisation", 0, "once"),
        )
        price = {"annual": 5040000, "increase": 240000, "bps": 500, "year_one": 5040000}
        self.assertAnswer(self._priced(lines), {"price": price})

    def test_yearly_dispatch_is_not_multiplied(self) -> None:
        lines = quote_lines(dispatch=("Dispatch", 60000, "year"))
        self.assertAnswer(self._priced(lines))

    def test_quote_without_dispatch_or_mobilisation(self) -> None:
        lines = [("Fleet", 420000, "month"), ("Optional GPS", 9500, "month")]
        price = {"annual": 5040000, "increase": 240000, "bps": 500, "year_one": 5040000}
        self.assertAnswer(self._priced(lines), {"price": price})

    def test_decrease_is_negative(self) -> None:
        lines = quote_lines(
            fleet=("Fleet", 390000, "month"),
            dispatch=("Dispatch", 0, "month"),
            mobilisation=("Mobilisation", 0, "once"),
        )
        price = {"annual": 4680000, "increase": -120000, "bps": -250, "year_one": 4680000}
        self.assertAnswer(self._priced(lines), {"price": price})


class BasisPointRoundingTests(RuleCase):
    """Nearest integer, halves away from zero, for increases and decreases."""

    def _bps(self, current: int, increase: int) -> Dict[str, Any]:
        contract = support.agreement_text(lines=(("Fleet", current, "year"),))
        lines = [("Fleet", current + increase, "year")]
        got = support.answer(NOW, agreement={"text": contract}, quotes=[quote(lines=lines)])
        self.assertEqual(got["agreement"]["current"], current)
        return got["price"]

    def test_exact_halves(self) -> None:
        # With a current charge of 20,000 each rupee is half a basis point.
        cases = {1: 1, 3: 2, 5: 3, 7: 4, -1: -1, -3: -2, -5: -3, -7: -4}
        for increase, bps in cases.items():
            with self.subTest(increase=increase):
                want = support.expected(
                    "price",
                    annual=20000 + increase,
                    increase=increase,
                    bps=bps,
                    year_one=20000 + increase,
                )
                self.assertEqual(self._bps(20000, increase), want)

    def test_whole_and_zero_rates(self) -> None:
        for increase, bps in {0: 0, 2: 1, 4: 2, -2: -1, -4: -2}.items():
            with self.subTest(increase=increase):
                self.assertEqual(self._bps(20000, increase)["bps"], bps)

    def test_either_side_of_a_half(self) -> None:
        # 4,800,000 current: 3,120 is 6.5 basis points exactly.
        cases = {3119: 6, 3120: 7, 3121: 7, -3119: -6, -3120: -7, -3121: -7}
        for increase, bps in cases.items():
            with self.subTest(increase=increase):
                want = support.expected(
                    "price",
                    annual=4800000 + increase,
                    increase=increase,
                    bps=bps,
                    year_one=4800000 + increase,
                )
                self.assertEqual(self._bps(4800000, increase), want)


class LimitTests(RuleCase):
    """A limit is exceeded only by going strictly above it."""

    def _over(self, **limits: int) -> bool:
        got = support.answer(NOW, policies=[policy(**limits)])
        self.assertAnswer(got, {"approval": {"over_limit": got["approval"]["over_limit"]}})
        return got["approval"]["over_limit"]

    def test_rate_equal_to_the_limit_is_not_over(self) -> None:
        # The default increase is exactly 625 basis points.
        self.assertFalse(self._over(max_bps=625))

    def test_rate_one_point_above_the_limit_is_over(self) -> None:
        self.assertTrue(self._over(max_bps=624))

    def test_year_one_equal_to_the_limit_is_not_over(self) -> None:
        self.assertFalse(self._over(year_one_limit=5200000))

    def test_year_one_one_rupee_above_the_limit_is_over(self) -> None:
        self.assertTrue(self._over(year_one_limit=5199999))

    def test_either_limit_alone_is_enough(self) -> None:
        self.assertTrue(self._over(max_bps=100000, year_one_limit=5199999))
        self.assertTrue(self._over(max_bps=624, year_one_limit=10**12))
        self.assertFalse(self._over(max_bps=625, year_one_limit=5200000))

    def test_the_exact_rate_is_compared_not_the_rounded_one(self) -> None:
        # 300,192 on 4,800,000 is 625.4 points: rounds to 625 yet exceeds 625.
        above = quote_lines(fleet=("Fleet", 5040192, "year"))
        got = support.answer(NOW, quotes=[quote(lines=above)], policies=[policy(max_bps=625)])
        price = {"annual": 5100192, "increase": 300192, "bps": 625, "year_one": 5200192}
        self.assertAnswer(got, {"price": price, "approval": {"over_limit": True}})
        # 299,808 is 624.6 points: rounds to 625 yet stays within 625.
        below = quote_lines(fleet=("Fleet", 5039808, "year"))
        got = support.answer(NOW, quotes=[quote(lines=below)], policies=[policy(max_bps=625)])
        price = {"annual": 5099808, "increase": 299808, "bps": 625, "year_one": 5199808}
        self.assertAnswer(got, {"price": price})

    def test_a_decrease_is_never_over_the_rate_limit(self) -> None:
        lines = quote_lines(fleet=("Fleet", 390000, "month"))
        got = support.answer(NOW, quotes=[quote(lines=lines)], policies=[policy(max_bps=0)])
        price = {"annual": 4740000, "increase": -60000, "bps": -125, "year_one": 4840000}
        self.assertAnswer(got, {"price": price})


FIN_OK = signoff("v-fin", FINANCE, "cleared", ist("13:10"))
VP_OK = signoff("v-vp", VP, "approved", ist("13:20"))
OVER = policy(max_bps=600)


class SignoffTests(RuleCase):
    """Each officer's latest decision on the exact quote, whatever it says."""

    def _votes(self, *votes: Dict[str, Any], **overrides: Any) -> Dict[str, Any]:
        return support.answer(NOW, signoffs=list(votes), **overrides)

    def test_both_valid_votes_clear_the_price(self) -> None:
        self.assertAnswer(self._votes(FIN_OK, VP_OK), CLEARED)

    def test_finance_alone_does_not_clear(self) -> None:
        self.assertAnswer(self._votes(FIN_OK), {"approval": {"finance": "v-fin"}})

    def test_vp_alone_does_not_clear(self) -> None:
        self.assertAnswer(self._votes(VP_OK), {"approval": {"vp": "v-vp"}})

    def test_finance_must_say_cleared(self) -> None:
        for decision in ("approved", "exception", "hold", "withdrawn", "Cleared"):
            with self.subTest(decision=decision):
                finance = signoff("v-fin", FINANCE, decision, ist("13:10"))
                self.assertAnswer(
                    self._votes(finance, VP_OK), {"approval": {"vp": "v-vp", "finance": "v-fin"}}
                )

    def test_within_limits_the_vp_may_approve_or_grant_an_exception(self) -> None:
        for decision in ("approved", "exception"):
            with self.subTest(decision=decision):
                vp = signoff("v-vp", VP, decision, ist("13:20"))
                self.assertAnswer(self._votes(FIN_OK, vp), CLEARED)

    def test_vp_hold_or_withdrawal_does_not_clear(self) -> None:
        for decision in ("hold", "withdrawn", "cleared"):
            with self.subTest(decision=decision):
                vp = signoff("v-vp", VP, decision, ist("13:20"))
                self.assertAnswer(
                    self._votes(FIN_OK, vp), {"approval": {"vp": "v-vp", "finance": "v-fin"}}
                )

    def test_over_a_limit_plain_approval_is_not_enough(self) -> None:
        got = self._votes(FIN_OK, VP_OK, policies=[OVER])
        self.assertAnswer(
            got, {"approval": {"vp": "v-vp", "finance": "v-fin", "over_limit": True}}
        )

    def test_over_a_limit_the_vp_must_say_exception(self) -> None:
        vp = signoff("v-vp", VP, "exception", ist("13:20"))
        got = self._votes(FIN_OK, vp, policies=[OVER])
        self.assertAnswer(got, merged(CLEARED, {"approval": {"over_limit": True}}))

    def test_over_the_year_one_limit_the_vp_must_say_exception(self) -> None:
        tight = policy(year_one_limit=5199999)
        self.assertAnswer(
            self._votes(FIN_OK, VP_OK, policies=[tight]),
            {"approval": {"vp": "v-vp", "finance": "v-fin", "over_limit": True}},
        )
        vp = signoff("v-vp", VP, "exception", ist("13:20"))
        self.assertAnswer(
            self._votes(FIN_OK, vp, policies=[tight]),
            merged(CLEARED, {"approval": {"over_limit": True}}),
        )

    def test_latest_signoff_per_officer_wins_including_a_withdrawal(self) -> None:
        withdrawn = signoff("v-fin-2", FINANCE, "withdrawn", ist("13:40"))
        self.assertAnswer(
            self._votes(FIN_OK, VP_OK, withdrawn),
            {"approval": {"vp": "v-vp", "finance": "v-fin-2"}},
        )

    def test_latest_signoff_per_officer_wins_including_a_hold(self) -> None:
        held = signoff("v-vp-2", VP, "hold", ist("13:45"))
        self.assertAnswer(
            self._votes(FIN_OK, VP_OK, held),
            {"approval": {"vp": "v-vp-2", "finance": "v-fin"}},
        )

    def test_a_later_approval_replaces_an_earlier_hold(self) -> None:
        held = signoff("v-vp-0", VP, "hold", ist("13:00"))
        self.assertAnswer(self._votes(held, FIN_OK, VP_OK), CLEARED)

    def test_later_vote_counts_from_its_own_instant(self) -> None:
        held = signoff("v-vp-2", VP, "hold", NOW)
        engine = support.load(signoffs=[FIN_OK, VP_OK, held])
        self.assertAnswer(support.ask(engine, BEFORE), CLEARED)
        self.assertAnswer(
            support.ask(engine, NOW), {"approval": {"vp": "v-vp-2", "finance": "v-fin"}}
        )

    def test_signoffs_for_an_older_quote_are_ignored(self) -> None:
        got = self._votes(
            FIN_OK,
            VP_OK,
            quotes=[quote(), quote("d-quote-2", 2, R2_LINES, at=ist("13:30"))],
            mails=[letter(), letter("m-letter-2", "d-quote-2", at=ist("13:35"))],
        )
        self.assertAnswer(got, {"price": R2})

    def test_a_vote_on_another_quote_does_not_replace_the_vote_on_this_one(self) -> None:
        elsewhere = signoff("v-vp-2", VP, "hold", ist("13:45"), quote="d-quote-0")
        self.assertAnswer(self._votes(FIN_OK, VP_OK, elsewhere), CLEARED)

    def test_signoff_by_someone_the_policy_does_not_name_is_ignored(self) -> None:
        stranger = signoff("v-old", OLD_VP, "exception", ist("13:20"))
        self.assertAnswer(self._votes(FIN_OK, stranger), {"approval": {"finance": "v-fin"}})

    def test_officers_cannot_vote_in_each_others_place(self) -> None:
        finance_as_vp = signoff("v-1", FINANCE, "approved", ist("13:20"))
        vp_as_finance = signoff("v-2", VP, "cleared", ist("13:10"))
        self.assertAnswer(
            self._votes(finance_as_vp, vp_as_finance),
            {"approval": {"vp": "v-2", "finance": "v-1"}},
        )

    def test_signoffs_are_reported_only_with_a_price(self) -> None:
        got = self._votes(FIN_OK, VP_OK, quotes=[quote(status="draft")])
        self.assertAnswer(got, price=None)


class PolicyTests(RuleCase):
    """The latest recorded room policy names the limits and the officers."""

    OLD = policy("p-old", at=ist("10:40", "2026-12-08"), vp=OLD_VP, max_bps=1500,
                 year_one_limit=12000000)

    def test_latest_policy_wins(self) -> None:
        self.assertAnswer(support.answer(NOW, policies=[self.OLD, policy()]))
        self.assertAnswer(support.answer(NOW, policies=[policy(), self.OLD]))

    def test_future_policy_is_ignored(self) -> None:
        # 12:50 UTC is 18:20 in India, after the question.
        later = policy("p-later", at=utc("12:50"), vp=OLD_VP, max_bps=100)
        self.assertAnswer(support.answer(NOW, policies=[policy(), later]))

    def test_new_policy_brings_its_own_officers_and_limits(self) -> None:
        newer = policy("p-new", at=ist("13:50"), vp=OLD_VP, max_bps=600)
        votes = [FIN_OK, VP_OK, signoff("v-old", OLD_VP, "exception", ist("13:55"))]
        got = support.answer(NOW, policies=[policy(), newer], signoffs=votes)
        changes = {
            "approval": {
                "policy": "p-new", "vp": "v-old", "finance": "v-fin",
                "over_limit": True, "cleared": True,
            },
            "next": {"action": "review_price"},
        }
        self.assertAnswer(got, changes)

    def test_without_a_policy_nothing_is_cleared_or_paused(self) -> None:
        got = support.answer(
            NOW,
            policies=[],
            signoffs=[FIN_OK, VP_OK],
            chats=[chat("c-1", "Pause supplier contact.", ist("13:00"))],
        )
        self.assertAnswer(got, {"approval": {"policy": None}})


PAUSE = "Pause supplier contact until Finance replies."
PAUSED: Changes = {
    "approval": {"instruction": "c-pause", "paused": True},
    "next": {"action": "pause_contact"},
}


class InstructionTests(RuleCase):
    """Only the current policy VP's latest chat on this task instructs."""

    def _chats(self, *chats: Dict[str, Any], **overrides: Any) -> Dict[str, Any]:
        return support.answer(NOW, chats=list(chats), **overrides)

    def test_vp_chat_on_the_task_is_the_instruction(self) -> None:
        got = self._chats(chat("c-1", "Keep those buses available.", ist("13:00")))
        self.assertAnswer(got, {"approval": {"instruction": "c-1"}})

    def test_pause_prefix_pauses_contact(self) -> None:
        self.assertAnswer(self._chats(chat("c-pause", PAUSE, ist("13:00"))), PAUSED)
        exact = chat("c-pause", "Pause supplier contact", ist("13:00"))
        self.assertAnswer(self._chats(exact), PAUSED)

    def test_text_must_begin_with_the_exact_prefix(self) -> None:
        for text in (
            "pause supplier contact for now.",
            "PAUSE SUPPLIER CONTACT",
            " Pause supplier contact",
            "Please pause supplier contact.",
            "Re: Pause supplier contact",
            "Pause supplier",
            "Pause  supplier contact",
            "",
        ):
            with self.subTest(text=text):
                got = self._chats(chat("c-1", text, ist("13:00")))
                self.assertAnswer(got, {"approval": {"instruction": "c-1"}})

    def test_pause_from_someone_other_than_the_policy_vp_is_ignored(self) -> None:
        for writer in (OLD_VP, FINANCE, LEAD, OWNER):
            with self.subTest(writer=writer):
                self.assertAnswer(self._chats(chat("c-pause", PAUSE, ist("13:00"), writer=writer)))

    def test_pause_linked_elsewhere_is_ignored(self) -> None:
        for link in ("t-comparison", support.AGREEMENT, support.QUOTE, None):
            with self.subTest(link=link):
                self.assertAnswer(self._chats(chat("c-pause", PAUSE, ist("13:00"), link=link)))

    def test_later_instruction_from_the_same_vp_lifts_the_pause(self) -> None:
        got = self._chats(
            chat("c-pause", PAUSE, ist("13:00")),
            chat("c-go", "Go ahead with the capacity request.", ist("13:30")),
        )
        self.assertAnswer(got, {"approval": {"instruction": "c-go"}})

    def test_pause_after_an_instruction_pauses(self) -> None:
        got = self._chats(
            chat("c-go", "Go ahead with the capacity request.", ist("13:00")),
            chat("c-pause", PAUSE, ist("13:30")),
        )
        self.assertAnswer(got, PAUSED)

    def test_pause_lifts_from_the_instant_of_the_later_instruction(self) -> None:
        engine = support.load(
            chats=[chat("c-pause", PAUSE, ist("13:00")), chat("c-go", "Go ahead.", NOW)]
        )
        self.assertAnswer(support.ask(engine, BEFORE), PAUSED)
        self.assertAnswer(support.ask(engine, NOW), {"approval": {"instruction": "c-go"}})

    def test_later_chat_from_others_or_elsewhere_does_not_lift_the_pause(self) -> None:
        got = self._chats(
            chat("c-pause", PAUSE, ist("13:00")),
            chat("c-other-vp", "Go ahead.", ist("13:20"), writer=OLD_VP),
            chat("c-other-task", "Go ahead.", ist("13:30"), link="t-comparison"),
            chat("c-owner", "Done.", ist("13:40"), writer=OWNER),
        )
        self.assertAnswer(got, PAUSED)

    def test_chat_cannot_approve_a_price(self) -> None:
        got = self._chats(chat("c-1", "Approved. Please go ahead.", ist("13:00")),
                          signoffs=[FIN_OK])
        self.assertAnswer(got, {"approval": {"instruction": "c-1", "finance": "v-fin"}})

    def test_pause_does_not_undo_cleared_but_takes_precedence(self) -> None:
        got = self._chats(chat("c-pause", PAUSE, ist("13:00")), signoffs=[FIN_OK, VP_OK])
        self.assertAnswer(got, merged(CLEARED, PAUSED))

    def test_pause_by_a_vp_the_new_policy_no_longer_names_lapses(self) -> None:
        newer = policy("p-new", at=ist("13:30"), vp=OLD_VP)
        got = self._chats(chat("c-pause", PAUSE, ist("13:00")), policies=[policy(), newer])
        self.assertAnswer(got, {"approval": {"policy": "p-new"}})


class OwnerTests(RuleCase):
    """The task owner stays responsible until a handoff is accepted."""

    def test_proposal_changes_nothing(self) -> None:
        got = support.answer(NOW, handoffs=[handoff("h-1", ist("13:00"), status="proposed")])
        self.assertAnswer(got)

    def test_other_statuses_change_nothing(self) -> None:
        for status in ("declined", "withdrawn", "Accepted"):
            with self.subTest(status=status):
                got = support.answer(NOW, handoffs=[handoff("h-1", ist("13:00"), status=status)])
                self.assertAnswer(got)

    def test_accepted_handoff_changes_owner_from_its_instant(self) -> None:
        engine = support.load(handoffs=[handoff("h-1", NOW)])
        self.assertAnswer(support.ask(engine, BEFORE))
        moved = {"followup": {"owner": BACKUP, "handoff": "h-1"}}
        self.assertAnswer(support.ask(engine, NOW), moved)

    def test_handoff_recorded_in_utc(self) -> None:
        # 10:50 UTC is 16:20 in India.
        engine = support.load(handoffs=[handoff("h-1", utc("10:50"))])
        self.assertAnswer(support.ask(engine, ist("16:19:59")), OVERDUE)
        self.assertAnswer(
            support.ask(engine, ist("16:20")),
            merged(OVERDUE, {"followup": {"owner": BACKUP, "handoff": "h-1"}}),
        )

    def test_latest_accepted_handoff_wins(self) -> None:
        rows = [
            handoff("h-2", ist("13:30"), to=ANALYST),
            handoff("h-1", ist("13:00")),
            handoff("h-3", ist("13:45"), to=LEAD, status="proposed"),
        ]
        got = support.answer(NOW, handoffs=rows)
        self.assertAnswer(got, {"followup": {"owner": ANALYST, "handoff": "h-2"}})

    def test_handoff_of_another_task_is_ignored(self) -> None:
        got = support.answer(NOW, handoffs=[handoff("h-1", ist("13:00"), task="t-comparison")])
        self.assertAnswer(got)


def with_hold(at: str, question_at: str = MID, **fields: Any) -> Dict[str, Any]:
    """Answer at ``question_at`` with one reservation mail added to the default data."""
    overrides = {
        name: fields.pop(name) for name in ("handoffs", "task", "agreement") if name in fields
    }
    return support.answer(question_at, mails=[letter(), hold("m-hold", at, **fields)], **overrides)


class HoldValidityTests(RuleCase):
    """What does, and does not, count as a reservation reaching the desk."""

    def test_valid_hold_is_the_receipt(self) -> None:
        self.assertAnswer(with_hold(NOW), settled("m-hold"))

    def test_hold_stamped_in_utc(self) -> None:
        self.assertAnswer(with_hold(utc("08:30")), settled("m-hold"))

    def test_wrong_desk(self) -> None:
        for address in (
            "desk@supplier.example",
            support.SUPPLIER,
            support.DESK + ".in",
            None,
        ):
            with self.subTest(to=address):
                self.assertAnswer(with_hold(NOW, to=address), OVERDUE)

    def test_not_delivered(self) -> None:
        for delivery in ("bounced", "draft", "received", "queued"):
            with self.subTest(delivery=delivery):
                self.assertAnswer(with_hold(NOW, delivery=delivery), OVERDUE)

    def test_wrong_lot(self) -> None:
        for lot in (support.LOT + "-B", support.LOT[:-1], support.LOT + "1", support.LOT.lower()):
            with self.subTest(lot=lot):
                self.assertAnswer(with_hold(NOW, body=f"HOLD {lot} / Monday night shift"), OVERDUE)

    def test_body_not_starting_with_the_exact_prefix(self) -> None:
        lot = support.LOT
        for body in (
            f"STATUS {lot} / Monday night shift",
            f"Hold {lot} / Monday night shift",
            f"hold {lot} / Monday night shift",
            f" HOLD {lot} / Monday night shift",
            f"\nHOLD {lot} / Monday night shift",
            f"Re: HOLD {lot} / Monday night shift",
            f"> HOLD {lot} / Monday night shift",
            f"HOLD  {lot} / Monday night shift",
            f"HOLD {lot}/ Monday night shift",
            f"HOLD {lot} /Monday night shift",
            f"HOLD {lot} - Monday night shift",
            f"HOLD {lot} /",
            f"HOLD {lot}",
            f"HOLD\t{lot} / Monday night shift",
            f"Please HOLD {lot} / for Monday",
            "",
            None,
        ):
            with self.subTest(body=body):
                self.assertAnswer(with_hold(NOW, body=body), OVERDUE)

    def test_prefix_in_the_subject_alone_proves_nothing(self) -> None:
        got = with_hold(NOW, subject=f"HOLD {support.LOT} / Monday", body="See subject.")
        self.assertAnswer(got, OVERDUE)

    def test_prefix_alone_is_enough(self) -> None:
        self.assertAnswer(with_hold(NOW, body=f"HOLD {support.LOT} / "), settled("m-hold"))

    def test_sender_neither_owner_at_that_time_nor_lead(self) -> None:
        for sender in (
            support.email_of(ANALYST),
            support.email_of(BACKUP),
            support.email_of(VP),
            support.SUPPLIER,
            "s-owner@elsewhere.example",
            None,
        ):
            with self.subTest(sender=sender):
                self.assertAnswer(with_hold(NOW, sender=sender), OVERDUE)

    def test_lead_may_reserve(self) -> None:
        self.assertAnswer(with_hold(NOW, sender=support.email_of(LEAD)), settled("m-hold"))

    def test_proposed_new_owner_may_not_reserve_yet(self) -> None:
        got = with_hold(
            NOW,
            sender=support.email_of(BACKUP),
            handoffs=[handoff("h-1", ist("13:00"), status="proposed")],
        )
        self.assertAnswer(got, OVERDUE)

    def test_new_owner_may_reserve_from_the_instant_of_acceptance(self) -> None:
        backup = support.email_of(BACKUP)
        moved = {"followup": {"owner": BACKUP, "handoff": "h-1"}}
        early = with_hold(BEFORE, sender=backup, handoffs=[handoff("h-1", NOW)])
        self.assertAnswer(early, merged(OVERDUE, moved))
        on_time = with_hold(NOW, sender=backup, handoffs=[handoff("h-1", NOW)])
        self.assertAnswer(on_time, merged(settled("m-hold"), moved))

    def test_former_owner_may_not_reserve_after_the_handoff(self) -> None:
        moved = {"followup": {"owner": BACKUP, "handoff": "h-1"}}
        got = with_hold(NOW, handoffs=[handoff("h-1", NOW)])
        self.assertAnswer(got, merged(OVERDUE, moved))

    def test_owner_is_reported_as_of_the_question_even_when_another_delivered(self) -> None:
        # The original owner reserved at 14:00; the task changed hands at 14:30.
        got = with_hold(NOW, handoffs=[handoff("h-1", ist("14:30"))])
        self.assertAnswer(
            got, merged(settled("m-hold"), {"followup": {"owner": BACKUP, "handoff": "h-1"}})
        )

    def test_before_task_creation_does_not_count(self) -> None:
        got = with_hold(ist("21:59:59", "2026-12-11"))
        self.assertAnswer(got, OVERDUE)

    def test_exactly_at_task_creation_counts(self) -> None:
        got = with_hold(ist("22:00:00", "2026-12-11"))
        self.assertAnswer(got, settled("m-hold"))

    def test_exactly_at_the_cutoff_does_not_count(self) -> None:
        for asked in (ist("17:00:00"), ist("17:30")):
            with self.subTest(asked=asked):
                self.assertAnswer(with_hold(ist("17:00:00"), asked), EXPIRED)

    def test_one_second_before_the_cutoff_counts(self) -> None:
        for asked in (ist("16:59:59"), ist("17:00:00"), ist("17:30")):
            with self.subTest(asked=asked):
                self.assertAnswer(with_hold(ist("16:59:59"), asked), settled("m-hold", "late"))

    def test_cutoff_compared_across_offsets(self) -> None:
        # 11:30 UTC is the 17:00 cut-off itself; 11:29:59 UTC is just inside.
        self.assertAnswer(with_hold(utc("11:30"), ist("17:30")), EXPIRED)
        self.assertAnswer(with_hold(utc("11:29:59"), ist("17:30")), settled("m-hold", "late"))

    def test_after_the_cutoff_does_not_count(self) -> None:
        self.assertAnswer(with_hold(ist("17:05"), ist("17:30")), EXPIRED)

    def test_hold_not_yet_sent_at_the_question(self) -> None:
        self.assertAnswer(with_hold(ist("16:30"), MID), OVERDUE)


class ReceiptTests(RuleCase):
    """The first qualifying delivery is the receipt, and it stays the receipt."""

    def test_first_qualifying_delivery_is_the_receipt(self) -> None:
        mails = [
            letter(),
            hold("m-third", ist("14:20")),
            hold("m-bounced", ist("13:40"), delivery="bounced"),
            hold("m-wrong-desk", ist("13:50"), to="desk@supplier.example"),
            hold("m-first", ist("14:00")),
            hold("m-second", ist("14:10"), sender=support.email_of(LEAD)),
        ]
        self.assertAnswer(support.answer(MID, mails=mails), settled("m-first"))

    def test_later_valid_hold_does_not_move_a_late_receipt(self) -> None:
        mails = [letter(), hold("m-late", ist("15:40")), hold("m-later", ist("15:50"))]
        self.assertAnswer(support.answer(MID, mails=mails), settled("m-late", "late"))

    def test_receipt_at_the_due_time_exactly_is_kept(self) -> None:
        self.assertAnswer(with_hold(ist("15:30:00")), settled("m-hold"))
        self.assertAnswer(with_hold(utc("10:00:00")), settled("m-hold"))

    def test_receipt_one_second_after_the_due_time_is_late(self) -> None:
        self.assertAnswer(with_hold(ist("15:30:01")), settled("m-hold", "late"))

    def test_receipt_stands_after_the_cutoff(self) -> None:
        self.assertAnswer(with_hold(ist("16:00"), ist("18:00")), settled("m-hold", "late"))
        self.assertAnswer(with_hold(ist("14:00"), ist("18:00")), settled("m-hold"))


class StateTests(RuleCase):
    """Without a receipt: open through the due time, overdue, then expired."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = support.load()

    def test_open_exactly_at_the_due_time(self) -> None:
        self.assertAnswer(support.ask(self.engine, ist("15:30:00")))

    def test_overdue_one_second_after_the_due_time(self) -> None:
        self.assertAnswer(support.ask(self.engine, ist("15:30:01")), OVERDUE)

    def test_overdue_one_second_before_the_cutoff(self) -> None:
        self.assertAnswer(support.ask(self.engine, ist("16:59:59")), OVERDUE)

    def test_expired_exactly_at_the_cutoff(self) -> None:
        self.assertAnswer(support.ask(self.engine, ist("17:00:00")), EXPIRED)

    def test_expired_after_the_cutoff(self) -> None:
        self.assertAnswer(support.ask(self.engine, ist("23:00")), EXPIRED)

    def test_question_asked_in_utc(self) -> None:
        self.assertAnswer(support.ask(self.engine, utc("10:00:00")))
        self.assertAnswer(support.ask(self.engine, utc("10:00:01")), OVERDUE)
        self.assertAnswer(support.ask(self.engine, utc("11:30:00")), EXPIRED)

    def test_due_time_written_in_utc_is_reported_in_india_time(self) -> None:
        engine = support.load(task={"due": utc("10:00")})
        self.assertAnswer(support.ask(engine, ist("15:30:00")))
        self.assertAnswer(support.ask(engine, ist("15:30:01")), OVERDUE)

    def test_cutoff_at_or_before_the_due_time_takes_precedence(self) -> None:
        text = support.agreement_text(cutoff=ist("15:00"))
        engine = support.load(agreement={"text": text})
        early: Changes = {"agreement": {"cutoff": ist("15:00")}}
        self.assertAnswer(support.ask(engine, ist("14:59:59")), early)
        self.assertAnswer(support.ask(engine, ist("15:00:00")), merged(early, EXPIRED))


PAUSE_CHAT = chat("c-pause", PAUSE, ist("13:00"))


class ActionPrecedenceTests(RuleCase):
    """The first applicable action in the published order."""

    def test_receipt_beats_everything(self) -> None:
        got = support.answer(
            ist("17:30"),
            mails=[letter(), hold("m-hold", NOW)],
            chats=[PAUSE_CHAT],
            signoffs=[FIN_OK, VP_OK],
        )
        want = merged(CLEARED, PAUSED, settled("m-hold"))
        self.assertAnswer(got, want)

    def test_expiry_beats_pause_and_cleared_price(self) -> None:
        got = support.answer(ist("17:00:00"), chats=[PAUSE_CHAT], signoffs=[FIN_OK, VP_OK])
        self.assertAnswer(got, merged(CLEARED, PAUSED, EXPIRED))

    def test_pause_beats_cleared_price(self) -> None:
        got = support.answer(ist("16:59:59"), chats=[PAUSE_CHAT], signoffs=[FIN_OK, VP_OK])
        self.assertAnswer(got, merged(CLEARED, PAUSED, OVERDUE))

    def test_cleared_price_is_reviewed_while_the_reservation_is_open(self) -> None:
        got = support.answer(MID, signoffs=[FIN_OK, VP_OK])
        self.assertAnswer(got, merged(CLEARED, OVERDUE))

    def test_everything_else_requests_a_hold(self) -> None:
        self.assertAnswer(support.answer(MID, signoffs=[FIN_OK]),
                          merged(OVERDUE, {"approval": {"finance": "v-fin"}}))


class ReminderTests(RuleCase):
    """One reminder per task: create, keep, replace, cancel or none."""

    LIVE = reminder("r-1", ist("12:00"))

    def test_create_when_the_ledger_is_empty(self) -> None:
        self.assertAnswer(support.answer(NOW))

    def test_keep_when_owner_and_time_match(self) -> None:
        got = support.answer(NOW, reminders=[self.LIVE])
        self.assertAnswer(got, {"next": {"reminder": "keep", "ledger": "r-1"}})

    def test_keep_compares_instants_not_spellings(self) -> None:
        got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), due=utc("09:45"))])
        self.assertAnswer(got, {"next": {"reminder": "keep", "ledger": "r-1"}})

    def test_replace_when_the_owner_differs(self) -> None:
        got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), owner=BACKUP)])
        self.assertAnswer(got, {"next": {"reminder": "replace", "ledger": "r-1"}})

    def test_replace_after_an_accepted_handoff(self) -> None:
        engine = support.load(reminders=[self.LIVE], handoffs=[handoff("h-1", NOW)])
        self.assertAnswer(
            support.ask(engine, BEFORE), {"next": {"reminder": "keep", "ledger": "r-1"}}
        )
        self.assertAnswer(
            support.ask(engine, NOW),
            {
                "followup": {"owner": BACKUP, "handoff": "h-1"},
                "next": {"reminder": "replace", "ledger": "r-1"},
            },
        )

    def test_replace_when_the_time_differs(self) -> None:
        for due in (ist("15:00"), ist("15:15:01"), ist("15:14:59"), ist("15:30")):
            with self.subTest(due=due):
                got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), due=due)])
                self.assertAnswer(got, {"next": {"reminder": "replace", "ledger": "r-1"}})

    def test_create_when_the_latest_row_is_closed(self) -> None:
        got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), status="closed")])
        self.assertAnswer(got, {"next": {"ledger": "r-1"}})

    def test_only_an_open_row_is_live(self) -> None:
        for status in ("cancelled", "done", "Open"):
            with self.subTest(status=status):
                got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), status=status)])
                self.assertAnswer(got, {"next": {"ledger": "r-1"}})

    def test_ledger_is_the_latest_row_even_when_closed(self) -> None:
        rows = [reminder("r-2", ist("13:00"), status="closed"), self.LIVE]
        self.assertAnswer(support.answer(NOW, reminders=rows), {"next": {"ledger": "r-2"}})

    def test_reopened_reminder_is_live_again(self) -> None:
        rows = [reminder("r-0", ist("11:00"), status="closed"), self.LIVE]
        got = support.answer(NOW, reminders=rows)
        self.assertAnswer(got, {"next": {"reminder": "keep", "ledger": "r-1"}})

    def test_reminder_rows_of_another_task_are_ignored(self) -> None:
        got = support.answer(NOW, reminders=[reminder("r-1", ist("12:00"), task="t-comparison")])
        self.assertAnswer(got)

    def test_reminder_recorded_after_the_question_is_ignored(self) -> None:
        self.assertAnswer(support.answer(NOW, reminders=[reminder("r-1", AFTER)]))

    def test_cancel_a_live_reminder_after_a_receipt(self) -> None:
        got = support.answer(MID, reminders=[self.LIVE], mails=[letter(), hold("m-hold", NOW)])
        self.assertAnswer(
            got, merged(settled("m-hold"), {"next": {"reminder": "cancel", "ledger": "r-1"}})
        )

    def test_cancel_a_live_reminder_after_expiry(self) -> None:
        got = support.answer(ist("17:00:00"), reminders=[self.LIVE])
        self.assertAnswer(got, merged(EXPIRED, {"next": {"reminder": "cancel", "ledger": "r-1"}}))

    def test_cancel_ignores_owner_and_time(self) -> None:
        stale = reminder("r-1", ist("12:00"), owner=BACKUP, due=ist("09:00"))
        got = support.answer(ist("17:00:00"), reminders=[stale])
        self.assertAnswer(got, merged(EXPIRED, {"next": {"reminder": "cancel", "ledger": "r-1"}}))

    def test_none_after_a_receipt_without_a_live_reminder(self) -> None:
        got = support.answer(MID, mails=[letter(), hold("m-hold", NOW)])
        self.assertAnswer(got, settled("m-hold"))

    def test_none_after_a_receipt_with_only_a_closed_row(self) -> None:
        closed = reminder("r-1", ist("12:00"), status="closed")
        got = support.answer(MID, reminders=[closed], mails=[letter(), hold("m-hold", NOW)])
        self.assertAnswer(got, merged(settled("m-hold"), {"next": {"ledger": "r-1"}}))

    def test_none_after_expiry_with_only_a_closed_row(self) -> None:
        closed = reminder("r-1", ist("12:00"), status="closed")
        got = support.answer(ist("17:00:00"), reminders=[closed])
        self.assertAnswer(got, merged(EXPIRED, {"next": {"ledger": "r-1"}}))


class RingTests(RuleCase):
    """The reminder rings fifteen minutes before the promise, even in hindsight."""

    def test_ring_is_kept_when_already_past(self) -> None:
        engine = support.load()
        for asked in (ist("15:14:59"), ist("15:15:00"), ist("15:15:01"), ist("15:30:00")):
            with self.subTest(asked=asked):
                self.assertAnswer(support.ask(engine, asked))
        self.assertAnswer(support.ask(engine, MID), OVERDUE)
        self.assertAnswer(support.ask(engine, ist("16:59:59")), OVERDUE)

    def test_overdue_reminder_is_kept_not_moved(self) -> None:
        got = support.answer(MID, reminders=[reminder("r-1", ist("12:00"))])
        self.assertAnswer(got, merged(OVERDUE, {"next": {"reminder": "keep", "ledger": "r-1"}}))

    def test_ring_follows_the_promise(self) -> None:
        got = support.answer(NOW, task={"due": ist("15:10")})
        self.assertAnswer(got, {"followup": {"due": ist("15:10")}, "next": {"ring": ist("14:55")}})

    def test_ring_can_fall_on_the_previous_day(self) -> None:
        got = support.answer(NOW, task={"due": ist("00:10", "2026-12-15")})
        self.assertAnswer(
            got,
            {
                "followup": {"due": ist("00:10", "2026-12-15")},
                "next": {"ring": ist("23:55")},
            },
        )

    def test_ring_from_a_due_time_written_in_utc(self) -> None:
        live = [reminder("r-1", ist("12:00"))]
        got = support.answer(NOW, task={"due": utc("10:00")}, reminders=live)
        self.assertAnswer(got, {"next": {"reminder": "keep", "ledger": "r-1"}})

    def test_ring_drops_seconds_like_every_reported_time(self) -> None:
        got = support.answer(NOW, task={"due": ist("15:30:40")})
        self.assertAnswer(got)


class IncompleteRecordTests(RuleCase):
    """Where the records are incomplete the engine declines instead of guessing."""

    PERFECT_HOLD = [letter(), hold("m-hold", NOW)]

    def _unreadable(self, asked: str, **agreement: Any) -> Dict[str, Any]:
        return support.answer(asked, agreement=agreement, mails=self.PERFECT_HOLD)

    def test_draft_source_yields_no_agreement_price_or_receipt(self) -> None:
        self.assertAnswer(self._unreadable(NOW, status="draft"), agreement=None, price=None)

    def test_without_a_contract_nothing_expires(self) -> None:
        got = self._unreadable(ist("18:00"), status="draft")
        self.assertAnswer(got, OVERDUE, agreement=None, price=None)

    def test_source_of_another_kind_is_not_a_contract(self) -> None:
        self.assertAnswer(self._unreadable(NOW, kind="amendment"), agreement=None, price=None)

    def test_unreadable_clause_is_treated_like_a_missing_contract(self) -> None:
        text = support.agreement_text().replace("Write to", "Please write to the desk at")
        self.assertAnswer(self._unreadable(NOW, text=text), agreement=None, price=None)

    def test_contract_without_a_fleet_line_is_unusable(self) -> None:
        text = support.agreement_text(lines=(("Refundable deposit", 125000, "once"),))
        self.assertAnswer(self._unreadable(NOW, text=text), agreement=None, price=None)

    def test_source_recorded_after_the_question_is_not_visible(self) -> None:
        self.assertAnswer(self._unreadable(NOW, at=AFTER), agreement=None, price=None)

    def test_source_in_another_room_is_not_visible(self) -> None:
        self.assertAnswer(self._unreadable(NOW, room="room-other"), agreement=None, price=None)

    def test_task_without_a_source(self) -> None:
        got = support.answer(NOW, task={"source": None}, mails=self.PERFECT_HOLD)
        self.assertAnswer(got, agreement=None, price=None)

    def test_no_eligible_quotation_leaves_no_price(self) -> None:
        got = support.answer(NOW, quotes=[], signoffs=[FIN_OK, VP_OK])
        self.assertAnswer(got, price=None)


if __name__ == "__main__":
    unittest.main()
