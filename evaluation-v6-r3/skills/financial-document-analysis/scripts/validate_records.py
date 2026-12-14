"""Validate an evidence ledger and export only selected source amounts."""

import argparse
import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
from decimal import Decimal, localcontext
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(s):
    return isinstance(s, str) and s.strip() and s == s.strip()


def names(values, key, empty=False):
    require(
        isinstance(values, list)
        and (values or empty)
        and all(text(v) for v in values)
        and len(set(values)) == len(values),
        key,
    )
    return values


def decimal(s):
    require(
        isinstance(s, str) and re.fullmatch(r"[+-]?[0-9]{1,48}(?:\.[0-9]{1,30})?", s),
        "expected decimal string",
    )
    return Decimal(s)


def fields(item, keys, message):
    require(isinstance(item, dict) and all(text(item.get(k)) for k in keys.split()), message)


def source(c):
    fields(c, "doc loc", "incomplete source")
    doc = posixpath.normpath(c["doc"].replace("\\", "/")).casefold()
    doc = re.sub(r"\.(pdf|json|html?|txt|ocr|md)$", "", doc)
    require(
        doc not in ("", ".", "..", "x", "-", "?", "n/a", "unknown")
        and c["loc"].casefold() not in ("x", "-", "?", "n/a", "unknown"),
        "invalid source",
    )
    return doc, c["loc"].casefold()


def cell_info(c):
    location = source(c)
    require(text(c.get("unit")), "missing unit")
    require(not c.get("marker") or text(c.get("note")), "missing footnote")
    amount = decimal(c.get("value"))
    if "scale" in c or "raw_unit" in c or "raw" in c:
        raw = decimal(c.get("raw"))
        if "scale" in c or "raw_unit" in c:
            scale = decimal(c.get("scale"))
            require(text(c.get("raw_unit")) and scale > 0, "invalid conversion")
        else:
            scale = Decimal(1)
        with localcontext() as ctx:
            ctx.prec = 160
            require(
                c.get("sign", 1) in (1, -1)
                and type(c.get("sign", 1)) is int
                and raw * scale * c.get("sign", 1) == amount,
                "unit conversion or sign mismatch",
            )
    else:
        require("sign" not in c, "sign requires raw")
    checks = c.get("checks", [])
    require(isinstance(checks, list), "checks must be an array")
    for check in checks:
        fields(check, "trigger method loc observed conclusion", "incomplete source review")
        require(check.get("status") == "resolved", "unresolved source review")
    return location, amount


def verify_amount(cell, value):
    if "components" not in cell:
        require(value or text(cell.get("note")), "zero needs source note or reconciliation")
        return
    parts = cell["components"]
    require(isinstance(parts, list) and len(parts) >= 2, "expected at least two components")
    seen = set()
    with localcontext() as ctx:
        ctx.prec = 80 + len(str(len(parts)))
        total = Decimal(0)
        for part in parts:
            location, amount = cell_info(part)
            require("components" not in part, "use flat components")
            require(location not in seen, "duplicate component source")
            seen.add(location)
            require(part["unit"] == cell["unit"], "mixed component units")
            require(amount or text(part.get("note")), "zero component needs source note")
            total += amount
        require(total == value, f"component sum {total} differs from {value}")


def task_scope(task):
    require(isinstance(task, dict), "expected task object")
    fields(task, "question scope operation output_format", "incomplete task")
    periods = names(task.get("periods"), "periods")
    metrics = names(task.get("metrics"), "metrics")
    definitions = task.get("metric_definitions")
    require(
        isinstance(definitions, dict)
        and set(definitions) == set(metrics)
        and all(text(v) for v in definitions.values()),
        "define each metric",
    )
    cross = names(task.get("cross_check"), "cross_check", empty=True)
    require(set(cross) <= set(metrics), "unknown cross_check metric")
    exempt = task.get("exemptions", {})
    require(
        isinstance(exempt, dict)
        and set(exempt) == set(metrics) - set(cross)
        and all(text(v) for v in exempt.values()),
        "justify each exemption from cross_check",
    )
    require(type(task.get("allow_gaps")) is bool, "allow_gaps must be boolean")
    require(not task["allow_gaps"] or text(task.get("gap_reason")), "state why gaps are permitted")
    mode = task.get("mode", "calculate")
    require(mode in ("direct", "calculate"), "unknown mode")
    require(mode != "direct" or len(periods) == len(metrics) == 1, "direct requires one value")
    return {(p, m) for p in periods for m in metrics}


def problem(message, stage, code=None, **where):
    codes = {
        "missing followup": "MISSING_REQUIRED_FOLLOWUP",
        "unchecked followup": "FOLLOWUP_PENDING",
        "unit conversion or sign mismatch": "INVALID_CONVERSION",
        "required gap not permitted": "GAP_NOT_ALLOWED",
        "primary amount missing": "MISSING_PRIMARY",
        "missing resolution or selection reason": "MISSING_RESOLUTION",
        "invalid selected_id": "INVALID_SELECTION",
    }
    return dict(
        code=code
        or codes.get(
            message,
            (
                "INVALID_TASK",
                "INVALID_EVIDENCE",
                "INVALID_DECISION",
                "INVALID_VALIDATION",
                "INVALID_RESULT",
            )[stage - 1],
        ),
        message=message,
        repair_stage=stage,
        **where,
    )


def check_search(cell, primary=None):
    require(text(cell.get("note")), "missing gap reason")
    searches = cell.get("searches")
    require(isinstance(searches, list) and searches, "record the attempted search")
    for attempt in searches:
        fields(attempt, "doc loc query result", "incomplete search")
        report = source(attempt)[0]
        if primary is not None:
            require(report != source(primary)[0], "search another report")


def candidates(row, required):
    require(
        not row.keys()
        - {
            "period",
            "metric",
            "primary",
            "followup",
            "alternatives",
            "selected_id",
            "resolution",
            "warning_reviews",
        },
        "unexpected record field",
    )
    primary = row.get("primary")
    require(isinstance(primary, dict), "primary amount missing")
    draft = primary.get("status") in ("not_found", "unavailable")
    if draft:
        check_search(primary)
        require(
            "value" not in primary and row.get("selected_id") is None, "missing amount cannot be selected"
        )
        fields(row.get("resolution"), "type reason", "explain missing primary")
        require(row["resolution"]["type"] == "unresolved", "missing primary must be unresolved")
    else:
        require(primary.get("status", "found") == "found", "primary amount missing")
    extra = row.get("alternatives", {})
    require(
        isinstance(extra, dict)
        and all(text(k) for k in extra)
        and not {"primary", "followup"}.intersection(extra),
        "invalid alternatives",
    )
    cells = {} if draft else {"primary": primary}
    cells.update(extra)
    gap = None
    if required or "followup" in row:
        follow = row.get("followup")
        require(isinstance(follow, dict), "missing followup")
        status = follow.get("status")
        require(status in ("found", "incomparable", "not_found", "unavailable"), "unchecked followup")
        if status != "found":
            require(text(follow.get("note")), "missing gap reason")
            gap = status
        if status in ("found", "incomparable"):
            cells["followup"] = follow
        else:
            require("value" not in follow, "missing disclosure cannot carry value")
            check_search(follow, None if draft else primary)
    seen, amounts = set(), {}
    for key, c in cells.items():
        location, value = cell_info(c)
        require(location not in seen, "duplicate source")
        seen.add(location)
        verify_amount(c, value)
        if key == "followup":
            require(draft or location[0] != source(primary)[0], "followup must use another document")
            if gap:
                continue
        else:
            require(c.get("status", "found") == "found", "invalid candidate status")
        require(draft or c["unit"] == primary["unit"], "normalize comparable units first")
        amounts[key] = value
    return cells, amounts, gap


def choose(row, cells, amounts):
    selected = row.get("selected_id")
    require(text(selected) and selected in amounts, "invalid selected_id")
    with localcontext() as ctx:
        ctx.prec = 82
        deltas = {k: str(v - amounts["primary"]) for k, v in amounts.items() if v != amounts["primary"]}
    decision = row.get("resolution")
    fields(decision, "type reason", "missing resolution or selection reason")
    kind = decision["type"]
    if len(amounts) == 1:
        require(kind == "single_source", "expected single_source")
    else:
        require(
            (kind == "matched" and not deltas)
            or kind in ("corrected", "reclassified", "rounding", "scope", "as_reported"),
            "resolve comparable candidates before calculation",
        )
    return {
        "id": selected,
        "value": str(amounts[selected]),
        "unit": cells[selected]["unit"],
        "resolution": kind,
        "deltas": deltas,
    }


def evidence_rows(rows):
    return [
        {k: v for k, v in row.items() if k not in ("resolution", "selected_id", "warning_reviews")}
        for row in rows
    ]


def repeated(metric, periods, rows, value):
    # Bind the review to both original cells, including notes, units and components.
    cells = []
    for row in rows:
        key = row["selected_id"]
        cell = row[key] if key in ("primary", "followup") else row["alternatives"][key]
        cells.append((key, cell))
    payload = json.dumps([metric, periods, cells], sort_keys=True).encode()
    return dict(
        id="same_value:" + hashlib.sha256(payload).hexdigest(),
        same_value=periods,
        value=value,
        metric=metric,
        sources=[dict(doc=c["doc"], loc=c["loc"]) for _, c in cells],
    )


def check_warnings(task, chosen, by_key, warnings, issues):
    first = {}
    for p in task["periods"]:
        for m in task["metrics"]:
            value = chosen[p][m]["value"]
            prior = first.setdefault((m, Decimal(value)), p)
            if prior == p:
                continue
            index, row = by_key[p, m]
            warning = repeated(m, [prior, p], [by_key[prior, m][1], row], value)
            warnings.append(warning)
            reviews = row.get("warning_reviews", [])
            good = (
                isinstance(reviews, list)
                and len(reviews) == 1
                and isinstance(reviews[0], dict)
                and reviews[0].get("id") == warning["id"]
                and reviews[0].get("status") == "resolved"
                and text(reviews[0].get("method"))
                and text(reviews[0].get("reason"))
                and reviews[0].get("evidence") == warning["sources"]
            )
            if not good:
                issues.append(
                    problem(
                        "recheck both sources and update warning_reviews",
                        3,
                        "WARNING_REVIEW_REQUIRED",
                        row=index,
                        period=p,
                        metric=m,
                        warning=warning,
                    )
                )


def inspect_records(task, records, stage):
    expected = task_scope(task)
    require(isinstance(records, list), "expected record array")
    seen, selected, issues, limits, warnings, units = set(), {}, [], [], [], {}
    by_key = {}
    missing = []
    for index, row in enumerate(records, 1):
        p = m = None
        repair = 2
        try:
            require(isinstance(row, dict), "invalid row")
            p, m = row.get("period"), row.get("metric")
            require(text(p) and text(m) and (p, m) in expected, "unknown period or metric")
            require((p, m) not in seen, "duplicate period/metric")
            seen.add((p, m))
            required = m in task["cross_check"]
            cells, amounts, gap = candidates(row, required)
            if gap:
                if stage != "collect":
                    require(not required or task["allow_gaps"], "required gap not permitted")
                (limits if required else warnings).append(dict(period=p, metric=m, gap=gap))
            if "primary" not in amounts:
                missing.append(dict(period=p, metric=m))
            if stage == "collect":
                continue
            require("primary" in amounts, "primary amount missing")
            repair = 3
            item = choose(row, cells, amounts)
            repair = 2
            require(units.setdefault(m, item["unit"]) == item["unit"], "mixed units across periods")
            selected.setdefault(p, {})[m] = item
            by_key[p, m] = (index, row)
        except ValueError as exc:
            issues.append(
                problem(
                    str(exc),
                    repair,
                    row=index,
                    period=p if text(p) else None,
                    metric=m if text(m) else None,
                )
            )
    issues.extend(
        problem("missing period/metric", 2, "MISSING_RECORD", period=p, metric=m)
        for p, m in sorted(expected - seen)
    )
    if not issues and stage == "verify":
        check_warnings(task, selected, by_key, warnings, issues)
    status = "blocked" if issues else ("ready_with_limitations" if limits else "ready")
    result = dict(
        status=status,
        issues=issues,
        limitations=limits,
        warnings=warnings,
        selected=selected if not issues and stage == "verify" else {},
    )
    if stage == "collect":
        result["missing_primary"] = missing
    return result


def blocked(message, stage):
    return dict(
        status="blocked", issues=[problem(str(message), stage)], selected={}, warnings=[], limitations=[]
    )


def validate(task, records):
    try:
        task_scope(task)
    except ValueError as exc:
        return blocked(exc, 1)
    try:
        return inspect_records(task, records, "verify")
    except ValueError as exc:
        return blocked(exc, 2)


def invalid_number(_):
    raise ValueError("non-finite number")


def unique_keys(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path)
    parser.add_argument("records", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out and args.out.resolve() in {
        args.task.resolve(),
        args.records.resolve(),
        Path(__file__).resolve(),
    }:
        parser.error("output cannot replace an input")
    try:
        data, parsed = [], []
        for stage, path in enumerate((args.task, args.records), 1):
            data.append(path.read_bytes())
            parsed.append(
                json.loads(
                    data[-1].decode("utf-8-sig"),
                    parse_constant=invalid_number,
                    object_pairs_hook=unique_keys,
                )
            )
        result = validate(*parsed)
        result["sha256"] = {k: hashlib.sha256(b).hexdigest() for k, b in zip(("task", "records"), data)}
    except (OSError, ValueError, RecursionError) as exc:
        result = blocked(exc, stage)
    payload = json.dumps(result, ensure_ascii=True, indent=2)
    if args.out:
        with tempfile.NamedTemporaryFile(dir=args.out.parent, delete=False) as tmp:
            tmp.write(payload.encode("utf-8"))
        try:
            os.replace(tmp.name, args.out)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    print(json.dumps({k: v for k, v in result.items() if k != "selected"}) if args.out else payload)
    return 2 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    sys.exit(main())
