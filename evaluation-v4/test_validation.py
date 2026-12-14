"""Local, offline contract tests. Run with python -B -m unittest discover."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent / "skills" / "financial-document-analysis"
SCRIPT = SKILL / "scripts" / "validate_records.py"


def make_task():
    return dict(periods=["A"], metrics=["part", "total"], scope="预算内",
                operation="ratio", output_format="列表", cross_check=["part", "total"],
                allow_gaps=False)


def row(metric, value):
    cell = dict(doc="a.txt", loc="table1 " + metric, value=value, unit="万元")
    return dict(period="A", metric=metric, primary=cell,
                followup=dict(cell, doc="b.txt", status="found"), selected_id="primary")


def save(folder, name, data):
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def check(folder):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), "task.json", "records.json",
                           "--out", "validated.json"], cwd=folder, capture_output=True)


class Validation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.task = make_task()
        self.r = row("part", "120")
        self.records = [self.r, row("total", "400")]
        self.f = self.r["followup"]

    def validate(self, status="blocked"):
        save(self.dir, "task.json", self.task)
        save(self.dir, "records.json", self.records)
        run = check(self.dir)
        file = self.dir / "validated.json"
        self.assertTrue(file.is_file(), run.stderr)
        result = json.loads(file.read_bytes())
        self.assertEqual(result["status"], status, result)
        self.assertEqual(run.returncode == 0, status != "blocked")
        if status == "blocked":
            self.assertFalse(result.get("selected"))
        return result

    def test_corrected_comes_from_source(self):
        self.f.update(value="126", marker="*", note="补记6")
        self.r.update(resolution=dict(type="corrected", reason="漏记已更正"), selected_id="followup")
        result = self.validate("ready")
        self.assertEqual(result["selected"]["A"]["part"]["value"], "126")
        self.assertEqual(self.r["primary"]["value"], "120")

    def test_missing_metric(self):
        self.records.pop()
        self.validate()

    def test_missing_period(self):
        self.task["periods"].append("B")
        self.validate()

    def test_extra_and_duplicate(self):
        self.records.append(self.r)
        self.validate()
        self.records[-1] = row("unknown", "123")
        self.validate()

    def test_control_cannot_be_overridden(self):
        self.r.pop("followup")
        self.r["cross_check"] = False
        self.validate()

    def test_bad_source_and_duplicate(self):
        for bad in ("a.txt", "x", "", "A.TXT", "./a.txt"):
            self.f["doc"] = bad
            self.validate()

    def test_fake_choice(self):
        self.r["selected_id"] = "missing"
        self.validate()
        self.r.update(selected_id="primary", selected_value="999")
        self.validate()

    def test_unresolved_footnote_and_conflict(self):
        self.f.update(value="126", marker="*")
        self.r.update(resolution=dict(type="corrected", reason="补记"), selected_id="followup")
        self.validate()
        self.f["note"] = "补记"
        self.r.pop("resolution")
        self.validate()
        self.r["resolution"] = dict(type="unresolved", reason="无依据")
        self.validate()

    def test_nonfinite_or_missing(self):
        for bad in ["NaN", "Infinity", "1,456", None, True, ""]:
            self.f["value"] = bad
            self.validate()

    def test_mixed_units(self):
        self.f["unit"] = "元"
        self.validate()

    def test_same_table_and_alternative(self):
        self.r["alternatives"] = {"other": dict(self.r["primary"], value="122")}
        self.validate()
        self.r["alternatives"]["other"]["loc"] = "Table2 different scope"
        self.validate()
        self.r["resolution"] = dict(type="scope", reason="表二另含配套")
        self.validate("ready")

    def test_incomparable(self):
        self.task["allow_gaps"] = True
        self.f.update(status="incomparable", note="期间不同")
        self.r["selected_id"] = "followup"
        self.validate()
        self.r["selected_id"] = "primary"
        self.validate("ready_with_limitations")
        self.f.pop("value")
        self.validate()

    def test_unchecked_vs_limited(self):
        for code in ["not_found", "unavailable"]:
            self.r["followup"] = dict(status=code, note="资料目录未收录")
            self.task["allow_gaps"] = False
            self.validate()
            self.task["allow_gaps"] = True
            self.validate("ready_with_limitations")
        self.r["followup"] = dict(status="unchecked", note="不查")
        self.validate()

    def test_stale_output_replaced(self):
        self.validate("ready")
        (self.dir / "records.json").write_text("{", encoding="utf8")
        self.assertNotEqual(check(self.dir).returncode, 0)
        self.assertFalse(json.loads((self.dir / "validated.json").read_bytes()).get("selected"))

    def test_simple_single_report(self):
        self.task["cross_check"] = []
        for r in self.records:
            del r["followup"]
        self.validate("ready")


    def test_guide_example_and_stale_record(self):
        import re
        guide = (SKILL / "references" / "verification.md").read_text("utf8")
        task, records = re.findall(r"\x60{3}json\n(.*?)\x60{3}", guide, re.S)
        code, = re.findall(r"\x60{3}python\n(.*?)\x60{3}", guide, re.S)
        self.task, self.records = json.loads(task), json.loads(records)
        self.validate("ready")
        def calculate():
            return subprocess.run([sys.executable, "-I", "-B", "-c", code],
                                  cwd=self.dir, capture_output=True)
        first = calculate()
        self.assertEqual(first.stdout.strip(), b"[24.50]", first.stderr)
        self.records[0]["followup"]["value"] = "499"
        save(self.dir,"records.json",self.records)
        self.assertNotEqual(calculate().returncode, 0)

if __name__ == "__main__":
    unittest.main()
