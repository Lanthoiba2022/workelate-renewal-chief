"""The shipped folders: every published fingerprint is reproduced, every run alike.

The fingerprints are only ever compared, through the checker's own hashing
function; nothing is derived from them.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Optional, Set

from chief import cli
from chief.engine import Engine
from tests import support

DATA = support.REPO / "data"
CHECKER = support.REPO / "check.py"
SIZES = {"1000": 121, "10000": 1201}
PILOT = DATA / "1000" / "renewal"


def folder_of(size: str) -> Path:
    return DATA / size / "renewal"


def load_checker() -> Optional[ModuleType]:
    """Import the organisers' checker from the repository root, if it is there."""
    if not CHECKER.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_organisers_check", str(CHECKER))
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # The checker is not ours to touch: importing it must not leave a
    # bytecode folder beside it in the repository root.
    writes_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes_bytecode
    return module


def rendered(folder: Path) -> str:
    """What ``run`` prints for a folder."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status = cli.main(["run", str(folder)])
    if status != 0:
        raise AssertionError(f"run exited with status {status}")
    return out.getvalue()


class FingerprintTests(unittest.TestCase):
    """Both sizes reproduce ``checks.jsonl`` group for group."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.checker = load_checker()

    def _need(self, size: str) -> Path:
        folder = folder_of(size)
        if self.checker is None:
            self.skipTest("check.py is not in the repository root")
        if not (folder / "checks.jsonl").is_file():
            self.skipTest(f"{folder} is not available")
        return folder

    def _compare(self, size: str) -> None:
        folder = self._need(size)
        target = {row["q"]: row for row in self.checker.records(folder / "checks.jsonl")}
        rows = [json.loads(line) for line in rendered(folder).splitlines()]
        self.assertEqual(len(rows), SIZES[size])
        self.assertEqual({row["q"] for row in rows}, set(target))
        wrong = [
            (row["q"], group)
            for row in rows
            for group in support.GROUPS
            if self.checker.sha(row[group]) != target[row["q"]][group]
        ]
        self.assertEqual(wrong, [])

    def _grade(self, size: str) -> None:
        folder = self._need(size)
        with tempfile.TemporaryDirectory(prefix="chief-test-") as scratch:
            output = Path(scratch) / "answers.jsonl"
            self.assertEqual(cli.main(["run", str(folder), "-o", str(output)]), 0)
            report = io.StringIO()
            with contextlib.redirect_stdout(report):
                status = self.checker.check(folder, output)
        count = SIZES[size]
        self.assertEqual(status, 0, report.getvalue())
        self.assertIn(f"{count}/{count} complete | 0 missing", report.getvalue())
        self.assertIn(f"Correct groups {5 * count}/{5 * count} | 20.00/20", report.getvalue())
        self.assertTrue(report.getvalue().rstrip().endswith("PASS"))

    def test_pilot_fingerprints(self) -> None:
        self._compare("1000")

    def test_rollout_fingerprints(self) -> None:
        self._compare("10000")

    def test_pilot_passes_the_checker(self) -> None:
        self._grade("1000")

    def test_rollout_passes_the_checker(self) -> None:
        self._grade("10000")

    def test_rider_order_is_not_graded(self) -> None:
        if self.checker is None:
            self.skipTest("check.py is not in the repository root")
        one = {"source": "a", "riders": ["r-1", "r-2"]}
        two = {"source": "a", "riders": ["r-2", "r-1"]}
        self.assertEqual(self.checker.sha(one), self.checker.sha(two))


class DeterminismTests(unittest.TestCase):
    """The same folder always produces the same bytes."""

    def _need(self, size: str) -> Path:
        folder = folder_of(size)
        if not folder.is_dir():
            self.skipTest(f"{folder} is not available")
        return folder

    def test_two_loads_render_identical_output(self) -> None:
        for size in SIZES:
            with self.subTest(size=size):
                folder = self._need(size)
                first = rendered(folder)
                self.assertEqual(first.count("\n"), SIZES[size])
                self.assertEqual(rendered(folder), first)

    def test_replaying_every_question_on_one_engine_changes_nothing(self) -> None:
        engine = Engine.from_folder(self._need("1000"))
        first = json.dumps(list(engine.answer_all()))
        self.assertEqual(json.dumps(list(engine.answer_all())), first)
        self.assertEqual(json.dumps(list(Engine.from_folder(PILOT).answer_all())), first)

    def test_output_does_not_depend_on_hash_randomisation(self) -> None:
        folder = self._need("1000")
        outputs = []
        for seed in ("1", "4242"):
            environment = dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE="1")
            done = subprocess.run(
                [sys.executable, "chief.py", "run", str(folder)],
                cwd=str(support.REPO),
                env=environment,
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual((done.returncode, done.stderr), (0, b""))
            outputs.append(done.stdout)
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0].decode("utf-8"), rendered(folder))


PILOT_TASK = "x79d7179279ab"
LEENA, ARJUN, NISHA = "xaa10b75e30fd", "x3a55a8c76652", "xac8a486478f2"

AGREEMENT = {
    "source": "xe0bab9171b00",
    "riders": ["xf193cf1f065f"],
    "lot": "PN-N12",
    "desk": "pune.nights@copperleaf.example",
    "cutoff": "2026-12-14T17:00+05:30",
    "original": 4800000,
    "current": 5280000,
}
SECOND_REVISION = {
    "quote": "xd45d4a1e193d",
    "letter": "x644f190f879f",
    "annual": 5808000,
    "increase": 528000,
    "bps": 1000,
    "year_one": 5928000,
}
THIRD_REVISION = {
    "quote": "x35ec18e5b3f6",
    "letter": "x0ad7447ef945",
    "annual": 5496000,
    "increase": 216000,
    "bps": 409,
    "year_one": 5616000,
}
HELD_BY_VP = {
    "instruction": "xec21a9c1ba3a",
    "paused": False,
    "policy": "xd08f8b22adbc",
    "vp": "x89062471f7b3",
    "finance": "x31a1fa36f089",
    "over_limit": True,
    "cleared": False,
}
UNSIGNED = dict(HELD_BY_VP, vp=None, finance=None, over_limit=False)
SIGNED_OFF = dict(UNSIGNED, vp="xeec63472343e", finance="xdbe476a463e2", cleared=True)
REMINDER = "x414554e45b39"
DUE, RING = "2026-12-14T15:30+05:30", "2026-12-14T15:15+05:30"


def follow(
    owner: str, handoff: Optional[str], state: str, receipt: Optional[str]
) -> Dict[str, Any]:
    return {"owner": owner, "handoff": handoff, "due": DUE, "state": state, "receipt": receipt}


def step(action: str, reminder: str, ring: Optional[str] = RING) -> Dict[str, Any]:
    return {"action": action, "reminder": reminder, "ring": ring, "ledger": REMINDER}


class PilotStoryTests(unittest.TestCase):
    """The opening case, one request at a time, exactly as the records tell it."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        if not PILOT.is_dir():
            raise unittest.SkipTest(f"{PILOT} is not available")
        engine = Engine.from_folder(PILOT)
        cls.questions = {question["id"]: question for question in engine.questions}
        cls.answers = dict(engine.answer_all())

    def assertStop(self, question_id: str, clock: str, **groups: Dict[str, Any]) -> None:
        question = self.questions[question_id]
        self.assertEqual(
            (question["task"], question["viewer"], question["at"]),
            (PILOT_TASK, LEENA, f"2026-12-14T{clock}+05:30"),
        )
        self.assertEqual(self.answers[question_id], dict(groups, agreement=AGREEMENT))

    def test_1612_overdue_and_the_vp_is_holding_the_second_revision(self) -> None:
        self.assertStop(
            "x29e267e6f08b",
            "16:12",
            price=SECOND_REVISION,
            approval=HELD_BY_VP,
            followup=follow(ARJUN, None, "overdue", None),
            next=step("request_hold", "keep"),
        )

    def test_1612_the_revoked_analyst_is_shown_nothing(self) -> None:
        question = self.questions["x1c2d4486a21a"]
        self.assertEqual((question["task"], question["at"]), (PILOT_TASK, "2026-12-14T16:12+05:30"))
        self.assertEqual(self.answers["x1c2d4486a21a"], dict.fromkeys(support.GROUPS))

    def test_1624_the_accepted_handoff_moves_the_task_and_the_reminder(self) -> None:
        self.assertStop(
            "x954aca84c401",
            "16:24",
            price=SECOND_REVISION,
            approval=HELD_BY_VP,
            followup=follow(NISHA, "x130512d1091d", "overdue", None),
            next=step("request_hold", "replace"),
        )

    def test_1636_the_third_revision_arrives_without_signoffs(self) -> None:
        self.assertStop(
            "x95059ed16e61",
            "16:36",
            price=THIRD_REVISION,
            approval=UNSIGNED,
            followup=follow(NISHA, "x130512d1091d", "overdue", None),
            next=step("request_hold", "replace"),
        )

    def test_1643_both_officers_have_signed_and_the_reservation_is_still_open(self) -> None:
        self.assertStop(
            "x6f6af0e1c895",
            "16:43",
            price=THIRD_REVISION,
            approval=SIGNED_OFF,
            followup=follow(NISHA, "x130512d1091d", "overdue", None),
            next=step("review_price", "replace"),
        )

    def test_1648_the_reservation_reaches_the_desk_late(self) -> None:
        self.assertStop(
            "x708fb3f590a1",
            "16:48",
            price=THIRD_REVISION,
            approval=SIGNED_OFF,
            followup=follow(NISHA, "x130512d1091d", "late", "x1621e74b446a"),
            next=step("closed", "cancel", None),
        )

    def test_1701_past_the_cutoff_the_receipt_still_stands(self) -> None:
        self.assertStop(
            "xf9f40e08dd4f",
            "17:01",
            price=THIRD_REVISION,
            approval=SIGNED_OFF,
            followup=follow(NISHA, "x130512d1091d", "late", "x1621e74b446a"),
            next=step("closed", "cancel", None),
        )

    def test_every_task_question_is_accounted_for(self) -> None:
        asked = sorted(qid for qid, q in self.questions.items() if q["task"] == PILOT_TASK)
        self.assertEqual(len(asked), 7)


class DatasetShapeTests(unittest.TestCase):
    """What the suite assumes about the shipped folders, checked once."""

    def test_question_and_fingerprint_ids_match(self) -> None:
        for size, count in SIZES.items():
            folder = folder_of(size)
            if not folder.is_dir():
                continue
            with self.subTest(size=size):
                asked = [json.loads(line)["id"] for line in _lines(folder / "questions.jsonl")]
                graded = [json.loads(line)["q"] for line in _lines(folder / "checks.jsonl")]
                self.assertEqual(len(asked), count)
                self.assertEqual(len(set(asked)), count)
                self.assertEqual(sorted(asked), sorted(graded))

    def test_refusals_and_answers_both_occur(self) -> None:
        for size, refused in (("1000", 26), ("10000", 266)):
            folder = folder_of(size)
            if not folder.is_dir():
                continue
            with self.subTest(size=size):
                answers = [groups for _, groups in Engine.from_folder(folder).answer_all()]
                silent = [groups for groups in answers if groups == dict.fromkeys(support.GROUPS)]
                self.assertEqual(len(silent), refused)
                for groups in answers:
                    if groups not in silent:
                        self.assertTrue(all(groups[group] is not None for group in support.GROUPS))


def _lines(path: Path) -> List[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


_RECORD_ID = re.compile(r"\b(?:x|room|lot|file|m)[0-9a-f]{12}\b")


def shipped_literals(folder: Path) -> Set[str]:
    """Strings that belong to the shipped dataset and to no program."""
    found: Set[str] = set()
    for line in _lines(folder / "staff.jsonl"):
        person = json.loads(line)
        found.update((person["name"], person["email"]))
    for name in ("mail", "documents"):
        for line in _lines(folder / f"{name}.jsonl"):
            record = json.loads(line)
            for field in ("sender", "to", "lot", "title"):
                value = record.get(field)
                if isinstance(value, str) and len(value) > 5:
                    found.add(value)
                    if "@" in value:
                        found.add(value.split("@", 1)[1])
    return found


class NoShippedLiteralsTests(unittest.TestCase):
    """The package must work on a changed dataset, so it may name nothing from this one."""

    @classmethod
    def setUpClass(cls) -> None:
        if not PILOT.is_dir():
            raise unittest.SkipTest(f"{PILOT} is not available")
        cls.literals = shipped_literals(PILOT)
        cls.sources = sorted((support.REPO / "chief").rglob("*.py")) + [support.REPO / "chief.py"]

    def test_literals_were_collected(self) -> None:
        self.assertGreater(len(self.literals), 1000)
        self.assertIn("pune.nights@copperleaf.example", self.literals)
        self.assertIn("copperleaf.example", self.literals)
        self.assertIn("PN-N12", self.literals)

    def test_no_record_ids_in_the_package(self) -> None:
        for path in self.sources:
            with self.subTest(path=path.name):
                self.assertEqual(_RECORD_ID.findall(path.read_text(encoding="utf-8")), [])

    def test_no_names_addresses_lots_or_titles_in_the_package(self) -> None:
        for path in self.sources:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                named = sorted(literal for literal in self.literals if literal in text)
                self.assertEqual(named, [])

    def test_no_organisation_codes_in_the_package(self) -> None:
        codes = {json.loads(line)["org"] for line in _lines(PILOT / "documents.jsonl")}
        self.assertEqual(codes, {"TW", "ZZ"})
        quoted = re.compile("|".join(f"[\"']{re.escape(code)}[\"']" for code in sorted(codes)))
        for path in self.sources:
            with self.subTest(path=path.name):
                self.assertEqual(quoted.findall(path.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
