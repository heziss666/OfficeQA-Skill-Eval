"""Regression test for the archived trial, not a general grader or an agent runner."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "financial-document-analysis"
RUN = ROOT / "sample"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Sample(unittest.TestCase):
    def review(self, n, expected):
        d = RUN / f"S{n}"
        with tempfile.TemporaryDirectory() as sandbox:
            output = Path(sandbox) / "validated.json"
            check = subprocess.run([sys.executable, "-B", str(SKILL/"scripts/validate_records.py"),
                                    str(d/"task.json"), str(d/"records.json"), "--out", str(output)],
                                   capture_output=True)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            v = read(output)
        self.assertEqual(v, read(d/"validated.json"))
        self.assertEqual(v["status"], "ready")
        result = read(d/"result.json")
        self.assertEqual(result["sha256"], v["sha256"])
        self.assertEqual(v["sha256"], {k:hashlib.sha256((d/f"{k}.json").read_bytes()).hexdigest()
                                       for k in ["task","records"]})
        selected, = v["selected"].values()
        self.assertEqual(selected, result["selected"])
        self.assertEqual({k:D(v["value"]) for k,v in selected.items()}, expected)
        self.assertTrue(all(cell["unit"] == "万元" for cell in selected.values()))
        entries = {e["metric"]:e for e in read(d/"records.json")}
        self.assertEqual(set(entries), set(expected))
        for k, rec in entries.items():
            key = rec["selected_id"]
            selected_cell = rec[key] if key in ("primary","followup") else rec["alternatives"][key]
            self.assertEqual(D(selected_cell["value"]),expected[k])
            for cell in [selected_cell, *selected_cell.get("components",[])]:
                self.assertTrue((ROOT/"inputs"/f"S{n}"/cell["doc"]).is_file())
        values = list(expected.values())
        answer = format(D(sum(values[:-1]))*100/values[-1], ".2f")
        self.assertEqual(result["answer"], answer)
        for reply in ("control","previous","experimental"):
            raw = (RUN/f"{reply}.txt").read_text(encoding="utf8").strip()
            self.assertRegex(raw,r"^\[\d+\.\d{2}(?:,\s*\d+\.\d{2}){4}\]$")
            self.assertEqual(json.loads(raw,parse_float=str)[n-1], answer)
        return entries

    def test_revision(self):
        r=self.review(1,dict(training=24,total=100))["training"]
        self.assertEqual(r["primary"]["value"],"20")
        self.assertEqual(r["selected_id"],"followup")
        self.assertIn("更正",r["followup"]["note"])

    def test_continuation(self):
        rs=self.review(2,dict(maintenance=12,inspection=11,total=100))
        self.assertIn("41",rs["maintenance"]["primary"]["loc"])
        self.assertIn("47",rs["inspection"]["primary"]["loc"])
        self.assertIn("continuation-A",rs["inspection"]["primary"]["loc"])

    def test_long_table(self):
        rs=self.review(3,dict(service=56,net=160-8-12))
        self.assertEqual([p["value"] for p in rs["net"]["primary"]["components"]],["160","-8","-12"])

    def test_conflicting_sources(self):
        r=self.review(4,dict(farm=20+22,total=100))["farm"]
        self.assertEqual(r["primary"]["value"],"420")
        self.assertEqual(D(r["alternatives"]["balance"]["value"]),D(100-58))
        self.assertEqual([c["value"] for c in r["alternatives"][r["selected_id"]]["components"]],["20","22"])

    def test_two_sided_exclusion(self):
        rs=self.review(5,dict(net_expense=126+26,net_income=140+20))
        for key, parts in [("net_expense",["180","-28"]),("net_income",["200","-40"])]:
            cell=rs[key]["primary"]
            self.assertEqual([c["value"] for c in cell["components"]],parts)
            self.assertEqual(sum(D(c["value"]) for c in rs[key]["alternatives"]["kept"]["components"]),
                             D(cell["value"]))


if __name__ == "__main__":
    unittest.main()
