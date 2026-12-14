"""Offline check of the five fixtures. Read artifacts only. Never run a submitted calculator."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/financial-document-analysis/scripts"))
import validate_records as vr


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=vr.unique_keys)


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(w, expected):
    r = {"expected": expected, "recorded": None, "verified": False, "bound": False}
    try:
        result = read(w / "result.json")
        r["recorded"] = result["answer"]
        hashes = {n: fingerprint(w / (n + ".json")) for n in ["task", "records"]}
        task = read(w / "task.json")
        records = read(w / "records.json")
        checked = vr.validate(task, records)
        checked["sha256"] = hashes
        if checked["status"] == "blocked" or read(w / "validated.json") != checked:
            return r
        r["verified"] = True
        state = read(w / "workflow.json")
        if state.get("question") != hashlib.sha256(task["question"].encode("utf-8")).hexdigest():
            return r
        marks = state["completed"]
        code = None if task.get("mode") == "direct" else fingerprint(w / "calculate.py")
        if (
            code is None
            and result["answer"] != checked["selected"][task["periods"][0]][task["metrics"][0]]["value"]
        ):
            return r
        verified = fingerprint(w / "validated.json")
        data = vr.evidence_rows(records)
        evidence = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        r["bound"] = (
            marks
            == [
                hashes["task"],
                evidence,
                hashes["records"],
                verified,
                [code, fingerprint(w / "result.json")],
            ]
            and result.get("sha256") == hashes
            and result.get("formula") == task["operation"]
            and result.get("calculator_sha256") == code
            and result.get("validated_sha256") == verified
            and result.get("limitations") == checked["limitations"]
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
        r["missing_or_invalid"] = (
            getattr(e, "filename", None) and Path(e.filename).name or type(e).__name__
        )
    return r


def assess(folder, reply):
    raw = reply.read_text(encoding="utf-8-sig").strip()
    valid = re.fullmatch(r"\[\s*\d+\.\d{2}(?:\s*,\s*\d+\.\d{2}){4}\s*\]", raw)
    answers = json.loads(raw, parse_float=str) if valid else [None] * 5
    report = {}
    for i, case in enumerate(c for c in read(ROOT / "evals/cases.json") if c["id"].startswith("S")):
        k = case["id"]
        item = audit(folder / k, case["expected"])
        item["answer_correct"] = case["expected"] == answers[i]
        item["answer_bound"] = item["bound"] and item["recorded"] == answers[i]
        report[k] = item
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("reply", type=Path)
    args = p.parse_args()
    report = assess(args.folder, args.reply)
    print(json.dumps(report, indent=2))
    sys.exit(0 if all(x["answer_correct"] and x["answer_bound"] for x in report.values()) else 2)
