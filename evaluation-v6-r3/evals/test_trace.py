"""Offline evidence and observed controller actions are independent."""

from pathlib import Path
import tempfile
import unittest
from grade import CASES, trace, grade


def run(action, nxt, exit=0):
    return dict(kind="run", case="P1", action=action, next=nxt, exit=exit)


def read_section(label):
    return dict(kind="read", case="P1", section=label, sha256="section hash")


class TraceTests(unittest.TestCase):
    def test_unobserved_answer_only(self):
        with tempfile.TemporaryDirectory() as d:
            result = grade(CASES["P1"], Path(d), "23.40")
        self.assertTrue(result["exact_answer"])
        self.assertIsNone(result["read"])
        self.assertIsNone(result["apply"]["rate"])
        self.assertFalse(result["rules"]["bound"])

    def test_one_early_read_is_not_five_stage_loading(self):
        case = CASES["P1"]
        events = [
            read_section(s) for group in case["expected_behavior"]["read_before"].values() for s in group
        ]
        timeline = trace(case, events)
        self.assertEqual(timeline["read"]["passed"], 1)
        self.assertIn("verify:verify", timeline["missing"])
        self.assertFalse(timeline["ordered"])

    def test_failed_verify_followed_by_finalization(self):
        stages = ["start", "collect", "resolve", "verify", "finalize", "done"]
        events = [run(a, b) for a, b in zip(stages, stages[1:])]
        self.assertTrue(trace(CASES["P1"], events)["ordered"])
        events[-2] = run("verify", "verify", 2)
        self.assertFalse(trace(CASES["P1"], events)["ordered"])

    def test_other_case_cannot_supply_events(self):
        self.assertFalse(trace(CASES["P2"], [run("start", "collect")])["ordered"])

    def test_status_cannot_jump(self):
        self.assertFalse(trace(CASES["P1"], [run("status", "done")])["ordered"])

    def test_rollback_and_resumption(self):
        events = [
            run("start", "collect"),
            run("collect", "resolve"),
            run("resolve", "verify"),
            run("verify", "verify", 2),
            run("status", "resolve"),
            run("resolve", "verify"),
            run("verify", "finalize"),
            run("finalize", "done"),
        ]
        self.assertTrue(trace(CASES["P1"], events)["ordered"])
