"""Independent decisions. The process evaluator never sees the official score or Skill version."""

import re
from collections import Counter
from decimal import Decimal as D
from itertools import combinations
from typing import Protocol

from reward import score_answer

from .extract import refs, workflow
from .io import ratio


class SemanticJudge(Protocol):
    def judge(self, rule: dict, evidence: list[dict]) -> dict: ...


def outcome(answer, gold, finish):
    status = {"timeout": "timeout", "completed": "completed"}.get(
        finish, "execution_failure"
    )
    if status == "completed" and not (answer or "").strip():
        status = "parse_failure"
    return dict(
        status=status,
        answer=answer,
        score=score_answer(gold, answer) if status == "completed" else None,
    )


def summary(items):
    c = Counter(x["verdict"] for x in items)
    p, f, u = c["PASS"], c["FAIL"], c["UNKNOWN"]
    return dict(
        counts={k: c[k] for k in ("PASS", "FAIL", "UNKNOWN", "N/A")},
        pass_rate=ratio(p, p + f),
        coverage=ratio(p + f, p + f + u),
    )


def check(rule, value, why, ids=(), **details):
    verdict = (
        "N/A"
        if value == "N/A"
        else "UNKNOWN"
        if value is None
        else "PASS"
        if value
        else "FAIL"
    )
    return dict(
        rule=rule,
        verdict=verdict,
        reason=why,
        refs=list(dict.fromkeys(ids)),
        details=details,
    )


def source_hits(calls, ref):
    # Match numeric cells inside returned table fragments, never a filename in a command.
    marks = {}
    for c in calls:
        if c["status"] != "ok":
            continue
        out = c["_out"]
        if not re.search(r"<t[dh]|</tr>", out, re.I):
            continue
        for f in ref["facts"]:
            if (
                f["kind"] == "disclosed"
                and f["status"] == "verified"
                and f["raw"] in out
            ):
                marks.setdefault((f["period"], f["metric"]), c)
    return marks


def omissions(values, ref):
    """Only report a unique subset reproducing every period from complete disclosures."""
    candidates = set()
    for p in ref["solution_paths"]:
        if p["method"] != "sum" or p["status"] != "verified":
            continue
        rows = [
            x
            for x in ref["facts"]
            if x["kind"] == "disclosed"
            and x["source"] == p["source"]
            and x["status"] == "verified"
        ]
        by = {(x["period"], x["metric"]): D(x["value"]) for x in rows}
        cols = ref["task"]["columns"][1:-1]
        if len(cols) > 12 or len(values) < 2 or set(values) != set(p["values"]):
            continue
        for size in range(1, len(cols)):
            for sub in combinations(cols, size):
                if all(sum(by[y, k] for k in sub) == D(v) for y, v in values.items()):
                    candidates.add(tuple(sorted(set(cols) - set(sub))))
    return list(candidates.pop()) if len(candidates) == 1 else []


def process(calls, ref, actual, reply, final, replay):
    def unknown():
        return [
            check(f"P{i}", None, "No reviewed evidence for this scope")
            for i in range(1, 8)
        ]

    if (
        not ref
        or ref["review"]["status"] != "verified"
        or ref["review"]["disputed"]
        or ref["solution_paths"][0]["status"] != "verified"
    ):
        return unknown()
    rs = unknown()
    hits = source_hits(calls, ref)
    task = ref["task"]
    years = set(task["periods"])
    paths = ref["solution_paths"]
    if not actual:
        return [
            check(x["rule"], None, "No supported calculation transcript") for x in rs
        ]
    ids = actual["refs"]
    values = actual["values"]
    diff = paths[0]["values"]
    total, exclude = task["columns"][-1], task["columns"][0]
    raw = {
        (x["period"], x["metric"]): x["value"]
        for x in ref["facts"]
        if x["kind"] == "disclosed"
        and x["status"] == "verified"
        and x["source"] == paths[0]["source"]
    }
    pairs = actual.get("pairs", {})
    identified = bool(pairs) and all(
        [raw.get((y, total)), raw.get((y, exclude))] == pair
        for y, pair in pairs.items()
    )
    rs[0] = check(
        "P1",
        True if identified else None,
        "Operands align with total and exclusion"
        if identified
        else "Intent not established by a numeric match alone",
        ids,
    )
    sufficient = all((y, k) in hits for y in years for k in (exclude, total)) or all(
        (y, k) in hits for y in years for k in task["columns"][1:-1]
    )
    rs[1] = check(
        "P2",
        True if sufficient else None,
        "Observed reference cells in table returns"
        if sufficient
        else "Incomplete observed table coverage; alternate source possible",
        refs(*hits.values()),
        observed_cells=len(hits),
    )
    rs[2] = check(
        "P3",
        set(values) == years,
        "Period keys on reconstructed annual inputs",
        ids,
        missing=sorted(years - set(values)),
        extra=sorted(set(values) - years),
    )
    bad = {
        y: dict(actual=v, expected=diff[y])
        for y, v in values.items()
        if y in diff and D(v) != D(diff[y])
    }
    rs[3] = check(
        "P4",
        not bad
        if set(values) == years and actual.get("unit") == task["unit"]
        else None,
        "Annual amounts compared with balanced reference",
        ids,
        differences=bad,
        reference=paths[0]["inputs"],
        consistent_with_omitting=omissions(values, ref) if bad else [],
    )
    reconciled = [
        c
        for c in calls
        if c["status"] == "ok"
        and all(
            re.search(
                rf"{y}.*?total_col={re.escape(raw[y, total])}.*?sum\d+={re.escape(raw[y, total])}",
                c["_out"],
            )
            for y in years
        )
    ]
    rs[4] = check(
        "P5",
        True if reconciled else None,
        "Annual component-to-total checks observed"
        if reconciled
        else "Independent reconciliation not established",
        refs(*reconciled),
    )
    if replay["status"] == "ok":
        arms = replay["arms"]
        match = (
            arms["A"]["drop_each"] == arms["D"]["drop_each"]
            and D(arms["A"]["value"]) == D(arms["C"]["value"])
            and actual["formula"]["digits"] == paths[0]["formula"]["digits"]
        )
        rs[5] = check(
            "P6",
            match,
            "Compare local operation and rounding on actual inputs, A vs C",
            ids,
        )
    try:
        delivered = (
            D(reply.strip().replace(",", "")) == D(actual["output"]) if reply else None
        )
    except ArithmeticError:
        delivered = None
    rs[6] = check(
        "P7",
        delivered,
        "Observed calculation output vs delivered numeric field",
        ids + ([final] if final else []),
    )
    return rs


def compliance(calls, version, case, art, actual, ref, complete):
    if version == "none":
        return [check(f"S{i}", "N/A", "No Skill assigned") for i in range(1, 6)]
    reads = [
        x
        for x in calls
        if x["tool"] == "read"
        and x["status"] == "ok"
        and "verification.md" in x["_args"].get("file_path", "")
        and len(x["_out"]) > 100
    ]
    data = art["_data"]
    rows = data.get("records", [])
    command = re.compile(
        r'(?im)(?:^|;)\s*python(?:3|\.exe)?\s+[^;\r\n]*?validate_records\.py[\x27"]?\s+[^;\r\n]*records\.json'
    )
    runs = [x for x in calls if command.search(x["_args"].get("command", ""))]
    c, w, part = workflow(calls, case)
    ready = [
        x
        for x in runs
        if x["status"] == "ok"
        and re.search(r'"status":\s*"ready(?:_with_limitations)?"', x["_out"])
    ]
    bound = bool(art["bound"])
    if part:
        runs.append(c)
        if re.search(
            r"\[verify\] rc=0 status=ready(?:_with_limitations)? next=finalize", part
        ):
            ready.append(c)
    ready_ids = refs(*ready)
    # Hash evidence belongs to files, not just a mention of the command.
    if art.get("bound") and version != "v6-r3" and ready:
        bound = all(
            art["hashes"][f] in ready[-1]["_out"] for f in ("task.json", "records.json")
        )
    ok = (
        True
        if ready
        else False
        if runs
        or (
            complete
            and actual
            and actual.get("path") == "difference"
            and not actual["used"]
        )
        else None
    )
    applied = None
    observed = []
    if (
        ref
        and ref["review"]["status"] == "verified"
        and ref["task"].get("requires_cross")
        and bound
        and rows
    ):
        followed = [
            x
            for x in rows
            if x.get("followup", {}).get("status") == "found"
            and x.get("followup", {}).get("doc") != x["primary"]["doc"]
        ]
        attest = all(
            x.get("followup", {}).get("loc") and x["followup"].get("value")
            for x in followed
        )
        observed = [
            x
            for x in calls
            if x["tool"] == "read"
            and x["status"] == "ok"
            and "records.json" in x["_args"].get("file_path", "")
            and "followup" in x["_out"]
        ]
        doc_matches = set()
        for src in ref.get("sources", []):
            name = src["file"]
            for x in calls:
                if (
                    x["status"] == "ok"
                    and x.get("seq", 0) < (ready[0]["seq"] if ready else 0)
                    and name in x["_out"]
                    and re.search(r"<t[dh]", x["_out"], re.I)
                ):
                    doc_matches.add(src["id"])
                    observed.append(x)
        if (
            len(followed) == len(rows)
            and attest
            and len(doc_matches) >= 2
            and all(
                D(x["primary"]["value"]) == D(x["followup"]["value"]) for x in followed
            )
        ):
            applied = True
        elif (
            not followed
            and data.get("task", {}).get("cross_check") == []
            and version == "v6-r3"
        ):
            applied = False
    trial = (actual or {}).get("trial_refs", [])
    before = None
    use = None
    if actual:
        if ok is False:
            before = False
        if ready:
            before = any(
                x.get("result") and int(x["result"].rsplit(":", 1)[1]) < actual["seq"]
                for x in ready
            ) or bool(
                part and part.find("[finalize] rc=0") > part.find("[verify] rc=0") >= 0
            )
        if trial and part and actual.get("trial_values") == actual["values"]:
            before = False
        if actual["used"] and bound and ready and before is not None:
            use = True
        elif actual.get("path") == "difference" and not actual["used"]:
            use = False if not bound and actual.get("pairs") else None
    proof = (actual or {}).get("refs", [])
    return [
        check(
            "S1",
            True if reads else None,
            "Successful verification guide read; application assessed separately",
            refs(*reads),
        ),
        check(
            "S2",
            applied,
            "Independent disclosure records and supporting reads; empty scope cannot waive external obligation",
            refs(*observed) + ready_ids,
            records=len(rows),
        ),
        check(
            "S3",
            ok,
            "Observed validator exit/status or workflow transcript; direct calculation bypass on complete trace",
            refs(*runs) + proof,
        ),
        check(
            "S4",
            before,
            "Batch calculation precedes workflow"
            if trial
            else "Verification order relative to observed calculation",
            trial + ready_ids + proof,
        ),
        check(
            "S5",
            use,
            "Selected inputs and hashes compared with actual calculation",
            ready_ids + proof,
        ),
    ]
