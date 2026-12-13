"""Text safety and the formats a reader in India expects."""

from __future__ import annotations

import unittest

from chief import textsafe, timeutil
from chief.timeutil import parse_instant

NOW = parse_instant("2026-12-14T16:12+05:30")


class CleanTests(unittest.TestCase):
    """Record text loses everything that could drive a terminal."""

    def test_clean_strips_escapes_and_controls(self) -> None:
        dirty = "HO\x1b[31mLD\x00 a\nb\tc ‮li​mit \x1b]0;title\x07end\x9b2J!"
        self.assertEqual(textsafe.clean(dirty), "HOLD a b c limit end!")

    def test_clean_caps_length_and_handles_none(self) -> None:
        self.assertEqual(textsafe.clean("x" * 500, 10), "xxxxxxx...")
        capped = textsafe.clean("word " * 100, 40)
        self.assertLessEqual(len(capped), 40)
        self.assertTrue(capped.endswith("word wo..."))
        self.assertEqual(textsafe.clean(None), "")
        self.assertEqual(textsafe.clean(42), "42")
        self.assertEqual(textsafe.clean("abc", 0), "")

    def test_clean_is_idempotent(self) -> None:
        dirty = "a\x1b[1mb\x1b]8;;http://x\x1b\\c\x7f  d"
        once = textsafe.clean(dirty)
        self.assertEqual(textsafe.clean(once), once)
        self.assertFalse(textsafe.has_control(once))

    def test_clean_is_quick_on_hostile_input(self) -> None:
        hostile = "\x1b[" * 200_000 + "\x1b]" * 200_000
        cleaned = textsafe.clean(hostile, 50)
        self.assertLessEqual(len(cleaned), 50)
        self.assertFalse(textsafe.has_control(cleaned))


class MoneyTests(unittest.TestCase):
    """Rupees grouped as lakh and crore, rates from basis points."""

    def test_indian_grouping(self) -> None:
        cases = {
            0: "0",
            999: "999",
            1000: "1,000",
            99_999: "99,999",
            100_000: "1,00,000",
            5_280_000: "52,80,000",
            123_456_789: "12,34,56,789",
            -5_280_000: "-52,80,000",
        }
        for amount, expected in cases.items():
            self.assertEqual(textsafe.group_indian(amount), expected)
        self.assertEqual(textsafe.group_western(5_280_000), "5,280,000")
        self.assertEqual(textsafe.inr(5_280_000), "INR 52,80,000")
        self.assertEqual(textsafe.inr_signed(480_000), "+INR 4,80,000")
        self.assertEqual(textsafe.inr_signed(-480_000), "-INR 4,80,000")

    def test_percent_from_basis_points(self) -> None:
        cases = {1000: "10%", 409: "4.09%", 600: "6%", 850: "8.5%", 5: "0.05%", 0: "0%"}
        self.assertEqual(textsafe.percent(-450), "-4.5%")
        for bps, expected in cases.items():
            self.assertEqual(textsafe.percent(bps), expected)


class ClockTests(unittest.TestCase):
    """Every clock reading is India time, with the day only when it is needed."""

    def test_the_constants_are_the_parsers_own(self) -> None:
        self.assertIs(textsafe.EPOCH, timeutil._EPOCH)
        self.assertEqual(textsafe.SECONDS_PER_DAY, 86_400)

    def test_india_clock(self) -> None:
        cases = {
            "2026-12-14T16:12+05:30": "4:12 pm",
            "2026-12-14T10:42+00:00": "4:12 pm",
            "2026-12-14T00:05+05:30": "12:05 am",
            "2026-12-14T12:00+05:30": "12:00 pm",
            "2026-12-14T23:59+05:30": "11:59 pm",
        }
        for stamp, expected in cases.items():
            self.assertEqual(textsafe.ist_clock(parse_instant(stamp)), expected)

    def test_same_india_day_is_the_clock_alone(self) -> None:
        for stamp, expected in (
            ("2026-12-14T16:12+05:30", "4:12 pm"),
            ("2026-12-14T15:30+05:30", "3:30 pm"),
            # 8 pm in London the evening before is already 1:30 am in India.
            ("2026-12-13T20:00+00:00", "1:30 am"),
            ("2026-12-14T23:59+05:30", "11:59 pm"),
        ):
            self.assertEqual(textsafe.ist_when(parse_instant(stamp), NOW), expected)

    def test_another_day_has_weekday_and_date(self) -> None:
        for stamp, expected in (
            ("2026-12-13T07:20+05:30", "7:20 am on Sun 13 Dec 2026"),
            ("2026-12-15T00:00+05:30", "12:00 am on Tue 15 Dec 2026"),
            # 6:31 pm UTC is still the 14th in London but the 15th in India.
            ("2026-12-14T18:31+00:00", "12:01 am on Tue 15 Dec 2026"),
        ):
            self.assertEqual(textsafe.ist_when(parse_instant(stamp), NOW), expected)

    def test_another_year_says_which_year(self) -> None:
        self.assertEqual(
            textsafe.ist_when(parse_instant("2025-12-14T16:12+05:30"), NOW),
            "4:12 pm on Sun 14 Dec 2025",
        )
        self.assertEqual(
            textsafe.ist_when(parse_instant("2027-01-01T09:05+05:30"), NOW),
            "9:05 am on Fri 1 Jan 2027",
        )

    def test_without_a_reference_the_day_is_always_given(self) -> None:
        self.assertEqual(textsafe.ist_when(NOW), "4:12 pm on Mon 14 Dec 2026")
        self.assertEqual(textsafe.ist_day(NOW), "Mon 14 Dec 2026")

    def test_span(self) -> None:
        self.assertEqual(textsafe.span(1), "1 minute")
        self.assertEqual(textsafe.span(48), "48 minutes")
        self.assertEqual(textsafe.span(-42), "42 minutes")
        self.assertEqual(textsafe.span(130), "2 h 10 min")
        self.assertEqual(textsafe.span(3 * 24 * 60 + 60), "3 days 1 h")


if __name__ == "__main__":
    unittest.main()
