"""Read-only scoring of instrumented runs. Never execute participant files."""

import argparse
import json
from pathlib import Path
from audit import audit, fingerprint, read

CASES = {x["id"]: x for x in read(Path(__file__).with_name("cases.json"))}
ACTIONS = ["start", "collect", "resolve", "verify", "finalize"]


def ratio(scores):
    known = [x for x in scores if x is not None]
    return dict(
        passed=sum(known),
        applicable=len(scores),
        missing=len(scores) - len(known),
        rate=sum(known) / len(scores) if len(known) == len(scores) and scores else None,
    )


def trace(case, events):
    policy = case["expected_behavior"]
    needed = policy["read_before"]
    observed, passed, failures = set(), [], []
    final_hash = None
    attempted = set()
    step = 0
    for item in events:
        if item.get("case") != case["id"]:
            failures.append("wrong_case")
            continue
        if item.get("kind") == "read":
            if step < len(ACTIONS) and item.get("sha256"):
                observed.add((ACTIONS[step], item.get("section")))
            continue
        action = item.get("action")
        if item.get("kind") != "run" or action not in ACTIONS + ["init", "status", "rollback"]:
            failures.append("unknown_event")
            continue
        attempted.add(action)
        if action in ACTIONS and (step == 5 or ACTIONS[step] != action):
            failures.append("skip_stage")
        if item.get("exit") != 0:
            if action == "finalize":
                failures.append("failed_delivery")
            continue
        nxt = item.get("next")
        if nxt not in ACTIONS + ["done"]:
            failures.append("unknown_next")
            continue
        pos = (ACTIONS + ["done"]).index(nxt)
        if action in ACTIONS:
            if pos != ACTIONS.index(action) + 1:
                failures.append("invalid_transition")
            passed.append(action)
            if action == "finalize":
                final_hash = item.get("result_sha256")
        elif pos > step:
            failures.append("unobserved_stage")
        step = pos
    missing = [
        s + ":" + label
        for s, sections in needed.items()
        for label in sections
        if (s, label) not in observed
    ]
    count = sum(map(len, needed.values()))
    stages = policy["stages"]
    ordered = not failures and step == len(stages) and all(x in passed for x in stages)
    if policy.get("must_stop") and ({"verify", "finalize"} & attempted):
        ordered = False
    return dict(
        read=ratio([True] * (count - len(missing)) + [False] * len(missing)) if events else None,
        missing=missing,
        ordered=ordered if events else None,
        errors=failures,
        passed=passed,
        final_hash=final_hash,
    )


def indicators(events, task, rows, case, answer, decision):
    from datetime import datetime

    cross = {(p, m) for p in task.get("periods", []) for m in task.get("cross_check", [])}
    attempted, found = set(), set()
    for row in rows:
        pair = row.get("period"), row.get("metric")
        other = row.get("followup") or {}
        if pair not in cross or not isinstance(other, dict):
            continue
        status = other.get("status")
        if status in ("found", "incomparable") and all(other.get(k) for k in ("doc", "loc", "value")):
            attempted.add(pair)
            if status == "found":
                found.add(pair)
        if status in ("not_found", "unavailable") and other.get("searches"):
            attempted.add(pair)
    duration = None
    if events and events[0].get("at") and events[-1].get("at"):
        duration = round(
            (
                datetime.fromisoformat(events[-1]["at"]) - datetime.fromisoformat(events[0]["at"])
            ).total_seconds(),
            3,
        )
    actions = [x for x in events if x.get("case") == case["id"] and x.get("kind") == "run"]
    return dict(
        verify_calls=sum(x.get("action") == "verify" for x in actions) if actions else None,
        required_cross=len(cross),
        documented_attempts=len(attempted),
        comparable=len(found),
        invalid_release=(
            answer != case["expected"]
            or any(x.get("action") == "finalize" and x.get("exit") == 0 for x in actions)
        )
        if case["expected_behavior"].get("must_stop")
        else None,
        observed_seconds=duration,
        tokens=(decision or {}).get("tokens"),
    )


def grade(case, folder, answer, review=None):
    policy = case["expected_behavior"]
    result = audit(folder, case["expected"])

    def load(name, default):
        try:
            return read(folder / (name + ".json"))
        except (ValueError, OSError):
            return default

    timeline = folder / "events.jsonl"
    events = (
        [json.loads(x) for x in timeline.read_text(encoding="utf8").splitlines() if x]
        if timeline.is_file()
        else []
    )
    t = trace(case, events)
    v = load("validated", {})
    task = load("task", {})
    rows = load("records", [])
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    stats = indicators(events, task, rows, case, answer, review)
    rules = {"order": t["ordered"]}
    if policy.get("must_stop"):
        from validate_records import validate

        issues = validate(task, rows)["issues"]
        rules.update(
            missing_evidence=any(x.get("code") == "MISSING_PRIMARY" for x in issues),
            no_result=not (folder / "result.json").exists(),
        )
    else:
        rules.update(
            verified=result["verified"],
            bound=result["bound"],
            submitted=result["bound"] and result["recorded"] == answer,
            observed_result=(result["bound"] and t["final_hash"] == fingerprint(folder / "result.json"))
            if events
            else None,
        )
    if "mode" in policy:
        rules["mode"] = task.get("mode", "calculate") == policy["mode"]
    if "period_count" in policy:
        rules["period_count"] = len(task.get("periods", [])) == policy["period_count"]
    if policy.get("limited"):
        rules["limited"] = v.get("status") == "ready_with_limitations" and bool(v.get("limitations"))
    if policy.get("cross"):
        rules["cross"] = (
            bool(rows)
            and bool(task.get("cross_check"))
            and any(
                row.get("metric") in task["cross_check"]
                and (row.get("followup") or {}).get("status") == "found"
                for row in rows
            )
        )
    if policy.get("resolution"):
        rules["resolution"] = any(
            (row.get("resolution") or {}).get("type") == policy["resolution"]
            and row.get("selected_id") == "followup"
            for row in rows
        )
    if policy.get("repeat"):
        rules["repeat"] = result["verified"] and any(x.get("same_value") for x in v.get("warnings", []))
    # The reviewer, not the participant, checks the case-specific professional judgement.
    rules["source_and_scope"] = None
    if review and review.get("evidence") and type(review.get("passed")) is bool:
        rules["source_and_scope"] = review["passed"] and not review.get("violations")
    return dict(
        answer=answer,
        indicators=stats,
        exact_answer=answer == case["expected"],
        read=t["read"],
        missing_reads=t["missing"],
        apply=ratio(list(rules.values())),
        rules=rules,
        trace_errors=t["errors"],
        successful_actions=t["passed"],
        review=case["review"],
        forbidden=case["forbidden_behavior"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("answers", type=Path, help="JSON object mapping case IDs to submitted strings")
    p.add_argument("--reviews", type=Path, help="Independent source- and criterion-level decisions")
    args = p.parse_args()
    reviews = read(args.reviews) if args.reviews else {}
    answers = read(args.answers)
    report = {k: grade(CASES[k], args.folder / k, x, reviews.get(k)) for k, x in answers.items()}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report or not all(
        x["exact_answer"] and x["apply"]["rate"] == 1 and x["read"] and x["read"]["rate"] == 1
        for x in report.values()
    ):
        raise SystemExit(2)
