"""The simulated reminder book and outbox: idempotent, and unable to send."""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from chief.simulator import (
    BODY_LIMIT,
    LABEL_LIMIT,
    SHOWN,
    UNCHANGED,
    UNTOUCHED,
    UPDATED,
    WITHDRAWN,
    Draft,
    Outbox,
    ReminderBook,
    Transition,
    VisibleReminder,
    clean,
    clean_block,
)

RING = "2026-12-14T15:15+05:30"
LATER = "2026-12-14T16:15+05:30"


def proposal(
    verb: str, owner: str = "staff-a", ring: Optional[str] = RING
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The two groups of an answer the book reads, with everything else left out."""
    return (
        {"action": "request_hold", "reminder": verb, "ring": ring, "ledger": None},
        {"owner": owner, "handoff": None, "state": "open", "receipt": None},
    )


class CleanTest(unittest.TestCase):
    def test_colour_and_cursor_sequences_are_removed(self) -> None:
        self.assertEqual(clean("\x1b[31mred\x1b[0m \x1b[2Jtext"), "red text")

    def test_title_and_link_sequences_are_removed(self) -> None:
        self.assertEqual(clean("a\x1b]0;stolen title\x07b"), "ab")
        self.assertEqual(clean("a\x1b]8;;http://x.example\x1b\\b"), "ab")

    def test_an_unfinished_sequence_leaves_no_escape_behind(self) -> None:
        for text in ("tail\x1b[3", "tail\x1b", "tail\x1b]0;never closed"):
            self.assertNotIn("\x1b", clean(text))

    def test_breaks_become_spaces_and_other_controls_vanish(self) -> None:
        self.assertEqual(clean("one\r\ntwo\tthree\x00four\x07"), "one two threefour")

    def test_direction_overrides_and_zero_width_marks_are_dropped(self) -> None:
        self.assertEqual(clean("pay\u202eeetarts\u200b now\u2028next"), "payeetarts now next")

    def test_the_result_is_capped_and_marked(self) -> None:
        capped = clean("x" * 500)
        self.assertEqual(len(capped), LABEL_LIMIT)
        self.assertTrue(capped.endswith("..."))
        self.assertEqual(clean("abcdef", 4), "a...")
        self.assertEqual(clean("abcdef", 2), "ab")
        self.assertEqual(clean("abcdef", 0), "")

    def test_values_that_are_not_text_are_tolerated(self) -> None:
        self.assertEqual(clean(None), "")
        self.assertEqual(clean(42), "42")

    def test_a_long_run_of_escapes_is_handled_quickly(self) -> None:
        hostile = "\x1b[" * 200_000 + "end"
        self.assertNotIn("\x1b", clean(hostile))

    def test_a_block_keeps_its_line_breaks_and_nothing_else_unsafe(self) -> None:
        block = clean_block("first\x1b[1m line\r\nsecond\x07 line\n")
        self.assertEqual(block, "first line\nsecond line")
        self.assertLessEqual(len(clean_block("word \n" * 5000)), BODY_LIMIT)


class ReminderBookTest(unittest.TestCase):
    def setUp(self) -> None:
        self.book = ReminderBook()

    def apply(
        self, verb: str, owner: str = "staff-a", ring: Optional[str] = RING, task: str = "t1"
    ) -> Transition:
        return self.book.apply("org", task, *proposal(verb, owner, ring))

    def test_create_shows_exactly_one_reminder(self) -> None:
        change = self.apply("create")
        self.assertEqual(change.effect, SHOWN)
        shown = VisibleReminder("org", "t1", "staff-a", RING)
        self.assertEqual(self.book.visible("org", "t1"), shown)
        self.assertEqual(self.book.visible_count("org", "t1"), 1)

    def test_the_same_proposal_again_never_adds_a_second_reminder(self) -> None:
        self.apply("create")
        for _ in range(5):
            self.assertEqual(self.apply("create").effect, UNCHANGED)
        self.assertEqual(len(self.book.reminders()), 1)
        self.assertEqual(len(self.book.log), 1)
        self.assertEqual(self.book.repeats, 5)

    def test_every_showing_verb_leads_to_the_same_single_reminder(self) -> None:
        for verb in ("create", "keep", "replace"):
            book = ReminderBook()
            book.apply("org", "t1", *proposal(verb))
            book.apply("org", "t1", *proposal(verb))
            self.assertEqual(book.reminders(), [VisibleReminder("org", "t1", "staff-a", RING)])

    def test_replace_updates_in_place(self) -> None:
        self.apply("keep")
        change = self.apply("replace", owner="staff-b")
        self.assertEqual(change.effect, UPDATED)
        self.assertEqual(change.before.owner, "staff-a")
        self.assertEqual(self.book.visible("org", "t1").owner, "staff-b")
        self.assertEqual(self.book.visible_count("org", "t1"), 1)
        self.assertEqual(self.apply("replace", owner="staff-b").effect, UNCHANGED)

    def test_a_new_ring_time_also_updates_in_place(self) -> None:
        self.apply("create")
        self.assertEqual(self.apply("replace", ring=LATER).effect, UPDATED)
        self.assertEqual(self.book.visible("org", "t1").ring, LATER)
        self.assertEqual(len(self.book.reminders()), 1)

    def test_cancel_and_none_leave_no_reminder(self) -> None:
        for verb in ("cancel", "none"):
            book = ReminderBook()
            book.apply("org", "t1", *proposal("create"))
            self.assertEqual(book.apply("org", "t1", *proposal(verb, ring=None)).effect, WITHDRAWN)
            self.assertEqual(book.apply("org", "t1", *proposal(verb, ring=None)).effect, UNCHANGED)
            self.assertIsNone(book.visible("org", "t1"))
            self.assertEqual(book.visible_count("org", "t1"), 0)
            self.assertEqual(len(book.log), 2)

    def test_cancelling_nothing_is_not_a_transition(self) -> None:
        self.assertEqual(self.apply("cancel", ring=None).effect, UNCHANGED)
        self.assertEqual(self.book.log, ())
        self.assertEqual(self.book.repeats, 1)

    def test_what_is_visible_depends_only_on_the_last_proposal(self) -> None:
        histories = (
            [],
            ["create"],
            ["create", "cancel"],
            ["keep", "replace", "none", "create"],
        )
        for history in histories:
            book = ReminderBook()
            for verb in history:
                ring = None if verb in ("cancel", "none") else LATER
                book.apply("org", "t1", *proposal(verb, "someone-else", ring))
            book.apply("org", "t1", *proposal("replace", "staff-z"))
            self.assertEqual(book.reminders(), [VisibleReminder("org", "t1", "staff-z", RING)])

    def test_a_refused_answer_touches_nothing(self) -> None:
        self.apply("create")
        change = self.book.apply("org", "t1", None, None)
        self.assertEqual(change.effect, UNTOUCHED)
        self.assertEqual(self.book.visible_count("org", "t1"), 1)
        self.assertEqual(self.book.repeats, 0)
        self.assertEqual(len(self.book.log), 1)
        self.assertEqual(ReminderBook().apply("org", "t9", None, None).effect, UNTOUCHED)

    def test_tasks_and_organisations_do_not_share_reminders(self) -> None:
        self.apply("create", task="t1")
        self.apply("create", task="t2")
        self.book.apply("other", "t1", *proposal("create", "staff-x"))
        self.assertEqual(len(self.book.reminders()), 3)
        self.book.apply("other", "t1", *proposal("cancel", ring=None))
        self.assertEqual(self.book.visible_count("org", "t1"), 1)
        self.assertEqual(self.book.visible_count("other", "t1"), 0)

    def test_a_malformed_proposal_is_refused_and_changes_nothing(self) -> None:
        self.apply("create")
        for step, follow in (
            proposal("snooze"),
            proposal("create", ring=None),
            proposal("replace", owner=""),
            ({"reminder": "create", "ring": 5}, {"owner": "staff-a"}),
        ):
            with self.assertRaises(ValueError):
                self.book.apply("org", "t1", step, follow)
        self.assertEqual(self.book.reminders(), [VisibleReminder("org", "t1", "staff-a", RING)])
        self.assertEqual(len(self.book.log), 1)

    def test_the_log_is_append_only_for_callers(self) -> None:
        self.apply("create")
        log = self.book.log
        self.assertIsInstance(log, tuple)
        self.apply("replace", owner="staff-b")
        self.assertEqual(len(log), 1)
        self.assertEqual([change.effect for change in self.book.log], [SHOWN, UPDATED])

    def test_the_book_is_plain_data(self) -> None:
        self.apply("create")
        self.apply("create")
        data = json.loads(json.dumps(self.book.to_dict()))
        self.assertTrue(data["simulated"])
        self.assertEqual(len(data["reminders"]), 1)
        self.assertEqual(data["repeats_ignored"], 1)
        self.assertEqual(data["log"][0]["effect"], SHOWN)


class OutboxTest(unittest.TestCase):
    def draft(self, **changes: str) -> Draft:
        fields = {
            "org": "org",
            "task": "t1",
            "kind": "supplier_hold_request",
            "recipient": "desk@supplier.example",
            "subject": "HOLD AB-1",
            "body": "HOLD AB-1 / capacity request\nPlease keep the capacity available.",
        }
        fields.update(changes)
        return Draft(**fields)

    def test_the_same_draft_twice_is_held_once(self) -> None:
        outbox = Outbox()
        self.assertTrue(outbox.hold(self.draft()))
        self.assertFalse(outbox.hold(self.draft()))
        self.assertEqual(outbox.held_count(), 1)
        self.assertEqual(outbox.repeats, 1)

    def test_the_key_depends_on_every_part_of_the_draft(self) -> None:
        base = self.draft()
        self.assertEqual(base.key, self.draft().key)
        for field, value in (
            ("org", "other"),
            ("task", "t2"),
            ("kind", "owner_reminder"),
            ("recipient", "someone@supplier.example"),
            ("subject", "HOLD AB-2"),
            ("body", "HOLD AB-2 / capacity request"),
        ):
            self.assertNotEqual(base.key, self.draft(**{field: value}).key, field)

    def test_fields_cannot_be_shifted_into_one_another(self) -> None:
        one = self.draft(org="a", task="b c")
        two = self.draft(org="a b", task="c")
        self.assertNotEqual(one.key, two.key)
        self.assertNotEqual(
            self.draft(subject="x", body="y z").key, self.draft(subject="x y", body="z").key
        )

    def test_nothing_can_be_sent(self) -> None:
        outbox = Outbox()
        outbox.hold(self.draft())
        self.assertTrue(outbox.never_sent)
        self.assertEqual(outbox.sent_count, 0)
        verbs = ("send", "dispatch", "deliver", "post", "flush", "transmit")
        public = [name for name in dir(outbox) if not name.startswith("_")]
        self.assertEqual([name for name in public if any(verb in name for verb in verbs)], [])
        data = json.loads(json.dumps(outbox.to_dict()))
        self.assertEqual((data["sent"], data["never_sent"]), (0, True))
        held = [(draft["status"], draft["sent"]) for draft in data["held"]]
        self.assertEqual(held, [("held", False)])

    def test_settle_makes_the_held_drafts_match_the_proposal(self) -> None:
        outbox = Outbox()
        hold, note = self.draft(), self.draft(kind="owner_reminder", recipient="staff-a")
        moved = self.draft(kind="owner_reminder", recipient="staff-b")

        def settle(*drafts: Draft) -> Tuple[int, int, int]:
            counts = outbox.settle("org", "t1", drafts)
            return counts["added"], counts["kept"], counts["withdrawn"]

        self.assertEqual(settle(hold, note), (2, 0, 0))
        self.assertEqual(settle(hold, note), (0, 2, 0))
        self.assertEqual(settle(hold, moved), (1, 1, 1))
        recipients = {draft.recipient for draft in outbox.held("org", "t1")}
        self.assertEqual(recipients, {hold.recipient, "staff-b"})
        self.assertEqual(settle(), (0, 0, 2))
        self.assertEqual(outbox.held_count(), 0)

    def test_settle_leaves_other_tasks_alone(self) -> None:
        outbox = Outbox()
        outbox.hold(self.draft(task="t2"))
        outbox.hold(self.draft(org="other"))
        stray = self.draft(task="t2", subject="offered under the wrong task")
        outbox.settle("org", "t1", [self.draft(), stray])
        outbox.settle("org", "t1", [])
        self.assertEqual(outbox.held_count(), 2)
        self.assertEqual(outbox.held_count("org", "t2"), 1)
        self.assertEqual(outbox.held_count("other"), 1)

    def test_settle_compares_raw_ids_the_way_a_draft_stores_them(self) -> None:
        for org, task in (
            ("org", "t" * (LABEL_LIMIT + 40)),
            ("org\x1b[31m", "t1\x07‮"),
            ("org", "t 1\r\nnext"),
        ):
            outbox = Outbox()
            hold = self.draft(org=org, task=task)
            note = self.draft(org=org, task=task, kind="owner_reminder", recipient="staff-a")
            counts = outbox.settle(org, task, [hold, note])
            self.assertEqual((counts["added"], counts["withdrawn"]), (2, 0), repr(task))
            again = outbox.settle(org, task, [hold, note])
            self.assertEqual((again["added"], again["kept"]), (0, 2), repr(task))
            self.assertEqual(outbox.held_count(org, task), 2, repr(task))
            self.assertEqual(outbox.settle(org, task, [hold])["withdrawn"], 1, repr(task))
            self.assertEqual(outbox.held_count(org, task), 1, repr(task))

    def test_a_draft_is_made_safe_as_it_is_built(self) -> None:
        draft = self.draft(
            recipient="desk@supplier.example\x1b[2J",
            subject="HOLD\x07 AB-1\r\nBcc: someone",
            body="line one\x1b[31m\nline\x00 two\n" + "x" * (2 * BODY_LIMIT),
        )
        for value in (draft.recipient, draft.subject, draft.body):
            self.assertNotIn("\x1b", value)
            self.assertNotIn("\x07", value)
            self.assertNotIn("\x00", value)
        self.assertNotIn("\n", draft.subject)
        self.assertTrue(draft.body.startswith("line one\nline two\n"))
        self.assertLessEqual(len(draft.body), BODY_LIMIT)
        self.assertLessEqual(len(draft.subject), LABEL_LIMIT)


if __name__ == "__main__":
    unittest.main()
