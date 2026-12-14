"""Run with python -B -m unittest discover -s evals."""

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/financial-document-analysis/scripts"
sys.path.insert(0, str(SCRIPTS))
from validate_records import validate


def cell(doc="A", loc="p2 total", value="26", **kwargs):
    return dict(doc=doc, loc=loc, value=value, unit="USD", **kwargs)


def review(issue):
    return dict(
        id=issue["id"],
        status="resolved",
        method="source_review",
        evidence=issue["sources"],
        reason="Original rows show identical rent",
    )


def missing():
    return dict(
        status="not_found",
        note="no separate amount",
        searches=[dict(doc="A", loc="p4", query="cost", result="category only")],
    )


class Evidence(unittest.TestCase):
    def setUp(self):
        self.task = dict(
            question="Double Q1 expenses",
            periods=["Q1"],
            metrics=["cost"],
            metric_definitions={"cost": "net expenses"},
            scope="paid in Q1",
            operation="cost * 2",
            cross_check=["cost"],
            allow_gaps=False,
            output_format="integer",
        )
        self.r = dict(
            period="Q1",
            metric="cost",
            primary=cell(),
            followup=cell("B", status="found"),
            selected_id="primary",
            resolution=dict(type="matched", reason="same quarter and basis"),
        )
        self.rows = [self.r]

    def check(self, status="blocked"):
        res = validate(self.task, self.rows)
        self.assertEqual(res["status"], status, res)
        if status == "blocked":
            self.assertEqual(res["selected"], {})
        return res

    def gap(self):
        self.r.update(
            followup=dict(
                status="not_found",
                note="quarter unavailable",
                searches=[dict(doc="B", loc="notes", query="Q1", result="only full year")],
            ),
            resolution=dict(type="single_source", reason="Q1 line with unit"),
        )

    def exempt(self):
        self.task.update(cross_check=[], exemptions={"cost": "only current filing requested"})

    def test_no_default_match(self):
        self.r.pop("resolution")
        self.check()

    def test_no_empty_cross_without_reason(self):
        self.task.update(cross_check=[])
        self.check()

    def test_wrong_scale(self):
        self.r["primary"].update(raw="2600", raw_unit="cents", scale="0.1")
        self.check()
        self.r["primary"]["scale"] = "0.01"
        self.check("ready")

    def test_other_candidate_sum(self):
        self.r["followup"]["components"] = [cell("B", "gross", "30"), cell("B", "y", "-5")]
        self.check()
        self.r["followup"]["components"][1]["value"] = "-4"
        self.check("ready")

    def test_numeric_literals(self):
        self.r["primary"]["value"] = 26
        self.check()

    def test_missing_expected(self):
        self.rows = []
        self.check()

    def test_no_skipping_followup(self):
        self.r.pop("followup")
        self.check()
        self.r["followup"] = dict(status="pending")
        self.check()

    def test_gap_evidence(self):
        self.gap()
        self.check()
        self.task.update(allow_gaps=True, gap_reason="current statement is sufficient under the question")
        self.check("ready_with_limitations")
        self.r["followup"].pop("searches")
        self.check()

    def test_optional_gap_is_not_limitation(self):
        self.exempt()
        self.gap()
        v = self.check("ready")
        self.assertTrue(v["warnings"])
        self.assertFalse(v["limitations"])

    def test_unresolved(self):
        self.r["resolution"]["type"] = "unresolved"
        self.check()

    def test_conflicting_values(self):
        self.r["followup"]["value"] = "25"
        self.check()
        self.r.update(
            selected_id="followup", resolution=dict(type="corrected", reason="restatement note 2")
        )
        self.check("ready")

    def test_repeated_needs_review(self):
        self.task["periods"].append("Q2")
        b = copy.deepcopy(self.r)
        b["period"] = "Q2"
        self.rows.append(b)
        self.check()
        b["warning_reviews"] = [review(self.check()["warnings"][0])]
        self.check("ready")
        b["warning_reviews"][0]["id"] = "invalid"
        self.check()

    def test_failed_check(self):
        self.r["primary"]["checks"] = [
            dict(
                trigger="column",
                method="subtotal",
                loc="p2",
                observed="off by one",
                conclusion="recheck",
                status="unresolved",
            )
        ]
        self.check()
        self.r["primary"]["checks"][0]["status"] = "resolved"
        self.check("ready")

    def test_invalid_alternate_zero(self):
        self.r["alternatives"] = {"draft": cell("C", "p4", "0")}
        self.r["resolution"]["type"] = "scope"
        self.check()

    def test_same_report(self):
        self.r["primary"]["doc"] = "reports/./A.pdf"
        self.r["followup"]["doc"] = "reports/a.json"
        self.check()

    def test_bad_definition(self):
        self.task["metric_definitions"] = {}
        self.check()


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = Path(tmp.name)
        case = Evidence()
        case.setUp()
        self.t, self.rows = case.task, case.rows
        self.save("task", self.t)
        self.save("records", self.rows)
        self.code = self.w / "calculate.py"
        self.code.write_text(
            "import sys,json\nprint(2*int(json.load(sys.stdin)['Q1']['cost']['value']))", encoding="utf8"
        )

    def save(self, n, v):
        (self.w / (n + ".json")).write_text(json.dumps(v), encoding="utf8")

    def call(self, op, ok=True):
        script = SCRIPTS / "workflow.py"
        self.assertTrue(script.is_file(), "No stage controller to block skipping")
        p = subprocess.run(
            [sys.executable, "-B", str(script), op], cwd=self.w, capture_output=True, encoding="utf8"
        )
        self.assertEqual(p.returncode, 0 if ok else 2, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def advance(self, n=4):
        for op in ("start", "collect", "resolve", "verify", "finalize")[:n]:
            self.call(op)

    def test_no_skip(self):
        self.call("verify", False)
        self.advance(1)
        self.call("resolve", False)
        self.call("finalize", False)

    def test_collect_then_choose(self):
        self.save(
            "records", [{k: v for k, v in self.rows[0].items() if k not in ("selected_id", "resolution")}]
        )
        self.advance(2)
        self.call("resolve", False)
        self.save("records", self.rows)
        self.call("resolve")
        self.call("verify")
        self.assertEqual(self.call("finalize")["answer"], "52")
        self.assertEqual(self.call("status")["next"], "done")

    def test_evidence_change(self):
        self.advance(5)
        self.rows[0]["primary"]["loc"] = "p4"
        self.save("records", self.rows)
        self.call("finalize", False)
        self.assertEqual(self.call("status")["next"], "collect")

    def test_selection_change(self):
        self.advance()
        self.rows[0]["selected_id"] = "followup"
        self.save("records", self.rows)
        self.assertEqual(self.call("status")["next"], "resolve")
        self.call("finalize", False)

    def test_change_scope(self):
        self.advance()
        self.t["scope"] = "other"
        self.save("task", self.t)
        self.assertEqual(self.call("status")["next"], "start")

    def test_forged_validation(self):
        self.advance()
        self.save("validated", dict(status="ready", selected={}))
        self.call("finalize", False)
        self.assertEqual(self.call("status")["next"], "verify")

    def test_calculator_changed(self):
        self.advance(5)
        self.code.write_text("raise ValueError('no calculation')")
        self.assertEqual(self.call("status")["next"], "finalize")
        self.call("finalize", False)

    def test_question_changed(self):
        self.advance()
        self.t["question"] = "a different question"
        self.save("task", self.t)
        self.call("start", False)

    def test_copy_workspace(self):
        self.advance(5)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = shutil.copytree(self.w, Path(tmp.name) / "other")
        self.call("finalize", False)

    def test_calculator_mutates_records(self):
        self.advance()
        self.code.write_text("open('records.json','w').write('[]');print(26)")
        self.call("finalize", False)

    def test_result_changed(self):
        self.advance(5)
        self.save("result", {"answer": "123"})
        self.assertEqual(self.call("status")["next"], "finalize")

    def test_resume_missing_primary(self):
        self.rows[0]["primary"] = None
        self.save("records", self.rows)
        self.advance(1)
        self.call("collect", False)
        self.assertEqual(self.call("status")["next"], "collect")

    def test_worked_guide(self):
        import re

        guide = (SCRIPTS.parent / "references/verification.md").read_text(encoding="utf8")
        task, records, *_ = [
            json.loads(x) for x in re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", guide, re.S)
        ]
        self.save("task", task)
        self.save("records", records)
        program = re.search(r"\x60{3}python\n(.*?)\n\x60{3}", guide, re.S).group(1)
        self.code.write_text(program, encoding="utf8")
        self.advance()
        self.assertEqual(self.call("finalize")["answer"], "24.50%")
        self.assertEqual(self.call("rollback")["next"], "finalize")
        self.assertEqual(self.call("finalize")["answer"], "24.50%")

    def test_review_after_failed_verification(self):
        self.t["periods"].append("Q2")
        self.rows.append(dict(self.rows[0], period="Q2"))
        self.save("task", self.t)
        self.save("records", self.rows)
        self.advance(3)
        self.call("verify", False)
        self.assertEqual(json.loads((self.w / "validated.json").read_bytes())["selected"], {})
        self.call("finalize", False)
        self.rows[1]["warning_reviews"] = [review(validate(self.t, self.rows)["warnings"][0])]
        self.save("records", self.rows)
        self.assertEqual(self.call("status")["next"], "resolve")
        self.call("resolve")
        self.assertEqual(self.call("verify")["status"], "ready")

    def test_false_state_does_not_replace_validation(self):
        self.advance(1)
        self.save("validated", {"status": "ready", "selected": {"Q1": {"cost": {"value": "1"}}}})
        self.call("finalize", False)
        self.assertFalse((self.w / "result.json").exists())

    def test_duplicate_json_keys(self):
        (self.w / "task.json").write_text('{"periods":[],"periods":["Q1"]}')
        self.call("start", False)
        self.assertEqual(self.call("status")["next"], "start")

    def test_answer_only_is_not_verified(self):
        from audit import audit

        self.save("result", {"answer": "52"})
        result = audit(self.w, "52")
        self.assertFalse(result["verified"])
        self.assertFalse(result["bound"])

    def test_offline_audit_detects_stale_code(self):
        from audit import audit

        self.advance(5)
        self.assertTrue(audit(self.w, "52")["bound"])
        self.code.write_text("raise SystemExit(1)")
        self.assertFalse(audit(self.w, "52")["bound"])

    def test_stage_order_details(self):
        self.assertEqual(self.call("init")["next"], "start")
        self.advance(1)
        x = self.call("verify", False)
        self.assertEqual(
            (x["code"], x["current_stage"], x["requested_stage"]), ("STAGE_ORDER_VIOLATION", 2, 4)
        )
        self.assertEqual(self.call("status")["next"], "collect")
        self.assertEqual(self.call("init")["next"], "collect")

    def test_missing_primary_is_a_draft_not_a_number(self):
        self.rows[0].update(
            primary=missing(), selected_id=None, resolution=dict(type="unresolved", reason="missing")
        )
        self.save("records", self.rows)
        self.advance(2)
        x = self.call("resolve", False)["issues"][0]
        self.assertEqual((x["period"], x["metric"], x["repair_stage"]), ("Q1", "cost", 2))
        self.assertEqual(validate(self.t, self.rows)["status"], "blocked")
        self.call("finalize", False)

    def test_missing_primary_needs_searches(self):
        self.rows[0].update(
            primary=dict(status="not_found", note="unknown"),
            selected_id=None,
            resolution=dict(type="unresolved", reason="missing"),
        )
        self.save("records", self.rows)
        self.advance(1)
        self.call("collect", False)

    def test_pending_is_not_a_gap(self):
        self.t.update(allow_gaps=True, gap_reason="single report allowed")
        self.rows[0]["followup"] = {"status": "pending"}
        self.save("task", self.t)
        self.save("records", self.rows)
        self.advance(1)
        failure = self.call("collect", False)["issues"][0]
        self.assertEqual(failure["code"], "FOLLOWUP_PENDING")
        self.assertEqual(self.call("status")["issues"][0]["repair_stage"], 2)

    def test_direct_answer_runs_all_stages_without_calculator(self):
        from audit import audit

        self.t.update(mode="direct", operation="read Q1 cost")
        self.save("task", self.t)
        self.code.write_text("raise RuntimeError('do not run')")
        self.advance(3)
        self.call("finalize", False)
        self.call("verify")
        self.assertEqual(self.call("finalize")["answer"], "26")
        self.assertTrue(audit(self.w, "26")["bound"])
        self.assertEqual(self.call("status")["next"], "done")
        self.save("result", {"answer": "42"})
        self.assertFalse(audit(self.w, "26")["bound"])

    def test_direct_requires_one_value(self):
        self.t.update(mode="direct", periods=["Q1", "Q2"])
        self.save("task", self.t)
        self.call("start", False)

    def test_warning_evidence_not_transferable(self):
        self.t["periods"].append("Q2")
        r = copy.deepcopy(self.rows[0])
        r.update(period="Q2")
        r["primary"]["loc"] = "p5"
        self.rows.append(r)
        warning = validate(self.t, self.rows)["warnings"][0]
        r["warning_reviews"] = [review(warning)]
        self.assertEqual(validate(self.t, self.rows)["status"], "ready")
        r["primary"]["loc"] = "p7"
        self.assertEqual(validate(self.t, self.rows)["status"], "blocked")
        r["primary"]["loc"] = "p5"
        r["warning_reviews"][0]["evidence"].pop()
        self.assertEqual(validate(self.t, self.rows)["status"], "blocked")

    def test_invalid_data_returns_repair_coordinates(self):
        self.rows[0]["primary"]["raw"] = "12"
        x = validate(self.t, self.rows)["issues"][0]
        self.assertEqual((x["row"], x["metric"], x["repair_stage"]), (1, "cost", 2))
        self.assertTrue(x["code"] and x["message"])

    def test_candidate_status_cannot_disguise_pending(self):
        self.rows[0]["primary"]["status"] = "pending"
        self.assertEqual(validate(self.t, self.rows)["status"], "blocked")

    def test_unreadable_records_and_nan(self):
        self.advance(1)
        for value in ["[NaN]", "[", "null", '[{"period": [], "metric":1}]']:
            (self.w / "records.json").write_text(value)
            self.assertTrue(self.call("collect", False)["issues"])

    def test_absent_secondary_does_not_bypass_gap_policy(self):
        self.rows[0].update(
            followup=dict(missing(), searches=[dict(doc="B", loc="p2", query="cost", result="omitted")]),
            resolution=dict(type="single_source", reason="see A"),
        )
        self.save("records", self.rows)
        self.advance(2)
        self.assertEqual(self.call("resolve", False)["issues"][0]["code"], "GAP_NOT_ALLOWED")
        self.call("finalize", False)

    def test_resume_with_same_workspace(self):
        self.advance(2)
        self.assertEqual(self.call("status")["next"], "resolve")
        self.call("resolve")
        self.call("verify")
        self.assertEqual(self.call("status")["next"], "finalize")
        self.assertEqual(self.call("finalize")["answer"], "52")

    def test_malformed_task_in_standalone_cli(self):
        p = self.w / "task.json"
        p.write_text("{")
        q = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPTS / "validate_records.py"),
                str(p),
                str(self.w / "records.json"),
            ],
            capture_output=True,
        )
        self.assertEqual(q.returncode, 2)
        self.assertEqual(json.loads(q.stdout)["issues"][0]["repair_stage"], 1)

    def test_script_failure(self):
        self.code.write_text("raise ValueError('bad denominator')")
        self.advance(4)
        self.call("finalize", False)
        self.assertFalse((self.w / "result.json").exists())

    def test_direct_no_stale_report(self):
        self.t["mode"] = "direct"
        self.save("task", self.t)
        self.advance()
        self.rows[0]["primary"]["value"] = "28"
        self.save("records", self.rows)
        self.assertEqual(self.call("finalize", False)["next"], "collect")
        self.assertFalse((self.w / "result.json").exists())

    def test_scope_change_requires_reason(self):
        self.advance()
        self.t["scope"] = "Q1 after refunds"
        self.save("task", self.t)
        self.call("start", False)
        self.t["change_reason"] = "Report p2 specifies net expenses"
        self.save("task", self.t)
        self.assertEqual(self.call("start")["next"], "collect")
        state = json.loads((self.w / "workflow.json").read_bytes())
        self.assertEqual(state["changes"][0]["reason"], self.t["change_reason"])
