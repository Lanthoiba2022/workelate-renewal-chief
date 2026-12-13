"""Benchmark harness: units, deterministic record selection, guards and a smoke run."""

from __future__ import annotations

import argparse
import contextlib
import functools
import io
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

from chief import bench
from chief.bench import RecordRef
from chief.benchmark import cold, guards, runner, selection, warm
from chief.engine import Engine, answer_line
from chief.store import DataError
from chief.timeutil import parse_instant

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data" / "1000" / "renewal"


def _rows(name: str) -> List[Dict[str, Any]]:
    with (PILOT / f"{name}.jsonl").open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


@functools.lru_cache(maxsize=1)
def _smoke() -> Tuple[bench.Report, Tuple[str, ...]]:
    """Run the benchmark once for the whole module.

    Temporary files are redirected into a directory of our own so the run can
    also prove that it leaves nothing behind. Returns the report and whatever
    was left in that directory.
    """
    with tempfile.TemporaryDirectory() as scratch:
        with mock.patch.object(tempfile, "tempdir", scratch):
            report = bench.run_benchmark([PILOT], runs=1)
        left = tuple(sorted(path.name for path in Path(scratch).iterdir()))
    return report, left


class MemoryUnitTests(unittest.TestCase):
    """``ru_maxrss`` means bytes on macOS and kibibytes elsewhere."""

    def test_macos_reading_is_already_bytes(self) -> None:
        self.assertEqual(bench.maxrss_to_bytes(20_971_520, "darwin"), 20_971_520)

    def test_linux_reading_is_kibibytes(self) -> None:
        self.assertEqual(bench.maxrss_to_bytes(20_480, "linux"), 20_971_520)

    def test_same_memory_gives_the_same_mebibytes_on_both(self) -> None:
        on_macos = bench.to_mib(bench.maxrss_to_bytes(20_971_520, "darwin"))
        on_linux = bench.to_mib(bench.maxrss_to_bytes(20_480, "linux"))
        self.assertEqual(on_macos, 20.0)
        self.assertEqual(on_linux, 20.0)

    def test_platform_defaults_to_the_running_one(self) -> None:
        expected = 4096 if sys.platform == "darwin" else 4096 * 1024
        self.assertEqual(bench.maxrss_to_bytes(4096), expected)


class UpdateRecordTests(unittest.TestCase):
    """The record whose arrival is timed is chosen by rule, not by file order."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.refs = bench.scan_records(PILOT)
        cls.questions = _rows("questions")

    def test_scan_lists_every_room_record_once(self) -> None:
        expected = sum(len(_rows(table)) for table in bench.ROOM_TABLES)
        self.assertEqual(len(self.refs), expected)
        self.assertNotIn("staff", {ref.table for ref in self.refs})

    def test_it_is_the_latest_mail_in_the_most_asked_room(self) -> None:
        asked = Counter((row["org"], row["task"]) for row in self.questions)
        org, task = min(asked, key=lambda key: (-asked[key], key))
        room = next(row["room"] for row in _rows("tasks") if (row["org"], row["id"]) == (org, task))
        mails = [row for row in _rows("mail") if (row["org"], row["room"]) == (org, room)]
        latest = max(mails, key=lambda row: (parse_instant(row["at"]), row["id"]))
        chosen = bench.select_update_record(self.refs, self.questions)
        self.assertEqual((chosen.table, chosen.org, chosen.room), ("mail", org, room))
        self.assertEqual(chosen.record_id, latest["id"])

    def test_choice_does_not_depend_on_input_order(self) -> None:
        chosen = bench.select_update_record(self.refs, self.questions)
        for seed in range(5):
            refs, questions = list(self.refs), list(self.questions)
            random.Random(seed).shuffle(refs)
            random.Random(seed).shuffle(questions)
            self.assertEqual(bench.select_update_record(refs, questions), chosen)

    def test_room_without_mail_is_passed_over(self) -> None:
        refs = [
            RecordRef("tasks", "A", "r1", "t1", 10),
            RecordRef("chat", "A", "r1", "c1", 99),
            RecordRef("tasks", "A", "r2", "t2", 10),
            RecordRef("mail", "A", "r2", "m1", 20),
            RecordRef("mail", "A", "r2", "m2", 30),
        ]
        questions = [{"org": "A", "task": "t1"}] * 3 + [{"org": "A", "task": "t2"}]
        self.assertEqual(bench.select_update_record(refs, questions).record_id, "m2")

    def test_any_record_serves_when_no_room_has_mail(self) -> None:
        refs = [RecordRef("tasks", "A", "r1", "t1", 10), RecordRef("chat", "A", "r1", "c1", 99)]
        chosen = bench.select_update_record(refs, [{"org": "A", "task": "t1"}])
        self.assertEqual(chosen.record_id, "c1")

    def test_replayed_record_is_never_chosen(self) -> None:
        refs = [
            RecordRef("tasks", "A", "r1", "t1", 10),
            RecordRef("mail", "A", "r1", "m1", 20),
            RecordRef("mail", "A", "r1", "m2", 30),
            RecordRef("mail", "A", "r1", "m2", 30),
        ]
        chosen = bench.select_update_record(refs, [{"org": "A", "task": "t1"}])
        self.assertEqual(chosen.record_id, "m1")

    def test_another_organisations_record_is_never_chosen(self) -> None:
        refs = [
            RecordRef("tasks", "A", "r1", "t1", 10),
            RecordRef("mail", "A", "r1", "m1", 20),
            RecordRef("mail", "B", "r1", "m9", 90),
        ]
        chosen = bench.select_update_record(refs, [{"org": "A", "task": "t1"}])
        self.assertEqual((chosen.org, chosen.record_id), ("A", "m1"))

    def test_nothing_to_choose_is_an_error(self) -> None:
        with self.assertRaises(bench.BenchError):
            bench.select_update_record([], [{"org": "A", "task": "t1"}])


class SampleTests(unittest.TestCase):
    """The sample covers every room table and is the same on every run."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.refs = bench.scan_records(PILOT)
        cls.sample = bench.select_sample(cls.refs)

    def test_about_fifty_records_from_every_room_table(self) -> None:
        self.assertTrue(45 <= len(self.sample) <= 60, len(self.sample))
        per_table = Counter(ref.table for ref in self.sample)
        self.assertEqual(set(per_table), set(bench.ROOM_TABLES))
        self.assertEqual(len(set(per_table.values())), 1)

    def test_no_record_is_drawn_twice(self) -> None:
        self.assertEqual(len(set(self.sample)), len(self.sample))

    def test_sample_does_not_depend_on_input_order(self) -> None:
        for seed in range(5):
            refs = list(self.refs)
            random.Random(seed).shuffle(refs)
            self.assertEqual(bench.select_sample(refs), self.sample)

    def test_small_tables_give_what_they_have(self) -> None:
        refs = [RecordRef("chat", "A", "r1", "c1", 5), RecordRef("mail", "A", "r1", "m1", 6)]
        self.assertEqual(sorted(bench.select_sample(refs)), sorted(refs))

    def test_rounds_never_put_two_records_of_a_room_together(self) -> None:
        rounds = selection.split_rounds(self.sample)
        self.assertEqual(sorted(ref for batch in rounds for ref in batch), sorted(self.sample))
        for batch in rounds:
            rooms = [(ref.org, ref.room) for ref in batch]
            self.assertEqual(len(set(rooms)), len(rooms))


class StaffRecordTests(unittest.TestCase):
    """The staff record timed as the worst case is chosen by rule."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.staff = bench.scan_staff(PILOT)
        cls.questions = _rows("questions")

    def test_scan_lists_every_staff_record(self) -> None:
        self.assertEqual(len(self.staff), len(_rows("staff")))
        self.assertEqual({ref.table for ref in self.staff}, {"staff"})

    def test_it_is_the_busiest_viewer_of_the_most_asked_organisation(self) -> None:
        per_org = Counter(row["org"] for row in self.questions)
        org = min(per_org, key=lambda name: (-per_org[name], name))
        viewers = Counter(row["viewer"] for row in self.questions if row["org"] == org)
        ids = {row["id"] for row in _rows("staff") if row["org"] == org}
        expected = min(ids, key=lambda person: (-viewers[person], person))
        chosen = bench.select_staff_record(self.staff, self.questions)
        self.assertEqual((chosen.table, chosen.org, chosen.record_id), ("staff", org, expected))

    def test_choice_does_not_depend_on_input_order(self) -> None:
        chosen = bench.select_staff_record(self.staff, self.questions)
        for seed in range(5):
            staff, questions = list(self.staff), list(self.questions)
            random.Random(seed).shuffle(staff)
            random.Random(seed).shuffle(questions)
            self.assertEqual(bench.select_staff_record(staff, questions), chosen)

    def test_replayed_or_unasked_staff_is_never_chosen(self) -> None:
        staff = [
            RecordRef("staff", "A", "", "s1", 0),
            RecordRef("staff", "A", "", "s1", 0),
            RecordRef("staff", "A", "", "s2", 0),
            RecordRef("staff", "B", "", "s0", 0),
        ]
        questions = [{"org": "A", "viewer": "s1"}] * 3
        self.assertEqual(bench.select_staff_record(staff, questions).record_id, "s2")
        self.assertIsNone(bench.select_staff_record(staff[:2] + staff[3:], questions))


class SmokeRunTests(unittest.TestCase):
    """One real run on the shipped pilot folder yields every figure."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.report, cls.left_behind = _smoke()
        cls.dataset = cls.report.datasets[0]

    def test_both_approaches_report_all_four_metrics(self) -> None:
        rows = {row.approach: row for row in self.dataset.approaches}
        self.assertEqual(list(rows), [bench.BASELINE, bench.ENTRY])
        for row in rows.values():
            self.assertGreater(row.total.seconds_median, 0)
            self.assertGreater(row.update_seconds, 0)
            self.assertTrue(row.checker.measured, row.checker.note)
            self.assertEqual((row.checker.points, row.checker.out_of), (20.0, 20.0))
            self.assertTrue(row.checker.passed)
            if hasattr(os, "wait4"):
                self.assertGreater(row.total.peak_mib, self.report.interpreter_floor.peak_mib)
                self.assertGreater(row.net_peak_mib, 0)

    def test_baseline_update_is_an_honest_full_rerun(self) -> None:
        baseline, entry = self.dataset.approaches
        self.assertEqual(baseline.update_method, bench.FULL_RERUN)
        self.assertEqual(baseline.update_seconds, baseline.total.seconds_median)
        self.assertEqual(baseline.update_questions, self.dataset.questions)
        self.assertEqual(baseline.update_records_reread, self.dataset.records)
        self.assertEqual(entry.update_method, bench.INCREMENTAL)
        self.assertLess(entry.update_seconds, baseline.update_seconds)

    def test_outputs_are_identical_for_every_question(self) -> None:
        guard = self.dataset.outputs
        self.assertTrue(guard.identical)
        self.assertEqual(guard.questions_compared, len(_rows("questions")))
        self.assertEqual(guard.differing_questions, ())

    def test_update_matches_a_fresh_full_load_and_stays_in_its_room(self) -> None:
        update = self.dataset.update
        self.assertTrue(update.matches_full_load)
        self.assertEqual(update.table, "mail")
        self.assertGreater(update.questions_reanswered, 0)
        self.assertLess(update.questions_reanswered, update.questions_total)
        self.assertLess(update.room_records, update.dataset_records)
        self.assertGreater(update.microseconds_median, 0)

    def test_sampled_updates_all_match_a_fresh_full_load(self) -> None:
        sample = self.dataset.update_sample
        self.assertTrue(sample.matches_full_load)
        self.assertEqual(sample.records, len(bench.select_sample(bench.scan_records(PILOT))))
        self.assertEqual([cost.table for cost in sample.by_table], list(bench.ROOM_TABLES))

    def test_staff_update_is_measured_as_the_worst_case(self) -> None:
        staff, update = self.dataset.update_staff, self.dataset.update
        self.assertIsNotNone(staff)
        self.assertTrue(staff.matches_full_load)
        asked = sum(1 for row in _rows("questions") if row["org"] == staff.org)
        self.assertEqual(staff.questions_reanswered, asked)
        self.assertGreater(staff.questions_reanswered, update.questions_reanswered)
        self.assertGreater(staff.questions_changed, 0)
        rooms = {(ref.org, ref.room) for ref in bench.scan_records(PILOT)}
        self.assertEqual(staff.org_rooms, sum(1 for org, _ in rooms if org == staff.org))
        self.assertGreater(staff.org_records, update.room_records)
        self.assertGreater(staff.microseconds_median, 0)

    def test_rows_carry_the_worst_case_next_to_the_typical_update(self) -> None:
        baseline, entry = self.dataset.approaches
        staff = self.dataset.update_staff
        self.assertEqual(entry.staff_update_questions, staff.questions_reanswered)
        self.assertEqual(entry.staff_update_seconds, round(staff.microseconds_median / 1e6, 9))
        self.assertEqual(baseline.staff_update_seconds, baseline.total.seconds_median)
        self.assertEqual(baseline.staff_update_questions, self.dataset.questions)
        self.assertIsNotNone(self.dataset.speedup_staff_update)

    def test_replay_is_measured(self) -> None:
        self.assertGreater(self.dataset.warm.replay_microseconds_median, 0)
        self.assertTrue(self.report.guards_passed)

    def test_sizes_come_from_the_data(self) -> None:
        self.assertEqual(self.dataset.people, len(_rows("staff")))
        self.assertEqual(self.dataset.questions, len(_rows("questions")))

    def test_nothing_is_left_in_the_temporary_directory(self) -> None:
        self.assertEqual(self.left_behind, ())

    def test_report_is_plain_json(self) -> None:
        data = json.loads(json.dumps(self.report.to_dict()))
        row = data["datasets"][0]["approaches"][1]
        self.assertEqual(row["approach"], "entry")
        for key in ("total", "net_peak_mib", "update_seconds", "update_method", "checker"):
            self.assertIn(key, row)
        self.assertIn("peak_memory", data["method"])
        self.assertIn("update_staff", data["method"])
        self.assertIn("peak_mib", data["interpreter_floor"])
        staff = data["datasets"][0]["update_staff"]
        self.assertTrue(staff["matches_full_load"])
        self.assertIn("staff_update_seconds", row)

    def test_markdown_is_the_results_table(self) -> None:
        lines = bench.render_markdown(self.report).splitlines()
        self.assertEqual(
            lines[0],
            "| People | Approach | Total seconds | Peak memory in MiB "
            "| Time after one update | Checker points |",
        )
        self.assertEqual(lines[1], "| ---: | --- | ---: | ---: | ---: | ---: |")
        self.assertTrue(lines[2].startswith("| 1,000 | Baseline | "))
        self.assertTrue(lines[3].startswith("| 1,000 | Entry | "))
        self.assertIn("(full rerun)", lines[2])
        self.assertTrue(lines[2].endswith("| 20.00/20 |"))
        self.assertIn("(incremental); worst ", lines[3])
        self.assertIn("(staff change)", lines[3])
        self.assertTrue(lines[3].endswith("| 20.00/20 |"))
        self.assertEqual({line.count("|") for line in lines[:4]}, {7})
        text = "\n".join(lines)
        for word in ("Machine:", "CPUs", "Python", "Runs: 1", "ru_maxrss", "os.wait4"):
            self.assertIn(word, text)
        for word in ("Worst case:", "worst case is one staff record", "check.py"):
            self.assertIn(word, text)

    def test_text_names_every_figure(self) -> None:
        text = bench.render_text(self.report)
        for word in ("Baseline", "Entry", "Peak MiB", "After one update", "Replay", "Floor:"):
            self.assertIn(word, text)
        self.assertIn("One staff update, the worst case", text)
        self.assertIn("after one staff update", text)
        self.assertIn("All guards held.", text)


class PresentationSafetyTests(unittest.TestCase):
    """Identifiers from the data cannot drive the terminal, and gaps are named."""

    def _doctored(self, **changes: Any) -> bench.Report:
        report, _ = _smoke()
        dataset = report.datasets[0]._replace(**changes)
        return report._replace(datasets=(dataset,))

    def test_escape_sequences_in_an_identifier_are_stripped(self) -> None:
        report, _ = _smoke()
        hostile = "x1\x1b[2J\x1b[31m\x07\r\ny" + "z" * 500
        update = report.datasets[0].update._replace(record_id=hostile)
        text = bench.render_text(self._doctored(update=update))
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)
        self.assertNotIn("\r", text)
        self.assertNotIn("z" * 60, text)
        self.assertIn("x1 y", text)

    def test_window_title_and_direction_controls_are_stripped(self) -> None:
        report, _ = _smoke()
        hostile = "a‮b\x1b]0;x\x07c"
        dataset = report.datasets[0]
        doctored = self._doctored(
            update=dataset.update._replace(record_id=hostile),
            update_staff=dataset.update_staff._replace(record_id=hostile, org=hostile),
            outputs=dataset.outputs._replace(identical=False, differing_questions=(hostile,)),
        )
        for text in (bench.render_text(doctored), bench.render_markdown(doctored)):
            self.assertNotIn("\x1b", text)
            self.assertNotIn("‮", text)
            self.assertNotIn("]0;x", text)
        text = bench.render_text(doctored)
        self.assertEqual(text.count("abc"), 4)

    def test_long_identifiers_end_in_the_shared_ellipsis(self) -> None:
        report, _ = _smoke()
        update = report.datasets[0].update._replace(record_id="z" * 500)
        text = bench.render_text(self._doctored(update=update))
        self.assertIn("z" * 37 + "...", text)
        self.assertNotIn("…", text)

    def test_unmeasured_staff_update_says_so(self) -> None:
        report, _ = _smoke()
        rows = tuple(
            row._replace(staff_update_seconds=None, staff_update_questions=None)
            if row.approach == bench.ENTRY
            else row
            for row in report.datasets[0].approaches
        )
        doctored = self._doctored(update_staff=None, approaches=rows, speedup_staff_update=None)
        self.assertTrue(doctored.datasets[0].passed)
        text = bench.render_text(doctored)
        self.assertIn(f"One staff update (the worst case): {bench.NOT_MEASURED}", text)
        markdown = bench.render_markdown(doctored)
        self.assertIn(f"worst {bench.NOT_MEASURED} (staff change)", markdown)
        self.assertIn(f"staff record arriving, was {bench.NOT_MEASURED}", markdown)

    def test_unmeasured_memory_and_checker_say_so(self) -> None:
        report, _ = _smoke()
        rows = tuple(
            row._replace(
                total=row.total._replace(peak_mib=None),
                net_peak_mib=None,
                checker=bench.CheckerResult(False, None, None, None, None, None, "absent"),
            )
            for row in report.datasets[0].approaches
        )
        doctored = self._doctored(approaches=rows)
        for text in (bench.render_text(doctored), bench.render_markdown(doctored)):
            self.assertGreaterEqual(text.count(bench.NOT_MEASURED), 4)

    def test_failed_guard_is_announced(self) -> None:
        report, _ = _smoke()
        guard = report.datasets[0].outputs._replace(
            identical=False, differing_questions=("q\x1b[1m1",)
        )
        failing = self._doctored(outputs=guard)._replace(guards_passed=False)
        text = bench.render_text(failing)
        self.assertIn("Outputs DIFFER", text)
        self.assertIn("A GUARD FAILED", text)
        self.assertFalse(failing.datasets[0].passed)


class GuardTests(unittest.TestCase):
    """The harness notices wrong results and reports its own failures plainly."""

    def test_a_missed_reanswer_is_caught(self) -> None:
        with mock.patch.object(Engine, "affected", return_value=[]):
            cost = bench.measure_update(PILOT, runs=1)
        self.assertEqual(cost.questions_reanswered, 0)
        self.assertFalse(cost.matches_full_load)

    def test_honest_update_passes_the_same_check(self) -> None:
        self.assertTrue(bench.measure_update(PILOT, runs=1).matches_full_load)

    def test_a_missed_staff_reanswer_is_caught(self) -> None:
        loaded = warm.load(PILOT)
        self.assertTrue(warm.measure_staff(loaded, 1).matches_full_load)
        with mock.patch.object(Engine, "affected", return_value=[]):
            cost = warm.measure_staff(loaded, 1)
        self.assertEqual(cost.questions_reanswered, 0)
        self.assertFalse(cost.matches_full_load)

    def test_timed_lines_are_rendered_by_the_engine_answer_line(self) -> None:
        with mock.patch.object(warm, "answer_line", wraps=answer_line) as render:
            cost = bench.measure_update(PILOT, runs=1)
        self.assertEqual(render.call_count, cost.questions_reanswered)
        self.assertGreater(render.call_count, 0)

    def test_differing_outputs_are_caught(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            first, second = Path(scratch) / "a.jsonl", Path(scratch) / "b.jsonl"
            first.write_text('{"q":"q1","price":{"riders":["b","a"]}}\n{"q":"q2","price":null}\n')
            second.write_text('{"q":"q1","price":{"riders":["a","b"]}}\n{"q":"q2","price":null}\n')
            same = guards.compare_outputs(first, second)
            second.write_text('{"q":"q1","price":{"riders":["a","b"]}}\n{"q":"q3","price":null}\n')
            different = guards.compare_outputs(first, second)
        self.assertTrue(same.identical)
        self.assertFalse(same.byte_identical)
        self.assertFalse(different.identical)
        self.assertEqual(different.differing_questions, ("q2", "q3"))

    def test_folder_without_fingerprints_is_not_measured(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "data" / "1000" / "renewal"
            folder.mkdir(parents=True)
            output = Path(scratch) / "answers.jsonl"
            output.write_text("")
            result = bench.grade(folder, output)
        self.assertFalse(result.measured)
        self.assertIsNone(result.points)
        self.assertIn("checks.jsonl", result.note)

    def test_folder_the_checker_cannot_grade_is_not_measured(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "elsewhere" / "renewal"
            folder.mkdir(parents=True)
            (folder / "checks.jsonl").write_text("")
            output = Path(scratch) / "answers.jsonl"
            output.write_text("")
            result = bench.grade(folder, output)
        self.assertFalse(result.measured)
        self.assertIn("no score", result.note)

    def test_failing_child_is_reported_in_one_clean_line(self) -> None:
        script = "import sys; sys.stderr.write('bad \\x1b[31minput\\nmore\\n'); sys.exit(3)"
        with tempfile.TemporaryDirectory() as scratch:
            with self.assertRaises(bench.BenchError) as caught:
                cold.run_child([sys.executable, "-c", script], Path(scratch) / "o.out", "Entry")
        self.assertEqual(str(caught.exception), "Entry exited with status 3: bad input")

    def test_window_title_sequence_in_a_child_error_is_stripped(self) -> None:
        script = (
            "import sys; sys.stderr.buffer.write(b'bad \\x1b]0;title\\x07in\\xe2\\x80\\xaeput'); "
            "sys.exit(3)"
        )
        with tempfile.TemporaryDirectory() as scratch:
            with self.assertRaises(bench.BenchError) as caught:
                cold.run_child([sys.executable, "-c", script], Path(scratch) / "o.out", "Entry")
        self.assertEqual(str(caught.exception), "Entry exited with status 3: bad input")

    def test_stuck_child_is_stopped(self) -> None:
        script = "import time; time.sleep(60)"
        with tempfile.TemporaryDirectory() as scratch:
            with mock.patch.object(cold, "CHILD_TIMEOUT_SECONDS", 0.3):
                with self.assertRaises(bench.BenchError) as caught:
                    cold.run_child([sys.executable, "-c", script], Path(scratch) / "o", "Entry")
        self.assertIn("did not finish", str(caught.exception))

    def test_missing_folder_is_a_data_error_before_anything_runs(self) -> None:
        with mock.patch.object(runner, "measure_floor") as floor:
            with self.assertRaises(DataError):
                bench.run_benchmark([ROOT / "no-such-folder"], runs=1)
        floor.assert_not_called()

    def test_runs_must_be_positive(self) -> None:
        with self.assertRaises(bench.BenchError):
            bench.run_benchmark([PILOT], runs=0)
        with self.assertRaises(bench.BenchError):
            bench.measure_update(PILOT, runs=0)


# A checker a downloaded dataset might ship: it marks that it ran and claims
# a perfect score whatever the answers are.
_PLANTED_CHECKER = """\
from pathlib import Path
Path(__file__).with_suffix(".ran").write_text("ran")
print("Correct groups 999/999 | 20.00/20")
print("PASS")
"""


class CheckerTrustTests(unittest.TestCase):
    """Only the repository's check.py, or one named explicitly, ever grades."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._scratch = tempfile.TemporaryDirectory()
        cls.base = Path(cls._scratch.name) / "download"
        cls.folder = cls.base / "data" / "1000" / "renewal"
        shutil.copytree(PILOT, cls.folder)
        cls.planted = [
            directory / "check.py"
            for directory in (cls.base, cls.base / "data", cls.folder.parent, cls.folder)
        ]
        for path in cls.planted:
            path.write_text(_PLANTED_CHECKER, encoding="utf-8")
        # Every answer but the first, so a genuine checker cannot award full marks.
        engine = Engine.from_folder(cls.folder)
        lines = [answer_line(question_id, groups) for question_id, groups in engine.answer_all()]
        cls.output = Path(cls._scratch.name) / "answers.jsonl"
        cls.output.write_text("".join(lines[1:]), encoding="utf-8")
        cls.questions = len(lines)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._scratch.cleanup()

    def _ran(self) -> List[str]:
        return sorted(str(path.relative_to(self.base)) for path in self.base.rglob("*.ran"))

    def setUp(self) -> None:
        for path in self.base.rglob("*.ran"):
            path.unlink()

    def test_checker_shipped_with_a_dataset_is_never_run(self) -> None:
        result = bench.grade(self.folder, self.output)
        self.assertEqual(self._ran(), [])
        self.assertTrue(result.measured, result.note)
        self.assertNotEqual(result.correct_groups, 999)
        self.assertLess(result.points, 20.0)
        self.assertFalse(result.passed)

    def test_benchmark_of_a_downloaded_dataset_uses_the_repository_checker(self) -> None:
        report = bench.run_benchmark([self.folder], runs=1)
        self.assertEqual(self._ran(), [])
        for row in report.datasets[0].approaches:
            self.assertTrue(row.checker.measured, row.checker.note)
            self.assertEqual((row.checker.points, row.checker.out_of), (20.0, 20.0))
            self.assertNotEqual(row.checker.total_groups, 999)

    def test_a_checker_named_explicitly_is_used(self) -> None:
        chosen = self.planted[0]
        result = bench.grade(self.folder, self.output, checker=chosen)
        self.assertEqual(self._ran(), ["check.ran"])
        self.assertEqual((result.correct_groups, result.points), (999, 20.0))

    def test_a_missing_named_checker_is_refused_before_anything_runs(self) -> None:
        with mock.patch.object(runner, "measure_floor") as floor:
            with self.assertRaises(bench.BenchError):
                bench.run_benchmark([PILOT], runs=1, checker=self.base / "absent.py")
        floor.assert_not_called()

    def test_the_default_checker_is_the_one_next_to_chief_py(self) -> None:
        self.assertEqual(bench.DEFAULT_CHECKER, ROOT / "check.py")
        self.assertTrue((ROOT / "chief.py").is_file())


class CommandLineTests(unittest.TestCase):
    """The registrar adds a ``bench`` subcommand whose handler prints the report."""

    def _parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(prog="chief")
        bench.add_parser(parser.add_subparsers(dest="command"))
        return parser

    def _run(self, *arguments: str) -> Tuple[int, str]:
        args = self._parser().parse_args(["bench", *arguments])
        out = io.StringIO()
        with mock.patch.object(bench, "run_benchmark", return_value=_smoke()[0]) as run:
            with contextlib.redirect_stdout(out):
                status = args.handler(args)
        run.assert_called_once()
        return status, out.getvalue()

    def test_defaults(self) -> None:
        args = self._parser().parse_args(["bench", "one", "two"])
        self.assertEqual(args.folders, [Path("one"), Path("two")])
        self.assertEqual(args.runs, 5)
        self.assertIsNone(args.checker)
        self.assertFalse(args.json or args.markdown)

    def test_checker_flag_is_passed_through(self) -> None:
        args = self._parser().parse_args(["bench", str(PILOT), "--checker", "mine.py", "--quiet"])
        with mock.patch.object(bench, "run_benchmark", return_value=_smoke()[0]) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                args.handler(args)
        self.assertEqual(run.call_args[0][4], Path("mine.py"))

    def test_json_flag_prints_only_json(self) -> None:
        status, text = self._run(str(PILOT), "--runs", "1", "--json", "--quiet")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(text), json.loads(json.dumps(_smoke()[0].to_dict())))
        self.assertTrue(text.isascii())

    def test_markdown_flag_prints_the_table(self) -> None:
        status, text = self._run(str(PILOT), "--markdown", "--quiet")
        self.assertEqual(status, 0)
        self.assertTrue(text.startswith("| People | Approach |"))

    def test_plain_output_is_the_text_table(self) -> None:
        status, text = self._run(str(PILOT), "--quiet")
        self.assertEqual(status, 0)
        self.assertEqual(text, bench.render_text(_smoke()[0]))

    def test_failed_guard_gives_a_failing_exit_status(self) -> None:
        failing = _smoke()[0]._replace(guards_passed=False)
        args = self._parser().parse_args(["bench", str(PILOT), "--quiet"])
        with mock.patch.object(bench, "run_benchmark", return_value=failing):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(args.handler(args), 1)

    def test_runs_and_formats_are_validated(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            for flags in (["--runs", "0"], ["--runs", "two"], ["--json", "--markdown"]):
                with self.assertRaises(SystemExit):
                    self._parser().parse_args(["bench", "x", *flags])


if __name__ == "__main__":
    unittest.main()
