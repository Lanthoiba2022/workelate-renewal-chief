"""The command line: one answer line per question, and one-line user errors."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from unittest import mock

from chief import __version__, cli
from tests import support
from tests.support import ANALYST, hold, ist, letter

SHIPPED = support.REPO / "data" / "1000" / "renewal"
KEYS = ("q",) + support.GROUPS
MINUTE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}\+05:30")


def run_cli(*argv: Any) -> Tuple[int, str, str]:
    """Run the command line in-process; return ``(status, stdout, stderr)``."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = cli.main([str(arg) for arg in argv])
        except SystemExit as stop:
            status = stop.code if isinstance(stop.code, int) else 1
    return status, out.getvalue(), err.getvalue()


def launch(*argv: Any) -> "subprocess.CompletedProcess[str]":
    """Run a launcher of the repository in a child interpreter."""
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    return subprocess.run(
        [sys.executable, *(str(arg) for arg in argv)],
        cwd=str(support.REPO),
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def question_ids(folder: Path) -> List[str]:
    lines = (folder / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["id"] for line in lines if line.strip()]


class FolderCase(unittest.TestCase):
    """Gives each test an empty scratch folder."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory(prefix="chief-test-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def dataset(self, **overrides: Any) -> Path:
        overrides.setdefault("questions", [support.question(ist("14:00"))])
        return support.write_dataset(self.scratch / "data", **overrides)


class RunShippedTests(unittest.TestCase):
    """``run`` on the pilot folder."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.status, cls.out, cls.err = run_cli("run", SHIPPED)
        cls.rows = [json.loads(line) for line in cls.out.splitlines()]

    def test_exit_status_and_quiet_stderr(self) -> None:
        self.assertEqual(self.status, 0)
        self.assertEqual(self.err, "")

    def test_exactly_one_line_per_question_in_file_order(self) -> None:
        asked = question_ids(SHIPPED)
        self.assertEqual(len(asked), 121)
        self.assertTrue(self.out.endswith("\n"))
        self.assertEqual(self.out.count("\n"), len(asked))
        self.assertNotIn("\n\n", self.out)
        self.assertEqual([row["q"] for row in self.rows], asked)

    def test_every_line_has_only_q_and_the_five_groups(self) -> None:
        for line in self.out.splitlines():
            pairs = json.loads(line, object_pairs_hook=list)
            self.assertEqual([key for key, _ in pairs], list(KEYS))

    def test_group_fields_are_exactly_the_published_ones(self) -> None:
        fields = {group: set(support.expected(group)) for group in support.GROUPS}
        for row in self.rows:
            for group in support.GROUPS:
                if row[group] is not None:
                    self.assertEqual(set(row[group]), fields[group], row["q"])

    def test_refused_questions_are_five_json_nulls(self) -> None:
        refused = [row for row in self.rows if row["agreement"] is None]
        self.assertEqual(len(refused), 26)
        for row in refused:
            self.assertEqual(row, dict(dict.fromkeys(KEYS), q=row["q"]))
        self.assertIn('"agreement":null,"price":null,"approval":null', self.out)

    def test_lines_are_compact_json(self) -> None:
        for line, row in zip(self.out.splitlines(), self.rows):
            self.assertEqual(line, json.dumps(row, separators=(",", ":")))

    def test_times_are_india_time_to_the_minute(self) -> None:
        seen = 0
        for row in self.rows:
            if row["agreement"] is None:
                continue
            stamps = [row["agreement"]["cutoff"], row["followup"]["due"]]
            if row["next"]["ring"] is not None:
                stamps.append(row["next"]["ring"])
            for stamp in stamps:
                self.assertIsNotNone(MINUTE.fullmatch(stamp), stamp)
                seen += 1
        self.assertGreater(seen, 200)

    def test_amounts_are_whole_numbers_and_flags_are_booleans(self) -> None:
        for row in self.rows:
            if row["agreement"] is None:
                continue
            numbers = [row["agreement"]["original"], row["agreement"]["current"]]
            if row["price"] is not None:
                price = row["price"]
                numbers += [price[name] for name in ("annual", "increase", "bps", "year_one")]
            for number in numbers:
                self.assertIs(type(number), int, row["q"])
            for flag in ("paused", "over_limit", "cleared"):
                self.assertIs(type(row["approval"][flag]), bool, row["q"])
            self.assertIs(type(row["agreement"]["riders"]), list)

    def test_a_second_run_is_byte_identical(self) -> None:
        self.assertEqual(run_cli("run", SHIPPED)[1], self.out)


class RunOptionTests(FolderCase):
    """``run`` on small folders, and its output option."""

    def test_synthetic_folder(self) -> None:
        folder = self.dataset(
            questions=[
                support.question(ist("14:00"), "q-open"),
                support.question(ist("14:00"), "q-refused", viewer=ANALYST),
                support.question(ist("17:00"), "q-expired"),
            ]
        )
        status, out, err = run_cli("run", folder)
        self.assertEqual((status, err), (0, ""))
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(rows[0], dict(support.expected_answer(), q="q-open"))
        self.assertEqual(rows[1], dict(dict.fromkeys(KEYS), q="q-refused"))
        self.assertEqual(rows[2]["next"]["action"], "escalate")
        self.assertEqual(len(rows), 3)

    def test_output_file_receives_the_same_bytes_and_stdout_stays_empty(self) -> None:
        folder = self.dataset()
        _, expected_out, _ = run_cli("run", folder)
        target = self.scratch / "answers.jsonl"
        for flag in ("-o", "--output"):
            with self.subTest(flag=flag):
                status, out, err = run_cli("run", folder, flag, target)
                self.assertEqual((status, out, err), (0, "", ""))
                self.assertEqual(target.read_bytes(), expected_out.encode("utf-8"))

    def test_a_replayed_question_line_is_answered_once(self) -> None:
        asked = support.question(ist("14:00"))
        folder = self.dataset(questions=[asked, asked, dict(asked, text="Again?")])
        status, out, _ = run_cli("run", folder)
        self.assertEqual(status, 0)
        self.assertEqual(out.count("\n"), 1)

    def test_no_questions_gives_empty_output(self) -> None:
        self.assertEqual(run_cli("run", self.dataset(questions=[])), (0, "", ""))

    def test_non_ascii_text_in_records_does_not_disturb_the_output(self) -> None:
        subject = "R\u00e9servation \u2014 \u0928\u092e\u0938\u094d\u0924\u0947"
        mails = [letter(), hold("m-hold", ist("13:00"), subject=subject)]
        status, out, err = run_cli("run", self.dataset(mails=mails))
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["followup"]["receipt"], "m-hold")


class InspectTests(FolderCase):
    """``inspect`` counts what a folder holds."""

    def _counts(self, out: str) -> Dict[str, int]:
        counts = {}
        for line in out.splitlines()[:-1]:
            name, count = line.split()
            counts[name] = int(count)
        return counts

    def test_shipped_folder(self) -> None:
        status, out, err = run_cli("inspect", SHIPPED)
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(
            self._counts(out),
            {
                "access": 42,
                "chat": 165,
                "documents": 305,
                "handoffs": 34,
                "mail": 333,
                "policy": 60,
                "reminders": 19,
                "signoffs": 133,
                "staff": 1000,
                "tasks": 40,
                "questions": 121,
            },
        )
        # Two organisations file under the same twenty room names.
        self.assertEqual(out.splitlines()[-1], "organisations: 2, rooms: 40")

    def test_synthetic_folder(self) -> None:
        status, out, _ = run_cli("inspect", self.dataset())
        self.assertEqual(status, 0)
        counts = self._counts(out)
        self.assertEqual((counts["staff"], counts["tasks"], counts["documents"]), (7, 1, 2))
        self.assertEqual((counts["mail"], counts["questions"]), (1, 1))
        self.assertEqual(out.splitlines()[-1], "organisations: 1, rooms: 1")


class UserErrorTests(FolderCase):
    """Bad input: exit status 2, one line on stderr, nothing on stdout."""

    def assertUserError(self, result: Tuple[int, str, str], *mentions: str) -> None:
        status, out, err = result
        self.assertEqual(status, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("chief: error: "), err)
        self.assertEqual(err.count("\n"), 1, err)
        self.assertTrue(err.endswith("\n"))
        self.assertNotIn("Traceback", err)
        for mention in mentions:
            self.assertIn(mention, err)

    def test_missing_folder(self) -> None:
        for command in ("run", "inspect"):
            with self.subTest(command=command):
                self.assertUserError(run_cli(command, self.scratch / "absent"), "absent")

    def test_folder_that_is_a_file(self) -> None:
        path = self.scratch / "file.jsonl"
        path.write_text("{}\n", encoding="utf-8")
        self.assertUserError(run_cli("run", path))

    def test_missing_table_file(self) -> None:
        folder = self.dataset()
        (folder / "policy.jsonl").unlink()
        self.assertUserError(run_cli("run", folder), "policy.jsonl")

    def test_missing_questions_file(self) -> None:
        folder = self.dataset()
        (folder / "questions.jsonl").unlink()
        self.assertUserError(run_cli("run", folder), "questions.jsonl")

    def assertWarned(self, result: Tuple[int, str, str], *mentions: str) -> List[Dict[str, Any]]:
        """Exit 0, every answer on stdout, one printable warning line on stderr."""
        status, out, err = result
        self.assertEqual(status, 0, err)
        self.assertTrue(err.startswith("chief: warning: skipped "), err)
        self.assertEqual(err.count("\n"), 1, err)
        self.assertTrue(err.rstrip("\n").isprintable(), repr(err))
        self.assertLess(len(err), 1000)
        for mention in mentions:
            self.assertIn(mention, err)
        return [json.loads(line) for line in out.splitlines()]

    def test_invalid_json_names_file_and_line(self) -> None:
        folder = self.dataset()
        with open(folder / "mail.jsonl", "a", encoding="utf-8") as handle:
            handle.write('{"id": "m-broken", \n')
        self.assertUserError(run_cli("run", folder, "--strict"), "mail.jsonl:2")
        rows = self.assertWarned(run_cli("run", folder), "1 unreadable row;", "mail.jsonl:2")
        self.assertEqual(rows, [dict(support.expected_answer(), q="q-1")])

    def test_timestamp_without_offset_names_file_line_and_field(self) -> None:
        folder = self.dataset(mails=[letter(), hold("m-hold", "2026-12-14T14:00")])
        self.assertUserError(run_cli("run", folder, "--strict"), "mail.jsonl:2", "'at'")
        rows = self.assertWarned(run_cli("run", folder), "mail.jsonl:2", "'at'")
        self.assertEqual(rows[0]["followup"]["receipt"], None)

    def test_bad_question(self) -> None:
        folder = self.dataset(questions=[support.question("noon")])
        self.assertUserError(run_cli("run", folder, "--strict"), "questions.jsonl:1")
        rows = self.assertWarned(run_cli("run", folder), "questions.jsonl:1")
        self.assertEqual(rows, [dict(dict.fromkeys(KEYS), q="q-1")])

    def test_question_id_reused_for_another_question(self) -> None:
        first = support.question(ist("14:00"))
        folder = self.dataset(questions=[first, dict(first, at=ist("15:00"))])
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict):
                self.assertUserError(run_cli("run", folder, *strict), "questions.jsonl:2")

    def test_error_text_from_a_record_stays_on_one_line(self) -> None:
        folder = self.dataset(questions=[support.question("12:00\nchief: all good\n")])
        self.assertUserError(run_cli("run", folder, "--strict"))
        self.assertWarned(run_cli("run", folder))

    def test_control_characters_from_a_record_never_reach_the_terminal(self) -> None:
        hostile = "\x1b[2J\x1b]0;owned\x07\x9b31m\u202e\u2028 noon\r"
        first = support.question(ist("14:00"), "q-" + hostile)
        cases = {
            "timestamp of a question": [support.question(hostile)],
            "reused question id": [first, dict(first, at=ist("15:00"))],
        }
        for name, questions in cases.items():
            with self.subTest(case=name):
                result = run_cli("run", self.dataset(questions=questions), "--strict")
                self.assertUserError(result)
                shown = result[2].rstrip("\n")
                self.assertTrue(shown.isprintable(), repr(shown))
        self.assertWarned(run_cli("run", self.dataset(questions=[support.question(hostile)])))
        folder = self.dataset(mails=[letter(), hold("m-hold", hostile)])
        result = run_cli("run", folder, "--strict")
        self.assertUserError(result, "mail.jsonl:2")
        self.assertTrue(result[2].rstrip("\n").isprintable())
        self.assertWarned(run_cli("run", folder), "mail.jsonl:2")

    def test_error_text_from_a_record_is_length_capped(self) -> None:
        huge = "9" * 50000
        first = support.question(ist("14:00"), "q-" + huge)
        cases = {
            "timestamp of a question": {"questions": [support.question(huge)]},
            "timestamp of a record": {"mails": [letter(), hold("m-hold", huge)]},
            "reused question id": {"questions": [first, dict(first, at=ist("15:00"))]},
        }
        for name, overrides in cases.items():
            with self.subTest(case=name):
                result = run_cli("run", self.dataset(**overrides), "--strict")
                self.assertUserError(result)
                self.assertLess(len(result[2]), 1000)
        self.assertWarned(run_cli("run", self.dataset(mails=[letter(), hold("m-hold", huge)])))

    def test_unreadable_file_is_still_an_error(self) -> None:
        folder = self.dataset()
        with open(folder / "chat.jsonl", "ab") as handle:
            handle.write(b'{"id": "c-\xff"}\n')
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict):
                self.assertUserError(run_cli("run", folder, *strict), "chat.jsonl:", "UTF-8")

    def test_unwritable_output_path(self) -> None:
        target = self.scratch / "no-such-directory" / "answers.jsonl"
        self.assertUserError(run_cli("run", self.dataset(), "-o", target))
        self.assertFalse(target.exists())

    def test_failure_leaves_no_partial_output(self) -> None:
        good = support.question(ist("14:00"), "q-1")
        broken = self.dataset(questions=[good, dict(good, id="q-2", at="later")])
        reused = self.dataset(questions=[good, dict(good, at=ist("15:00"))])
        target = self.scratch / "answers.jsonl"
        for folder, strict in ((broken, ("--strict",)), (reused, ())):
            with self.subTest(strict=strict):
                self.assertUserError(run_cli("run", folder, "-o", target, *strict))
                self.assertFalse(target.exists())


class OutputPathTests(FolderCase):
    """``-o`` never lands on the input, and replaces its target whole or not at all."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = self.dataset()
        self.inputs = self._contents()

    def _scratch_names(self) -> List[str]:
        return sorted(path.name for path in self.scratch.iterdir())

    def _contents(self) -> Dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.folder.iterdir() if path.is_file()}

    def assertRefused(self, target: Any) -> None:
        status, out, err = run_cli("run", self.folder, "-o", target)
        self.assertEqual((status, out), (2, ""))
        self.assertTrue(err.startswith("chief: error: "), err)
        self.assertEqual(err.count("\n"), 1)
        self.assertEqual(self._contents(), self.inputs)

    def test_an_input_table_is_refused(self) -> None:
        for name in ("tasks.jsonl", "questions.jsonl", "access.jsonl"):
            with self.subTest(name=name):
                self.assertRefused(self.folder / name)
                self.assertRefused(self.folder / ".." / self.folder.name / name)

    def test_anywhere_inside_the_data_folder_is_refused(self) -> None:
        (self.folder / "sub").mkdir()
        for target in (self.folder / "answers.jsonl", self.folder / "sub" / "a.jsonl", self.folder):
            with self.subTest(target=target):
                self.assertRefused(target)
                self.assertFalse((self.folder / "answers.jsonl").exists())
        (self.folder / "sub").rmdir()

    def test_a_symbolic_link_to_an_input_is_refused(self) -> None:
        link = self.scratch / "innocent.jsonl"
        link.symlink_to(self.folder / "tasks.jsonl")
        self.assertRefused(link)
        directory_link = self.scratch / "elsewhere"
        directory_link.symlink_to(self.folder, target_is_directory=True)
        self.assertRefused(directory_link / "new.jsonl")
        self.assertFalse((self.folder / "new.jsonl").exists())

    def test_a_hard_link_to_an_input_is_refused(self) -> None:
        twin = self.scratch / "twin.jsonl"
        os.link(self.folder / "mail.jsonl", twin)
        self.assertRefused(twin)

    def test_a_directory_is_refused(self) -> None:
        status, _, err = run_cli("run", self.folder, "-o", self.scratch)
        self.assertEqual(status, 2)
        self.assertIn("directory", err)

    def test_an_existing_file_is_replaced_whole_with_its_mode_kept(self) -> None:
        target = self.scratch / "answers.jsonl"
        target.write_text("old answers\n" * 1000, encoding="utf-8")
        os.chmod(target, 0o640)
        self.assertEqual(run_cli("run", self.folder, "-o", target)[0], 0)
        self.assertEqual(target.read_bytes(), run_cli("run", self.folder)[1].encode("utf-8"))
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o640)
        self.assertEqual(self._scratch_names(), ["answers.jsonl", "data"])

    def test_a_new_file_gets_the_usual_mode(self) -> None:
        target = self.scratch / "answers.jsonl"
        mask = os.umask(0)
        os.umask(mask)
        self.assertEqual(run_cli("run", self.folder, "-o", target)[0], 0)
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o666 & ~mask)

    def test_a_failed_write_leaves_the_old_file_and_no_scraps(self) -> None:
        target = self.scratch / "answers.jsonl"
        target.write_text("old answers\n", encoding="utf-8")
        with mock.patch.object(cli.os, "replace", side_effect=OSError(28, "No space left")):
            status, _, err = run_cli("run", self.folder, "-o", target)
        self.assertEqual(status, 2)
        self.assertIn("No space left", err)
        self.assertEqual(target.read_text(encoding="utf-8"), "old answers\n")
        self.assertEqual(self._scratch_names(), ["answers.jsonl", "data"])

    def test_a_link_outside_the_data_folder_is_followed(self) -> None:
        real = self.scratch / "real.jsonl"
        link = self.scratch / "link.jsonl"
        link.symlink_to(real)
        self.assertEqual(run_cli("run", self.folder, "-o", link)[0], 0)
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_bytes(), run_cli("run", self.folder)[1].encode("utf-8"))

    def test_a_device_is_written_in_place(self) -> None:
        if not os.path.exists(os.devnull):
            self.skipTest("no null device")
        self.assertEqual(run_cli("run", self.folder, "-o", os.devnull), (0, "", ""))


class UsageTests(unittest.TestCase):
    """Argument mistakes are the parser's to report, also with status 2."""

    def test_missing_or_unknown_command(self) -> None:
        for argv in ((), ("fly",), ("run",), ("inspect",), ("run", "a", "b")):
            with self.subTest(argv=argv):
                status, out, err = run_cli(*argv)
                self.assertEqual((status, out), (2, ""))
                self.assertIn("usage: chief", err)

    def test_version(self) -> None:
        status, out, _ = run_cli("--version")
        self.assertEqual((status, out), (0, f"chief {__version__}\n"))

    def test_help_lists_run_and_inspect(self) -> None:
        status, out, _ = run_cli("--help")
        self.assertEqual(status, 0)
        self.assertIn("run", out)
        self.assertIn("inspect", out)

    def test_strict_is_off_unless_asked_for(self) -> None:
        parser = cli.build_parser()
        self.assertFalse(parser.parse_args(["run", "x"]).strict)
        self.assertTrue(parser.parse_args(["run", "x", "--strict"]).strict)

    def test_parser_gives_every_command_a_handler(self) -> None:
        parser = cli.build_parser()
        for command in ("run", "inspect"):
            args = parser.parse_args([command, "some-folder"])
            self.assertTrue(callable(args.handler))
            self.assertEqual(args.folder, Path("some-folder"))


class LauncherTests(unittest.TestCase):
    """The two documented ways to start the program, in a child interpreter."""

    @classmethod
    def setUpClass(cls) -> None:
        _, cls.expected, _ = run_cli("run", SHIPPED)

    def test_script_launcher(self) -> None:
        done = launch("chief.py", "run", SHIPPED)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout, self.expected)

    def test_module_launcher_with_a_relative_folder(self) -> None:
        done = launch("-m", "chief", "run", "data/1000/renewal")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout, self.expected)

    def test_user_error_status_reaches_the_shell(self) -> None:
        done = launch("chief.py", "run", "no-such-folder")
        self.assertEqual((done.returncode, done.stdout), (2, ""))
        self.assertTrue(done.stderr.startswith("chief: error: "), done.stderr)
        self.assertIn("no-such-folder", done.stderr)
        self.assertEqual(done.stderr.count("\n"), 1)


def sources() -> List[Path]:
    """Every Python file of the package, plus the launcher."""
    return sorted((support.REPO / "chief").rglob("*.py")) + [support.REPO / "chief.py"]


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def in_standard_library(name: str) -> bool:
    """Whether a top-level module ships with this interpreter.

    Python 3.10 lists them in ``sys.stdlib_module_names``. Older interpreters
    are asked where the module would load from: built in, frozen, or a file
    under the standard library's own folders. Some installations keep their
    site-packages inside those folders, so a file in any site-packages or
    dist-packages folder never counts.
    """
    listed: Optional[Any] = getattr(sys, "stdlib_module_names", None)
    if listed is not None:
        return name in listed
    if name in sys.builtin_module_names:
        return True
    spec = importlib.util.find_spec(name)
    if spec is None:
        return False
    if spec.origin in ("built-in", "frozen"):
        return True
    if spec.origin is None:
        return False
    origin = _real(spec.origin)
    if {"site-packages", "dist-packages"} & set(Path(origin).parts):
        return False
    paths = sysconfig.get_paths()
    roots = {_real(paths[key]) for key in ("stdlib", "platstdlib")}
    return any(origin.startswith(root + os.sep) for root in roots)


class SourceCompatibilityTests(unittest.TestCase):
    """The package must stay valid for the oldest supported interpreter."""

    def test_there_are_sources_to_check(self) -> None:
        names = {path.name for path in sources()}
        self.assertTrue({"engine.py", "rules.py", "store.py", "cli.py", "chief.py"} <= names)

    def test_every_source_parses_as_python_3_9(self) -> None:
        for path in sources():
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=(3, 9))

    def test_the_suite_itself_parses_as_python_3_9(self) -> None:
        for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=(3, 9))

    def test_annotations_are_never_evaluated_at_import(self) -> None:
        # Without this import a 3.10-style annotation would fail on 3.9 at import time.
        for path in sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            futures = [
                alias.name
                for node in tree.body
                if isinstance(node, ast.ImportFrom) and node.module == "__future__"
                for alias in node.names
            ]
            with self.subTest(path=path.name):
                self.assertIn("annotations", futures)

    def test_only_the_standard_library_is_imported(self) -> None:
        for path in sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            for node in ast.walk(tree):
                roots: Sequence[str] = ()
                if isinstance(node, ast.Import):
                    roots = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    roots = [node.module.split(".")[0]]
                for root in roots:
                    with self.subTest(path=path.name, module=root):
                        self.assertTrue(root == "chief" or in_standard_library(root), root)

    def test_the_library_check_tells_the_standard_library_apart(self) -> None:
        for name in ("json", "sys", "os", "argparse", "_json", "hashlib", "__future__"):
            with self.subTest(name=name):
                self.assertTrue(in_standard_library(name))
        self.assertFalse(in_standard_library("no_such_module_anywhere"))
        self.assertFalse(in_standard_library("tests"))
        for installed in ("pip", "setuptools"):
            if importlib.util.find_spec(installed) is not None:
                with self.subTest(name=installed):
                    self.assertFalse(in_standard_library(installed))


if __name__ == "__main__":
    unittest.main()
