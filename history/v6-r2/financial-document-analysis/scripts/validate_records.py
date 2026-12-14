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
    require(isinstance(values, list) and (values or empty)
            and all(text(v) for v in values) and len(set(values)) == len(values), key)
    return values


def decimal(s):
    require(isinstance(s, str) and re.fullmatch(r"[+-]?[0-9]{1,48}(?:\.[0-9]{1,30})?", s),
            "expected decimal string")
    return Decimal(s)


def fields(item, keys, message):
    require(isinstance(item, dict) and all(text(item.get(k)) for k in keys.split()), message)


def source(c):
    fields(c, "doc loc", "incomplete source")
    doc = posixpath.normpath(c["doc"].replace("\\", "/")).casefold()
    doc = re.sub(r"\.(pdf|json|html?|txt|ocr|md)$", "", doc)
    require(doc not in ("", ".", "..", "x", "-", "?", "n/a", "unknown") and
            c["loc"].casefold() not in ("x", "-", "?", "n/a", "unknown"), "invalid source")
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
            require(c.get("sign", 1) in (1, -1) and type(c.get("sign", 1)) is int
                    and raw * scale * c.get("sign", 1) == amount, "unit conversion or sign mismatch")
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
    require(isinstance(definitions, dict) and set(definitions) == set(metrics)
            and all(text(v) for v in definitions.values()), "define each metric")
    cross = names(task.get("cross_check"), "cross_check", empty=True)
    require(set(cross) <= set(metrics), "unknown cross_check metric")
    exempt = task.get("exemptions", {})
    require(isinstance(exempt, dict) and set(exempt) == set(metrics) - set(cross)
            and all(text(v) for v in exempt.values()), "justify each exemption from cross_check")
    require(type(task.get("allow_gaps")) is bool, "allow_gaps must be boolean")
    require(not task["allow_gaps"] or text(task.get("gap_reason")), "state why gaps are permitted")
    return {(p, m) for p in periods for m in metrics}


def candidates(row, required):
    require(not row.keys() - {"period", "metric", "primary", "followup", "alternatives",
                              "selected_id", "resolution", "repeat_review"}, "unexpected record field")
    cells = {"primary": row.get("primary")}
    extra = row.get("alternatives", {})
    require(isinstance(extra, dict) and all(text(k) for k in extra)
            and not {"primary", "followup"}.intersection(extra), "invalid alternatives")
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
            searches = follow.get("searches")
            require(isinstance(searches, list) and searches, "record the attempted search")
            for attempt in searches:
                fields(attempt, "doc loc query result", "incomplete search")
                require(source(attempt)[0] != source(cells["primary"])[0], "search another report")
    seen, amounts = set(), {}
    for key, c in cells.items():
        location, value = cell_info(c)
        require(location not in seen, "duplicate source")
        seen.add(location)
        verify_amount(c, value)
        if key == "followup":
            require(location[0] != source(cells["primary"])[0], "followup must use another document")
            if gap:
                continue
        require(c["unit"] == cells["primary"]["unit"], "normalize comparable units first")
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
        require((kind == "matched" and not deltas) or kind in
                ("corrected", "reclassified", "rounding", "scope", "as_reported"),
                "resolve comparable candidates before calculation")
    return {"id": selected, "value": str(amounts[selected]), "unit": cells[selected]["unit"],
            "resolution": kind, "deltas": deltas}


def inspect_records(task, records, stage):
    expected = task_scope(task)
    require(isinstance(records, list), "expected record array")
    seen, selected, issues, limits, warnings, units = set(), {}, [], [], [], {}
    index_by_key = {}
    for index, row in enumerate(records, 1):
        try:
            require(isinstance(row, dict), "invalid row")
            p, m = row.get("period"), row.get("metric")
            require(text(p) and text(m) and (p, m) in expected, "unknown period or metric")
            require((p, m) not in seen, "duplicate period/metric")
            seen.add((p, m))
            required = m in task["cross_check"]
            cells, amounts, gap = candidates(row, required)
            if gap:
                require(not required or task["allow_gaps"], "required gap not permitted")
                (limits if required else warnings).append({"period": p, "metric": m, "gap": gap})
            if stage == "collect":
                continue
            item = choose(row, cells, amounts)
            require(units.setdefault(m, item["unit"]) == item["unit"], "mixed units across periods")
            selected.setdefault(p, {})[m] = item
            index_by_key[p, m] = row
        except ValueError as exc:
            issues.append({"row": index, "error": str(exc)})
    issues.extend({"missing": pair} for pair in sorted(expected - seen))
    if not issues and stage == "verify":
        first = {}
        for p in task["periods"]:
            for m in task["metrics"]:
                value = selected[p][m]["value"]
                prior = first.setdefault((m, Decimal(value)), p)
                if prior == p:
                    continue
                review = index_by_key[p, m].get("repeat_review")
                warning = {"same_value": [prior, p], "metric": m, "value": value}
                warnings.append(warning)
                if not (isinstance(review, dict) and review.get("period") == prior
                        and review.get("value") == value and text(review.get("note"))):
                    issues.append(dict(warning, error="repeat_review required on later row"))
    status = "blocked" if issues else ("ready_with_limitations" if limits else "ready")
    return {"status": status, "issues": issues, "limitations": limits, "warnings": warnings,
            "selected": selected if not issues and stage == "verify" else {}}


def validate(task, records):
    try:
        return inspect_records(task, records, "verify")
    except ValueError as e:
        return {"status": "blocked", "issues": [str(e)], "selected": {}, "warnings": [], "limitations": []}


def unique_keys(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path)
    parser.add_argument("records", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out and args.out.resolve() in {args.task.resolve(), args.records.resolve(), Path(__file__).resolve()}:
        parser.error("output cannot replace an input")
    try:
        data = [p.read_bytes() for p in (args.task, args.records)]
        result = validate(*(json.loads(b.decode("utf-8-sig"), parse_float=Decimal,
                                       object_pairs_hook=unique_keys) for b in data))
        result["sha256"] = {k: hashlib.sha256(b).hexdigest()
                            for k, b in zip(("task", "records"), data)}
    except (OSError, ValueError, RecursionError) as exc:
        result = {"status": "blocked", "issues": [str(exc)], "selected": {}}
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
