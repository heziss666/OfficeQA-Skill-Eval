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


def cell_info(c):
    require(isinstance(c, dict), "invalid candidate")
    doc, loc = c.get("doc"), c.get("loc")
    require(all(text(v) and v.lower() not in {"x", "-", "?", "n/a", "unknown"}
                for v in (doc, loc)), "incomplete source")
    doc = posixpath.normpath(doc.replace("\\", "/")).casefold()
    require(doc not in {"", ".", ".."}, "invalid doc")
    require(text(c.get("unit")), "missing unit")
    require(not c.get("marker") or text(c.get("note")), "missing footnote")
    raw = str(c.get("value"))
    require(re.fullmatch(r"[+-]?[0-9]{1,48}(?:\.[0-9]{1,30})?", raw), "invalid decimal")
    return (doc, loc.casefold()), Decimal(raw)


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


def resolve(row, required, allow_gaps):
    require(not row.keys() - {"period", "metric", "primary", "followup", "alternatives",
                              "selected_id", "resolution"}, "unexpected record field")
    candidates = {"primary": row.get("primary")}
    extra = row.get("alternatives", {})
    require(isinstance(extra, dict) and all(text(k) for k in extra)
            and not {"primary", "followup"}.intersection(extra), "invalid alternatives")
    candidates.update(extra)
    gap = None
    follow = row.get("followup")
    if required or follow is not None:
        require(isinstance(follow, dict), "missing followup")
        status = follow.get("status")
        require(status in ("found", "incomparable", "not_found", "unavailable"), "unchecked followup")
        if status != "found":
            require(text(follow.get("note")), "missing search evidence or reason")
            require(allow_gaps or not required, "gap not permitted")
            gap = status
        if status in ("found", "incomparable"):
            candidates["followup"] = follow
        else:
            require("value" not in follow, "unexpected value for missing disclosure")

    selected = row.get("selected_id")
    require(text(selected) and selected in candidates, "invalid selected_id")
    require(not (gap and selected == "followup"), "invalid choice for gap")
    seen, amounts = set(), {}
    for key, c in candidates.items():
        location, value = cell_info(c)
        require(location not in seen, "duplicate source")
        seen.add(location)
        if key == "followup":
            require(location[0] != primary_doc, "followup must use another document")
            if gap:
                continue
        if key == "primary":
            primary_doc = location[0]
        require(c["unit"] == candidates["primary"]["unit"], "normalize units first")
        amounts[key] = value

    with localcontext() as ctx:
        ctx.prec = 82
        deltas = {k: str(v - amounts["primary"]) for k, v in amounts.items()
                  if v != amounts["primary"]}
    verify_amount(candidates[selected], amounts[selected])
    decision = row.get("resolution", {})
    require(isinstance(decision, dict), "invalid resolution")
    kind = decision.get("type", "matched")
    if deltas or kind != "matched":
        require(kind in ("corrected", "reclassified", "rounding", "scope", "as_reported")
                and text(decision.get("reason")), "unresolved conflict " + str(deltas))
    return {"id": selected, "value": str(amounts[selected]), "unit": candidates[selected]["unit"],
            "resolution": kind, "deltas": deltas}, gap


def validate(task, records):
    require(isinstance(task, dict) and isinstance(records, list), "expected task object and record array")
    periods = names(task.get("periods"), "periods")
    metrics = names(task.get("metrics"), "metrics")
    cross = names(task.get("cross_check"), "cross_check", empty=True)
    require(set(cross) <= set(metrics), "unknown cross_check metric")
    require(all(text(task.get(k)) for k in ("scope", "operation", "output_format")), "incomplete task")
    require(isinstance(task.get("allow_gaps"), bool), "allow_gaps must be boolean")
    expected = {(p, m) for p in periods for m in metrics}
    seen, selected, issues, limits, warnings = set(), {}, [], [], []
    units, amounts = {}, {}
    for index, row in enumerate(records, 1):
        try:
            require(isinstance(row, dict), "not a record")
            p, m = row.get("period"), row.get("metric")
            require(text(p) and text(m) and (p, m) in expected, "unknown period or metric")
            require((p, m) not in seen, "duplicate period/metric")
            seen.add((p, m))
            item, gap = resolve(row, m in cross, task["allow_gaps"])
            require(units.setdefault(m, item["unit"]) == item["unit"], "mixed units across periods")
            key = (m, Decimal(item["value"]))
            if key in amounts:
                warnings.append({"same_value": [amounts[key], p], "metric": m})
            amounts[key] = p
            selected.setdefault(p, {})[m] = item
            if gap:
                limits.append({"period": p, "metric": m, "gap": gap})
        except ValueError as exc:
            issues.append({"row": index, "error": str(exc)})
    issues.extend({"missing": pair} for pair in sorted(expected - seen))
    status = "blocked" if issues else "ready_with_limitations" if limits else "ready"
    return {"status": status, "issues": issues, "limitations": limits, "warnings": warnings,
            "selected": {} if issues else selected}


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
