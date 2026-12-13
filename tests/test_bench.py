"""Benchmark harness: units, deterministic record selection, guards and a smoke run."""

from __future__ import annotations

import argparse
import contextlib
import functools
import io
import json
import random
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

from chief import bench
from chief.bench import RecordRef
from chief.engine import Engine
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
        rounds = bench._rounds(self.sample)
        self.assertEqual(sorted(ref for batch in rounds for ref in batch), sorted(self.sample))
        for batch in rounds:
            rooms = [(ref.org, ref.room) for ref in batch]
            self.assertEqual(len(set(rooms)), len(rooms))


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
            if hasattr(bench.os, "wait4"):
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
        self.assertIn("peak_mib", data["interpreter_floor"])

    def test_markdown_is_the_submission_table(self) -> None:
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
        self.assertEqual({line.count("|") for line in lines[:4]}, {7})
        text = "\n".join(lines)
        for word in ("Machine:", "CPUs", "Python", "Runs: 1", "ru_maxrss", "os.wait4"):
            self.assertIn(word, text)

    def test_text_names_every_figure(self) -> None:
        text = bench.render_text(self.report)
        for word in ("Baseline", "Entry", "Peak MiB", "After one update", "Replay", "Floor:"):
            self.assertIn(word, text)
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
        self.assertIn("x1y", text)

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

    def test_differing_outputs_are_caught(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            first, second = Path(scratch) / "a.jsonl", Path(scratch) / "b.jsonl"
            first.write_text('{"q":"q1","price":{"riders":["b","a"]}}\n{"q":"q2","price":null}\n')
            second.write_text('{"q":"q1","price":{"riders":["a","b"]}}\n{"q":"q2","price":null}\n')
            same = bench._compare_outputs(first, second)
            second.write_text('{"q":"q1","price":{"riders":["a","b"]}}\n{"q":"q3","price":null}\n')
            different = bench._compare_outputs(first, second)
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
                bench._run_child([sys.executable, "-c", script], Path(scratch) / "o.out", "Entry")
        self.assertEqual(str(caught.exception), "Entry exited with status 3: bad input")

    def test_stuck_child_is_stopped(self) -> None:
        script = "import time; time.sleep(60)"
        with tempfile.TemporaryDirectory() as scratch:
            with mock.patch.object(bench, "_CHILD_TIMEOUT_SECONDS", 0.3):
                with self.assertRaises(bench.BenchError) as caught:
                    bench._run_child([sys.executable, "-c", script], Path(scratch) / "o", "Entry")
        self.assertIn("did not finish", str(caught.exception))

    def test_missing_folder_is_a_data_error_before_anything_runs(self) -> None:
        with mock.patch.object(bench, "_measure_floor") as floor:
            with self.assertRaises(DataError):
                bench.run_benchmark([ROOT / "no-such-folder"], runs=1)
        floor.assert_not_called()

    def test_runs_must_be_positive(self) -> None:
        with self.assertRaises(bench.BenchError):
            bench.run_benchmark([PILOT], runs=0)
        with self.assertRaises(bench.BenchError):
            bench.measure_update(PILOT, runs=0)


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
        self.assertFalse(args.json or args.markdown)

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
