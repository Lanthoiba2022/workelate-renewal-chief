"""Terms read from document text: contract clauses and priced lines."""

from __future__ import annotations

import unittest

from chief.terms import (
    AgreementTerms,
    PricedLine,
    first_year,
    has_recurring,
    parse_agreement,
    parse_lines,
    recurring,
)
from chief.timeutil import parse_instant
from tests import support

# A signed agreement exactly as the pilot data prints one.
SHIPPED_AGREEMENT = (
    "Pune / Copperleaf Coaches / Night shift renewal\n"
    "Schedule PN-N12. Service for the night shift. Signed by both parties.\n"
    "Fleet | INR 4,00,000 | month\n"
    "Refundable deposit | INR 1,25,000 | once\n"
    "Ten scheduled vehicles. Standby capacity is priced in the signed riders.\n"
    "Only offers from kavya.rao@copperleaf.example count.\n"
    "Write to pune.nights@copperleaf.example before 2026-12-14T17:00+05:30 to keep 12 "
    "buses available until 2026-12-15T17:00+05:30. Only the assigned buyer or "
    "procurement lead can exercise this option. Use HOLD followed by the schedule "
    "code. This only reserves capacity. A price change requires separate signatures. "
    "A draft or delivery failure has no effect."
)

SHIPPED_QUOTE = (
    "Tariff letter PN-N12. Quoted separately. Prices exclude taxes. Service is for "
    "twelve months.\n"
    "Optional GPS | INR 9,500 | month\n"
    "Refundable deposit | INR 1,80,000 | once\n"
    "Mobilisation | INR 1,80,000 | once\n"
    "Fleet | INR 57,60,000 | year\n"
    "Dispatch | INR 18,000 | month"
)


class ClauseTests(unittest.TestCase):
    """The lot, supplier sender, desk and cut-off come from the contract prose."""

    def test_shipped_clause_format(self) -> None:
        self.assertEqual(
            parse_agreement(SHIPPED_AGREEMENT),
            AgreementTerms(
                lot="PN-N12",
                supplier="kavya.rao@copperleaf.example",
                desk="pune.nights@copperleaf.example",
                cutoff=parse_instant("2026-12-14T17:00+05:30"),
            ),
        )

    def test_builder_text_reads_back(self) -> None:
        terms = parse_agreement(
            support.agreement_text(
                lot="AB-3", supplier="a@s.example", desk="d@s.example", cutoff="2026-12-14T11:30Z"
            )
        )
        self.assertEqual(
            terms,
            AgreementTerms(
                "AB-3", "a@s.example", "d@s.example", parse_instant("2026-12-14T17:00+05:30")
            ),
        )

    def test_lot_stops_at_the_sentence_period(self) -> None:
        terms = parse_agreement(support.agreement_text(lot="lot5f731346dce4"))
        self.assertIsNotNone(terms)
        self.assertEqual(terms.lot, "lot5f731346dce4")

    def test_lot_may_contain_a_period(self) -> None:
        terms = parse_agreement(support.agreement_text(lot="N.12-B"))
        self.assertIsNotNone(terms)
        self.assertEqual(terms.lot, "N.12-B")

    def test_cutoff_is_an_instant_not_text(self) -> None:
        india = parse_agreement(support.agreement_text(cutoff="2026-12-14T17:00+05:30"))
        zulu = parse_agreement(support.agreement_text(cutoff="2026-12-14T11:30:00+00:00"))
        self.assertIsNotNone(india)
        self.assertEqual(india, zulu)

    def test_whitespace_between_words_is_tolerated(self) -> None:
        text = (
            "Schedule \t LT-7.  Service.\n"
            "Only offers from\tseller@s.example   count.\n"
            "Write to\ndesk@s.example   before\t2026-12-14T17:00+05:30   to keep buses."
        )
        self.assertEqual(
            parse_agreement(text),
            AgreementTerms(
                "LT-7", "seller@s.example", "desk@s.example", parse_instant("2026-12-14T11:30Z")
            ),
        )

    def test_schedule_clause_may_end_the_text(self) -> None:
        text = (
            "Only offers from a@s.example count.\n"
            "Write to d@s.example before 2026-12-14T17:00+05:30 to keep buses.\n"
            "Schedule LT-9."
        )
        terms = parse_agreement(text)
        self.assertIsNotNone(terms)
        self.assertEqual(terms.lot, "LT-9")


class UnreadableClauseTests(unittest.TestCase):
    """A contract that cannot be read in full yields no terms at all."""

    def _without(self, fragment: str, replacement: str = "") -> str:
        text = support.agreement_text()
        self.assertIn(fragment, text)
        return text.replace(fragment, replacement)

    def test_empty_text(self) -> None:
        self.assertIsNone(parse_agreement(""))

    def test_prose_without_clauses(self) -> None:
        self.assertIsNone(parse_agreement("The parties agree to meet on Monday."))

    def test_missing_schedule(self) -> None:
        self.assertIsNone(parse_agreement(self._without(f"Schedule {support.LOT}.")))

    def test_missing_supplier_sender(self) -> None:
        self.assertIsNone(
            parse_agreement(self._without(f"Only offers from {support.SUPPLIER} count."))
        )

    def test_missing_booking_clause(self) -> None:
        self.assertIsNone(parse_agreement(self._without(f"Write to {support.DESK} before")))

    def test_cutoff_without_offset(self) -> None:
        self.assertIsNone(parse_agreement(self._without(support.CUTOFF, "2026-12-14T17:00")))

    def test_cutoff_that_is_not_a_time(self) -> None:
        self.assertIsNone(parse_agreement(self._without(support.CUTOFF, "five")))

    def test_cutoff_on_an_impossible_date(self) -> None:
        self.assertIsNone(
            parse_agreement(self._without(support.CUTOFF, "2026-02-30T17:00+05:30"))
        )


class PricedLineTests(unittest.TestCase):
    """Only ``label | INR amount | term`` lines are prices; the rest is prose."""

    def test_shipped_quote_lines_in_printed_order(self) -> None:
        self.assertEqual(
            parse_lines(SHIPPED_QUOTE),
            (
                PricedLine("Optional GPS", 9500, "month"),
                PricedLine("Refundable deposit", 180000, "once"),
                PricedLine("Mobilisation", 180000, "once"),
                PricedLine("Fleet", 5760000, "year"),
                PricedLine("Dispatch", 18000, "month"),
            ),
        )

    def test_indian_digit_grouping(self) -> None:
        cases = {
            "INR 0": 0,
            "INR 950": 950,
            "INR 9,500": 9500,
            "INR 40,000": 40000,
            "INR 4,00,000": 400000,
            "INR 57,60,000": 5760000,
            "INR 1,20,00,000": 12000000,
            "INR 12,34,56,789": 123456789,
            "INR 400000": 400000,
            "INR 4,800,000": 4800000,
        }
        for money, amount in cases.items():
            with self.subTest(money=money):
                self.assertEqual(
                    parse_lines(f"Fleet | {money} | year"), (PricedLine("Fleet", amount, "year"),)
                )

    def test_builder_grouping_round_trips(self) -> None:
        for amount in (0, 7, 999, 1000, 99999, 100000, 4803120, 123456789):
            with self.subTest(amount=amount):
                line = support.priced("Fleet", amount, "month")
                self.assertEqual(parse_lines(line), (PricedLine("Fleet", amount, "month"),))
        self.assertEqual(support.inr(400000), "INR 4,00,000")
        self.assertEqual(support.inr(5760000), "INR 57,60,000")

    def test_whitespace_around_cells_is_tolerated(self) -> None:
        for raw in (
            "Fleet|INR 4,00,000|month",
            "  Fleet  |  INR 4,00,000  |  month  ",
            "\tFleet\t|\tINR\t4,00,000\t|\tmonth\t",
            "Fleet | INR4,00,000 | month",
            "Fleet | INR   4,00,000 | month\r",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(parse_lines(raw), (PricedLine("Fleet", 400000, "month"),))

    def test_windows_line_endings(self) -> None:
        text = "Fleet | INR 4,00,000 | month\r\nDispatch | INR 6,000 | month\r\n"
        self.assertEqual(
            parse_lines(text),
            (PricedLine("Fleet", 400000, "month"), PricedLine("Dispatch", 6000, "month")),
        )

    def test_lines_that_are_not_prices_are_ignored(self) -> None:
        for raw in (
            "The fleet increase is 8.0%.",
            "Fleet | INR 4,00,000",
            "Fleet | INR 4,00,000 | month | extra",
            "Fleet | INR 4,00,000 | quarter",
            "Fleet | INR 4,00,000 | Month",
            "Fleet | INR 4,00,000 | ",
            "Fleet | USD 4,00,000 | month",
            "Fleet | 4,00,000 | month",
            "Fleet | INR | month",
            "Fleet | INR 4.5 | month",
            "Fleet | INR -400 | month",
            "Fleet | INR 4 00 000 | month",
            "Fleet | INR four | month",
            "Fleet | inr 400 | month",
            " | INR 400 | month",
            "Fleet | INR \u0664\u0660\u0660 | month",
            "Fleet | INR " + "9" * 19 + " | month",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(parse_lines(raw), ())

    def test_empty_text_has_no_lines(self) -> None:
        self.assertEqual(parse_lines(""), ())


class ChargeTests(unittest.TestCase):
    """Monthly amounts cover twelve months, yearly amounts stand, once is once."""

    LINES = parse_lines(
        "\n".join(
            [
                "Fleet | INR 4,00,000 | month",
                "Dispatch | INR 72,000 | year",
                "Mobilisation | INR 1,20,000 | once",
                "Fleet surcharge | INR 1 | month",
                "fleet | INR 1 | month",
            ]
        )
    )

    def test_month_is_times_twelve(self) -> None:
        self.assertEqual(recurring(self.LINES, "Fleet"), 4800000)

    def test_year_is_left_alone(self) -> None:
        self.assertEqual(recurring(self.LINES, "Dispatch"), 72000)

    def test_once_is_not_a_recurring_charge(self) -> None:
        self.assertEqual(recurring(self.LINES, "Mobilisation"), 0)
        self.assertFalse(has_recurring(self.LINES, "Mobilisation"))

    def test_once_counts_once_in_the_first_year(self) -> None:
        self.assertEqual(first_year(self.LINES, "Mobilisation"), 120000)

    def test_first_year_still_multiplies_monthly_amounts(self) -> None:
        self.assertEqual(first_year(self.LINES, "Fleet"), 4800000)
        self.assertEqual(first_year(self.LINES, "Dispatch"), 72000)

    def test_labels_match_exactly(self) -> None:
        self.assertEqual(recurring(self.LINES, "Fleet surcharge"), 12)
        self.assertEqual(recurring(self.LINES, "fleet"), 12)
        self.assertEqual(recurring(self.LINES, "Flee"), 0)

    def test_absent_label_costs_nothing(self) -> None:
        self.assertEqual(recurring(self.LINES, "Standby vehicles"), 0)
        self.assertEqual(first_year(self.LINES, "Standby vehicles"), 0)
        self.assertFalse(has_recurring(self.LINES, "Standby vehicles"))

    def test_repeated_label_adds_up(self) -> None:
        lines = parse_lines("Fleet | INR 100 | month\nFleet | INR 50 | year\nFleet | INR 7 | once")
        self.assertEqual(recurring(lines, "Fleet"), 1250)
        self.assertEqual(first_year(lines, "Fleet"), 1257)
        self.assertTrue(has_recurring(lines, "Fleet"))

    def test_zero_amount_is_still_a_recurring_line(self) -> None:
        lines = parse_lines("Dispatch | INR 0 | month")
        self.assertTrue(has_recurring(lines, "Dispatch"))
        self.assertEqual(recurring(lines, "Dispatch"), 0)


if __name__ == "__main__":
    unittest.main()
