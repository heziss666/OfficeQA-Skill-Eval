from collections import Counter, defaultdict
from itertools import combinations
from statistics import mean

from .io import ratio
from .scoring import summary


def diagnose(process, skill, calls, replay, events=()):
    errors = []
    cats = [
        "Understanding",
        "Retrieval",
        "Extraction",
        "Extraction",
        "Verification",
        "Reasoning",
        "Delivery",
    ]
    for x in process + skill:
        if x["verdict"] != "FAIL":
            continue
        r = x["rule"]
        cause = (r == "P4" and replay.get("input_sufficient")) or (
            r == "P6" and replay.get("formula_sufficient")
        )
        errors.append(
            dict(
                type=cats[int(r[1]) - 1] if r.startswith("P") else "SkillViolation",
                rule=r,
                position=x["refs"][0] if x["refs"] else None,
                refs=x["refs"],
                state="unresolved",
                observed=x["reason"],
                comparison=x["details"],
                impact="local correction sufficient" if cause else "not established",
                support="replay-supported" if cause else "evidence-supported",
            )
        )
    if replay.get("status") == "ok" and replay.get("changed_periods"):
        ready = next(
            (x for x in skill if x["rule"] == "S3" and x["verdict"] == "PASS"), None
        )
        if ready and replay["actual"].get("used"):
            errors.append(
                dict(
                    type="Verification",
                    rule="P4",
                    position=ready["refs"][0],
                    refs=ready["refs"],
                    state="residual_risk",
                    observed="Ready status accepted annual amounts that differ from independent evidence",
                    impact="validator scope, not proof of root cause",
                    support="evidence-supported",
                )
            )
    for i, c in enumerate(calls):
        if c["status"] != "error":
            continue
        fix = next(
            (
                x
                for x in calls[i + 1 :]
                if x["tool"] == c["tool"]
                and x["status"] == "ok"
                and x["args_hash"] == c["args_hash"]
            ),
            None,
        )
        errors.append(
            dict(
                type="Execution",
                position=c["id"],
                refs=[c["id"], c["result"]] + ([fix["id"]] if fix else []),
                state="same_call_recovered" if fix else "recovery_unknown",
                impact="unknown",
                support="evidence-supported",
                observed=c["tool"],
            )
        )
    for e in events:
        if e["kind"] == "turn/end" and e.get("finish") == "error":
            recovered = next(
                (
                    x
                    for x in events
                    if x["seq"] > e["seq"] and x.get("finish") == "completed"
                ),
                None,
            )
            errors.append(
                dict(
                    type="Execution",
                    position=e["id"],
                    refs=[e["id"]] + ([recovered["id"]] if recovered else []),
                    state="resumed" if recovered else "interrupted",
                    impact="unknown",
                    support="evidence-supported",
                    observed="turn interrupted",
                )
            )
    return errors


def aggregate(reports):
    groups = defaultdict(list)
    paired = defaultdict(list)
    seen = set()
    for r in sorted(reports, key=lambda row: (row["mode"] != "single", row["key"])):
        if r["key"] in seen:
            raise ValueError("duplicate evaluation key")
        seen.add(r["key"])
        groups[(r["version"], r["mode"], r["model"], r["effort"])].append(r)
        if r["mode"] == "single":
            paired[(r["case"], r["model"], r["effort"])].append(r)
    result = []
    for (v, mode, model, effort), rows in groups.items():
        n = len(rows)
        tally = Counter(r["outcome"]["status"] for r in rows)
        scores = [
            x["outcome"]["score"] for x in rows if x["outcome"]["score"] is not None
        ]
        metrics = {}
        for field in [
            "totalTokens",
            "legacy_seconds",
            "call_count",
            "failed_tools",
            "turn_union_ms",
        ]:
            vals = [
                r["resources"].get(field)
                for r in rows
                if r["resources"].get(field) is not None
            ]
            metrics[field] = dict(
                mean=mean(vals) if vals else None,
                missing=n - len(vals),
                per_success=ratio(sum(vals), sum(scores))
                if len(vals) == n and len(scores) == n
                else None,
            )
        cols = [x for r in rows for x in r["process"] + r["skill"]]
        result.append(
            dict(
                version=v,
                mode=mode,
                model=model,
                effort=effort,
                n=n,
                cases=[r["case"] for r in rows],
                resumed=sum(r["resumed"] for r in rows),
                accuracy=ratio(sum(scores), len(scores)),
                scored=len(scores),
                completion=ratio(tally["completed"], n),
                rates={
                    k: tally[k] / n
                    for k in ("timeout", "execution_failure", "parse_failure")
                },
                correct=sum(scores),
                errors=dict(Counter(x["type"] for r in rows for x in r["diagnosis"])),
                resources=metrics,
                rules={
                    k: summary([x for x in cols if x["rule"] == k])
                    for k in sorted(set(x["rule"] for x in cols))
                },
            )
        )
    pairs = []
    for runs in paired.values():
        for a, b in combinations(runs, 2):
            if a["version"] == b["version"]:
                continue
            pairs.append(
                dict(
                    left=a["key"],
                    right=b["key"],
                    resumption_matches=a["resumed"] == b["resumed"],
                    scores=[x["outcome"]["score"] for x in (a, b)],
                    comparable_rules=[
                        x["rule"]
                        for x, y in zip(a["process"], b["process"])
                        if {x["verdict"], y["verdict"]} <= {"PASS", "FAIL"}
                    ],
                )
            )
    return dict(
        groups=result,
        pairs=pairs,
        limits="Descriptive only. Batch resources unallocated. Conditions, retries and small samples preclude causal claims.",
    )


def template(rows):
    return dict(
        source="pending",
        labels=[
            dict(
                key=r["key"],
                spec=r["spec"],
                rule=x["rule"],
                verdict=None,
                refs=[],
                error_type=None,
                replay=None,
            )
            for r in rows
            for x in r["process"] + r["skill"]
        ],
    )


def validate(rows, labels):
    if not labels or labels["source"] == "pending":
        return {"status": "no_independent_labels"}
    if labels["source"] not in ("synthetic", "human") or (
        labels["source"] == "human" and not labels.get("reviewer")
    ):
        raise ValueError("missing_label_provenance")
    by = {r["key"]: r for r in rows}
    counts = Counter()
    seen = set()
    disagreements = []
    for label in labels["labels"]:
        key, rid, g = label["key"], label["rule"], label["verdict"]
        if (key, rid) in seen:
            raise ValueError("duplicate_label")
        seen.add((key, rid))
        if g not in ("PASS", "FAIL", "UNKNOWN", "N/A"):
            raise ValueError("unreviewed_label")
        if g not in ("PASS", "FAIL"):
            counts["excluded"] += 1
            continue
        counts["eligible"] += 1
        row = by.get(key)
        if not row:
            counts["missing"] += 1
            continue
        if label["spec"] != row["spec"]:
            raise ValueError("incompatible_spec")
        pred = next(
            (x for x in row["process"] + row["skill"] if x["rule"] == rid), None
        )
        p = pred["verdict"] if pred else "missing"
        if p != g:
            disagreements.append([key, rid, g, p])
        if p in ("PASS", "FAIL"):
            counts[
                "tp"
                if p == g == "FAIL"
                else "tn"
                if p == g
                else "fp"
                if p == "FAIL"
                else "fn"
            ] += 1
        else:
            counts[p] += 1
        if pred and pred["verdict"] in ("PASS", "FAIL") and "event_index" in row:
            counts["evidence_items"] += 1
            counts["resolvable"] += int(
                bool(pred["refs"]) and set(pred["refs"]) <= set(row["event_index"])
            )
        if label.get("refs"):
            if "event_index" in row and not set(label["refs"]) <= set(
                row["event_index"]
            ):
                raise ValueError("invalid annotation reference")
            counts["localized"] += 1
            counts["hit"] += int(bool(pred and set(pred["refs"]) & set(label["refs"])))
        if label.get("error_type"):
            counts["classes"] += 1
            counts["class_ok"] += int(
                any(
                    x.get("rule") == rid and x["type"] == label["error_type"]
                    for x in row["diagnosis"]
                )
            )
        if label.get("replay"):
            counts["replays"] += 1
            counts["replay_ok"] += int(
                all(
                    row["replay"]["arms"].get(k, {}).get("value") == v
                    for k, v in label["replay"].items()
                )
            )
    tp, fp, tn, fn = [counts[k] for k in ["tp", "fp", "tn", "fn"]]
    n = tp + fp + tn + fn
    return dict(
        status=labels["source"],
        counts=dict(counts),
        positive="FAIL",
        resolvable=ratio(counts["resolvable"], counts["evidence_items"]),
        precision=ratio(tp, tp + fp),
        recall=ratio(tp, tp + fn),
        f1=ratio(2 * tp, 2 * tp + fp + fn),
        fpr=ratio(fp, fp + tn),
        agreement=ratio(tp + tn, n),
        coverage=ratio(n, counts["eligible"]),
        unknown_rate=ratio(counts["UNKNOWN"], counts["eligible"]),
        localization=ratio(counts["hit"], counts["localized"]),
        classification=ratio(counts["class_ok"], counts["classes"]),
        replay_agreement=ratio(counts["replay_ok"], counts["replays"]),
        disagreements=disagreements,
    )
