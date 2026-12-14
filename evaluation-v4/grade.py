"""Offline grading of eight synthetic cases. No model outputs are executed."""
import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent
VALIDATOR = BASE.parent / "skills/financial-document-analysis/scripts/validate_records.py"


def read(path):
    return json.loads(path.read_bytes().decode("utf-8-sig"))


def usage(db, sid):
    rows = [json.loads(x[0]) for x in db.execute(
        "SELECT data FROM message WHERE session_id=? AND json_extract(data,'$.role')='assistant'", (sid,))]
    def total(values):
        if values and all(isinstance(x, (float, int)) for x in values):
            return sum(values)
    return dict(messages=len(rows), tokens=total([(r.get("tokens") or {}).get("total") for r in rows]),
                reported_cost=total([r.get("cost") for r in rows]))


def observe(db, sid, docs, notes=None):
    """Persist tool indicators and a run-specific digest. No commands or reasoning in scores."""
    touched, notes_seen, validated, calculated = set(), set(), 0, 0
    activation, tools = False, 0
    read_count = 0
    digest = hashlib.sha256(sid.encode())
    rows = db.execute("SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='tool' "
                      "ORDER BY time_created,id", (sid,))
    for i, (raw,) in enumerate(rows, 1):
        digest.update(raw.encode())
        part = json.loads(raw)
        state = part["state"]
        tool = part["tool"]
        inp = state.get("input", {})
        tools = i
        if state.get("status") != "completed":
            continue
        cmd = inp.get("command", "")
        output = state.get("output") or ""
        path = inp.get("filePath", "")
        if tool == "skill" and inp.get("name") == "financial-document-analysis":
            activation = True
        if tool == "read" and output and path.replace("\\", "/").endswith("financial-document-analysis/SKILL.md"):
            activation = True
        shell = tool in ("bash", "shell", "pwsh")
        reads = set()
        if tool == "read" and output:
            reads.update(doc for doc in docs if path.replace("\\", "/").split("/")[-1] == doc)
        if shell and re.search(r"Get-Content|read_text|read_bytes|open\(|\bcat\b", cmd, re.I) and output:
            reads.update(doc for doc in docs if doc in cmd)
        if reads:
            read_count += len(reads)
            touched.update(reads)
            notes_seen.update(doc for doc in reads if doc in (notes or {}) and notes[doc] in output)
        if not shell:
            continue
        if (re.search(r'\b(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?["\x27]?\s+', cmd, re.I)
                and "validate_records.py" in cmd and "task.json" in cmd and "records.json" in cmd
                and "validated.json" in cmd and re.search(r'"status"\s*:\s*"ready(?:_with_limitations)?"', output)):
            validated = i
            before = set(touched), set(notes_seen), activation
        if ("validated.json" in cmd and "result.json" in cmd and
                re.search(r"read_text|read_bytes|open\(", cmd)):
            calculated = i
    if validated:
        touched, notes_seen, activation = before
    return dict(tools=tools, document_reads=read_count, activation=activation,
                documents=sorted(touched), footnotes=sorted(notes_seen), trace_digest=digest.hexdigest(),
                validated_at=validated, calculated_at=calculated, validation_before_computation=0 < validated < calculated)


def coverage(records, task):
    expected = {(p,m) for p in task["periods"] for m in task["cross_check"]}
    pairs = {(r["period"],r["metric"]): r.get("followup", {}) for r in records}
    states = [pairs.get(key, {}).get("status") for key in expected]
    return dict(required=len(expected), recorded=sum(v in ("found","incomparable","not_found","unavailable")
                                                    for v in states), comparable=states.count("found"))


def evidence_matches(records, task, expected):
    pairs = {(r["period"], r["metric"]): r for r in records}
    if len(pairs) != len(records) or len(records) != len(expected):
        return False
    for i, e in enumerate(expected):
        p, m = divmod(i, 2)
        r = pairs[task["periods"][p], task["metrics"][m]]

        def match(c, doc, value, label=None):
            loc = c["loc"].strip("[]")
            return (c["doc"] == doc + ".txt" and loc == (label or doc) + str(m + 1)
                    and Decimal(str(c["value"])) == Decimal(value) and c["unit"] == "万元")

        if not match(r["primary"], "AB"[p], e["primary"]):
            return False
        other = r.get("followup", {})
        if e["secondary"] or e["gap"]:
            if (other.get("status") != (e["gap"] or "found") and
                    not (e["kind"] == "scope" and other.get("status") == "incomparable")):
                return False
            if e["secondary"] and not match(other, "BC"[p], e["secondary"]):
                return False
            if e["marker"] and not (other.get("marker") and other.get("note")):
                return False
        extras = r.get("alternatives", {})
        if e["alternative"] and not any(match(c, "A", e["alternative"], "X") for c in extras.values()):
            return False
        kind = r.get("resolution", {}).get("type", "matched")
        if kind != e["kind"] and not (e["kind"] == "scope" and kind == "reclassified"):
            return False
        # Identical disclosures are interchangeable.
        if e["choose"] != r.get("selected_id") and not (
                e["kind"] == "matched" and not e["gap"] and e["primary"] == e["secondary"]
                and r.get("selected_id") == "followup"):
            return False
    return True


def grade(case, folder, answer, events, review=None):
    ref = read(BASE / "rubric.json")[case]
    public = BASE / "cases" / case
    task = read(public / "task.json")
    checks = dict(answer=answer.strip() == ref["answer"], process=False, evidence=False,
                  calculation=False, verified=False)
    try:
        if read(folder / "task.json") != task:
            return dict(checks, issue="task_changed")
        records = read(folder / "records.json")
        checks["coverage"] = coverage(records, task)
        checks["evidence"] = evidence_matches(records, task, ref["rows"])
        checked = read(folder / "validated.json")
        recompute = subprocess.run(
            [sys.executable, "-I", "-B", str(VALIDATOR), str(folder / "task.json"),
             str(folder / "records.json")], capture_output=True, timeout=20)
        if recompute.returncode or json.loads(recompute.stdout) != checked:
            return dict(checks, issue="blocked_or_mismatched_validation")
        docs = {p.name for p in public.glob("*.txt") if p.name != "prompt.txt"}
        marked = {p.name for p in public.glob("?.txt") if "\n* " in p.read_text("utf8")}
        checks["process"] = (events.get("validation_before_computation") is True
                             and events.get("activation") is True
                             and set(events.get("documents", [])) == docs
                             and set(events.get("footnotes", [])) == marked)
        # Recalculate independently from original choices, not the exported numbers.
        pairs = {(r["period"], r["metric"]): r for r in records}
        ratios = []
        for period in task["periods"]:
            numbers = []
            for metric in task["metrics"]:
                r = pairs[period, metric]
                key = r["selected_id"]
                source = r[key] if key in ("primary", "followup") else r["alternatives"][key]
                if source["unit"] != "万元":
                    return dict(checks, issue="unexpected unit")
                numbers.append(Decimal(str(source["value"])))
            ratios.append(f"{numbers[0] * 100 / numbers[1]:.2f}")
        independently = "[" + ", ".join(ratios) + "]"
        result = read(folder / "result.json")
        checks["calculation"] = (result["sha256"] == checked["sha256"]
                                 and result["answer"] == answer.strip() == independently)
        fingerprint = hashlib.sha256(json.dumps([case, answer, events, checked["sha256"]],
                                               sort_keys=True).encode()).hexdigest()
        manual = (isinstance(review, dict) and review.get("fingerprint") == fingerprint
                  and all(review.get(k) is True for k in ("sources", "resolution", "computation")))
        checks["verified"] = all(checks[k] for k in ("answer", "process", "evidence", "calculation")) and manual
        checks.update(manual_review=manual, fingerprint=fingerprint, independent=independently)
        return checks
    except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError,
            AttributeError, subprocess.TimeoutExpired) as exc:
        return dict(checks, issue=type(exc).__name__ + ": " + str(exc)[:140])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="directory from run-case.cjs")
    parser.add_argument("--db", type=Path, required=True, help="OpenCode SQLite file")
    parser.add_argument("--review", type=Path, help="separate assessor decision for this fingerprint")
    args = parser.parse_args()
    meta = read(args.run / "run.json")
    case, sid = meta["case"], meta["traceId"]
    if not re.fullmatch(r"T0[1-8]", case) or not sid:
        parser.error("invalid run")
    db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    docs = [p.name for p in (BASE/"cases"/case).glob("*.txt") if p.name != "prompt.txt"]
    notes = {doc: line[2:] for doc in docs
             for line in (BASE/"cases"/case/doc).read_text("utf8").splitlines() if line.startswith("* ")}
    events = observe(db, sid, docs, notes)
    resources = usage(db, sid)
    last = db.execute("SELECT id FROM message WHERE session_id=? AND json_extract(data,'$.role')='assistant' "
                      "ORDER BY time_created DESC,id DESC LIMIT 1", (sid,)).fetchone()
    final = "" if not last else "".join(json.loads(r[0]).get("text", "") for r in db.execute(
        "SELECT data FROM part WHERE message_id=? AND json_extract(data,'$.type')='text' ORDER BY time_created,id",
        (last[0],)))
    db.close()
    report = grade(case, args.run / "work", final, events, read(args.review) if args.review else None)
    if not meta.get("success"):
        report.update(verified=False, issue="incomplete_run")
    report.update(case=case, events=events, elapsed_ms=meta["elapsed_ms"], resources=resources,
                  timed_out=meta.get("timed_out"), skill_sha256=meta.get("skill_sha256"))
    (args.run / "score.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
