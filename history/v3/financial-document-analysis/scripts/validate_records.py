"""Check a single financial series. Preserve all records and flag issues for review."""
import argparse
import json
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


def label(value):
    return value.strip() if isinstance(value, str) else ""


def check_followup(row, amount):
    other = row.get("followup")
    if not isinstance(other, dict):
        return {"type": "unchecked_followup"}
    status = other.get("status")
    note = label(other.get("note"))
    if not label(other.get("source")):
        return {"type": "missing_followup_source"}
    if status in ("not_found", "unavailable", "incomparable"):
        return {"type": "followup_" + status if note else "missing_followup_reason"}
    if status != "found":
        return {"type": "unchecked_followup"}
    if label(other.get("unit")) != label(row["unit"]):
        return {"type": "followup_unit_mismatch"}
    try:
        later = Decimal(str(other.get("value")))
        if not later.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        return {"type": "invalid_followup_value"}
    issue = {}
    if later != amount:
        issue = {"type": "amount_conflict", "delta": str(later - amount)}
    if other.get("marker") and not note:
        issue.setdefault("type", "missing_footnote")
        issue["missing_footnote"] = True
    return issue


def validate(data):
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ValueError("records must be an array")
    expected = data.get("expected")
    if not isinstance(expected, list) or not expected or not all(map(label, expected)):
        raise ValueError("expected must be a nonempty array of period names")
    expected = [p.strip() for p in expected]
    if len(set(expected)) != len(expected):
        raise ValueError("expected contains duplicate periods")

    cross = data.get("cross_check", len(expected) > 1)
    if not isinstance(cross, bool):
        raise ValueError("cross_check must be boolean")
    issues = []
    periods, units, amounts = defaultdict(list), defaultdict(list), defaultdict(list)
    valid = set()
    for i, row in enumerate(data["records"], 1):
        if not isinstance(row, dict):
            raise ValueError(f"record {i} must be an object")
        period, unit = label(row.get("period")), label(row.get("unit"))
        if period:
            periods[period].append(i)
        if unit:
            units[unit].append(i)
        missing = [k for k in ("period", "unit", "source") if not label(row.get(k))]
        raw = str(row.get("value", "")).strip()
        if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw):
            missing.append("value")
        if missing:
            issues.append({"type": "invalid_record", "row": i, "fields": missing})
            continue
        if cross or "followup" in row:
            issue = check_followup(row, Decimal(raw))
            if issue:
                issues.append({"row": i, "period": period, **issue})
        valid.add(period)
        amounts[unit, Decimal(raw)].append((period, i))

    for p in expected:
        if p not in valid:
            issues.append({"type": "missing_valid_period", "period": p})
    for p, rows in periods.items():
        if p not in expected:
            issues.append({"type": "unexpected_period", "period": p, "rows": rows})
        if len(rows) > 1:
            issues.append({"type": "multiple_records", "period": p, "rows": rows})
    if len(units) > 1:
        issues.append({"type": "mixed_units", "rows_by_unit": dict(units)})
    for (unit, amount), entries in amounts.items():
        if len({p for p, _ in entries}) > 1:
            issues.append({"type": "same_value_across_periods", "unit": unit,
                           "value": str(amount), "rows": [i for _, i in entries]})
    return {"status": "review" if issues else "ok", "issues": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON file or - for standard input")
    path = parser.parse_args().input
    try:
        raw = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
        result = validate(json.loads(raw.decode("utf-8-sig"), parse_float=Decimal))
    except (OSError, ValueError, InvalidOperation) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
