"""Instants: offsets are parsed, never compared as text, and shown in India time."""

from __future__ import annotations

import calendar
import unittest

from chief.timeutil import IST_OFFSET_SECONDS, format_ist, parse_instant

# 2026-12-14T10:00:00 UTC, the reference moment most cases spell differently.
TEN_UTC = calendar.timegm((2026, 12, 14, 10, 0, 0))


class ParseOffsetTests(unittest.TestCase):
    """Every spelling of one moment must reduce to the same integer."""

    def test_zero_offset_is_the_utc_epoch_second(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T10:00+00:00"), TEN_UTC)

    def test_india_offset_is_subtracted(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T15:30+05:30"), TEN_UTC)

    def test_negative_offset_is_added(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T05:00-05:00"), TEN_UTC)
        self.assertEqual(parse_instant("2026-12-14T06:15-03:45"), TEN_UTC)

    def test_z_means_utc_in_either_case(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T10:00Z"), TEN_UTC)
        self.assertEqual(parse_instant("2026-12-14T10:00z"), TEN_UTC)

    def test_compact_offsets_are_accepted(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T15:30+0530"), TEN_UTC)
        self.assertEqual(parse_instant("2026-12-14T15:00+05"), TEN_UTC)

    def test_same_instant_in_two_spellings_compares_equal(self) -> None:
        spellings = (
            "2026-12-14T15:30+05:30",
            "2026-12-14T10:00+00:00",
            "2026-12-14T10:00:00Z",
            "2026-12-14T11:00:00+01:00",
            "2026-12-13T22:00-12:00",
        )
        self.assertEqual({parse_instant(text) for text in spellings}, {TEN_UTC})

    def test_text_order_is_not_time_order(self) -> None:
        # As text the UTC stamp sorts first; as a moment it is five hours later.
        earlier, later = "2026-12-14T15:30+05:30", "2026-12-14T15:00+00:00"
        self.assertGreater(earlier, later)
        self.assertLess(parse_instant(earlier), parse_instant(later))

    def test_offset_can_move_the_calendar_day(self) -> None:
        self.assertEqual(
            parse_instant("2026-12-15T01:30+05:30"), parse_instant("2026-12-14T20:00Z")
        )


class ParseSecondsTests(unittest.TestCase):
    """Seconds are optional and exact; nothing finer is accepted."""

    def test_seconds_are_optional(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T15:30:00+05:30"), TEN_UTC)

    def test_seconds_are_kept(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T15:30:01+05:30"), TEN_UTC + 1)
        self.assertEqual(parse_instant("2026-12-14T15:29:59+05:30"), TEN_UTC - 1)

    def test_a_zero_fraction_is_the_whole_second(self) -> None:
        self.assertEqual(parse_instant("2026-12-14T15:30:00.000+05:30"), TEN_UTC)

    def test_a_non_zero_fraction_is_refused(self) -> None:
        # Truncating would make a later moment look already recorded.
        for text in ("2026-12-14T15:30:00.5+05:30", "2026-12-14T15:30:00,001Z"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_space_separator_is_accepted(self) -> None:
        self.assertEqual(parse_instant("2026-12-14 15:30+05:30"), TEN_UTC)


class ParseRejectionTests(unittest.TestCase):
    """What cannot be ordered against the other records is refused outright."""

    def test_naive_stamps_are_refused(self) -> None:
        for text in ("2026-12-14T15:30", "2026-12-14T15:30:00", "2026-12-14 15:30"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_malformed_stamps_are_refused(self) -> None:
        malformed = (
            "",
            "yesterday",
            "2026-12-14",
            "15:30+05:30",
            "2026-12-14T15+05:30",
            "2026-12-14T15:30+5:30",
            "2026-12-14T15:30 +05:30",
            " 2026-12-14T15:30+05:30",
            "2026-12-14T15:30+05:30 ",
            "2026-12-14T15:30+05:30\n",
            "2026-12-14T15:30+05:30Z",
            "2026/12/14T15:30+05:30",
            "26-12-14T15:30+05:30",
            "2026-12-14T15:30:00:00+05:30",
            "2026-12-14T15:30+05:30:00",
        )
        for text in malformed:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_impossible_calendar_moments_are_refused(self) -> None:
        impossible = (
            "2026-13-14T10:00Z",
            "2026-02-30T10:00Z",
            "2026-12-00T10:00Z",
            "2026-12-14T24:00Z",
            "2026-12-14T10:60Z",
            "2026-12-14T10:00:60Z",
            "2027-02-29T10:00Z",
        )
        for text in impossible:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_impossible_offsets_are_refused(self) -> None:
        for text in ("2026-12-14T10:00+24:00", "2026-12-14T10:00+05:60"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_non_strings_are_refused(self) -> None:
        for value in (None, 1797242400, 1.5, b"2026-12-14T10:00Z", ["2026-12-14T10:00Z"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_instant(value)  # type: ignore[arg-type]

    def test_the_ends_of_the_calendar_are_refused(self) -> None:
        for text in ("0001-01-01T00:00Z", "9999-12-31T23:59Z"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_instant(text)

    def test_a_leap_day_is_a_real_moment(self) -> None:
        self.assertEqual(
            parse_instant("2028-02-29T00:00Z"), calendar.timegm((2028, 2, 29, 0, 0, 0))
        )


class FormatTests(unittest.TestCase):
    """Output is India time to the minute, whatever offset came in."""

    def test_offset_constant(self) -> None:
        self.assertEqual(IST_OFFSET_SECONDS, 19800)

    def test_formats_in_india_time(self) -> None:
        self.assertEqual(format_ist(TEN_UTC), "2026-12-14T15:30+05:30")

    def test_utc_input_is_converted(self) -> None:
        self.assertEqual(
            format_ist(parse_instant("2026-12-14T11:30+00:00")), "2026-12-14T17:00+05:30"
        )

    def test_seconds_are_dropped_not_rounded(self) -> None:
        self.assertEqual(format_ist(TEN_UTC + 59), "2026-12-14T15:30+05:30")
        self.assertEqual(format_ist(TEN_UTC + 60), "2026-12-14T15:31+05:30")
        self.assertEqual(format_ist(TEN_UTC - 1), "2026-12-14T15:29+05:30")

    def test_conversion_can_cross_midnight(self) -> None:
        self.assertEqual(
            format_ist(parse_instant("2026-12-14T20:00Z")), "2026-12-15T01:30+05:30"
        )
        self.assertEqual(
            format_ist(parse_instant("2026-12-31T23:45-01:00")), "2027-01-01T06:15+05:30"
        )

    def test_round_trip_is_stable(self) -> None:
        for text in ("2026-12-14T15:30+05:30", "2026-12-14T00:00+05:30", "2026-01-01T05:29+05:30"):
            with self.subTest(text=text):
                self.assertEqual(format_ist(parse_instant(text)), text)

    def test_fields_are_zero_padded(self) -> None:
        for text in ("2026-01-02T03:04+05:30", "0900-01-02T03:04+05:30"):
            with self.subTest(text=text):
                self.assertEqual(format_ist(parse_instant(text)), text)

    def test_an_unrepresentable_instant_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            format_ist(10**18)


if __name__ == "__main__":
    unittest.main()
