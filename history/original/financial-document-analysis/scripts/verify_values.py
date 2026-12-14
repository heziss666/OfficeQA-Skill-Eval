#!/usr/bin/env python3
"""数值核验工具：单位换算、合计核对、去重识别、跨期突变检测、跨文档重复披露比对。

设计原则（对应 skill-knowledge.md 规则 03/05/10/11/12/13 与工作记录）：
- 区分「重复数据记录」「不同期间的相同金额」「跨期异常变化」「重复披露」，
  禁止因数值相同直接删除记录或修改原始值。
- 合计核对要识别「小计与明细重复相加」的风险。
- 跨文档比较先确定统计对象、指标、统计期间、单位、统计范围、数据版本，
  再比较金额差异。

只读、幂等；结果以 JSON 输出到 stdout。

通用输入（JSON 文件或 stdin 用 "-"）：
  {"records": [
    {"entity":"教育部","metric":"支出","period":"2022","unit":"亿元",
     "scope":"中央","version":"决算","value":1234.5,"role":"detail",
     "parent":"全国","source":"报告A"}
  ]}

子命令：
  normalize  单位换算        --to 亿元
  sum-check  合计核对        --tol 0.01
  dedup      去重识别
  mutation   跨期突变检测    --threshold 50
  cross      跨文档比对      --input2 另一份记录
"""

import argparse
import json
import math
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

UNITS = {
    "元": 1.0, "人民币元": 1.0, "rmb": 1.0, "yuan": 1.0, "": 1.0,
    "千元": 1e3, "thousand": 1e3, "thousand yuan": 1e3,
    "万元": 1e4, "十万元": 1e5,
    "百万元": 1e6, "百万": 1e6, "million": 1e6,
    "千万元": 1e7,
    "亿元": 1e8, "亿": 1e8, "hundred million": 1e8,
    "十亿元": 1e9, "billion": 1e9,
    "百亿元": 1e10,
}

UNIT_ALIAS = {
    "人民币": "元", "元人民币": "元", "RMB": "rmb", "RMB元": "元",
    "万元人民币": "万元", "亿元人民币": "亿元", "千元人民币": "千元",
}


def canonical_unit(unit):
    u = (unit or "").strip()
    if u in UNIT_ALIAS:
        u = UNIT_ALIAS[u]
    low = u.lower()
    for key in UNITS:
        if key == u or key == low:
            return key
    return u


def unit_factor(unit):
    key = canonical_unit(unit)
    return UNITS.get(key, UNITS.get(key.lower(), None))


def parse_value(v):
    if isinstance(v, (int, float)):
        return float(v)
    if v is None:
        return None
    s = str(v).replace(",", "").replace("，", "").strip()
    if not s or s in ("-", "—", "N/A", "n/a", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_records(path):
    if path == "-":
        raw = sys.stdin.read()
    else:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            raw = fh.read()
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "records" in data:
        return data["records"]
    return []


def _f(v):
    return None if v is None else round(v, 6)


def cmd_normalize(args):
    records = load_records(args.input)
    target = args.to
    tkey = canonical_unit(target)
    tfactor = unit_factor(target)
    if tfactor is None:
        print(json.dumps({"error": "无法识别的目标单位: %s" % target}, ensure_ascii=False))
        return 2
    out = []
    issues = []
    for r in records:
        val = parse_value(r.get("value"))
        f = unit_factor(r.get("unit"))
        if val is None:
            issues.append({"entity": r.get("entity"), "message": "数值缺失或无法解析"})
            out.append(dict(r, normalized_value=None, normalized_unit=tkey))
            continue
        if f is None:
            issues.append({"entity": r.get("entity"), "unit": r.get("unit"),
                           "message": "单位无法识别，未做换算"})
            out.append(dict(r, normalized_value=_f(val), normalized_unit=r.get("unit")))
            continue
        out.append(dict(r, normalized_value=_f(val * f / tfactor), normalized_unit=tkey))
    print(json.dumps({"target_unit": tkey, "records": out, "issues": issues},
                     ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def _group_key(r):
    return str(r.get("parent") or "")


def cmd_sum_check(args):
    records = load_records(args.input)
    tol = args.tol
    groups = {}
    for r in records:
        groups.setdefault(_group_key(r), []).append(r)

    results = []
    for gkey, recs in groups.items():
        totals = [r for r in recs if str(r.get("role", "")).lower() in ("total", "总计", "合计")]
        subtotals = [r for r in recs if str(r.get("role", "")).lower() in ("subtotal", "小计")]
        details = [r for r in recs if str(r.get("role", "")).lower() not in ("total", "总计", "合计", "subtotal", "小计")]

        units = {canonical_unit(r.get("unit", "")) for r in recs if r.get("value") is not None}
        unit_mismatch = len([u for u in units if u]) > 1

        def safe_sum(items):
            s = 0.0
            for r in items:
                v = parse_value(r.get("value"))
                f = unit_factor(r.get("unit"))
                if v is None or f is None:
                    continue
                s += v * f
            return s

        detail_sum = safe_sum(details)
        subtotal_sum = safe_sum(subtotals)
        total_val = None
        for r in totals:
            v = parse_value(r.get("value"))
            f = unit_factor(r.get("unit"))
            if v is not None and f is not None:
                total_val = v * f

        flags = []
        if unit_mismatch:
            flags.append("组内单位不一致，已统一按基准单位(元)求和，请核对原始单位")
        if subtotals and details:
            flags.append("同时存在小计与明细，警惕'小计+明细重复相加'")
        if totals:
            if subtotal_sum and details:
                # 总计若等于小计之和，说明小计已含明细，不应再叠加明细
                if math.isclose(total_val, subtotal_sum, rel_tol=1e-6, abs_tol=tol):
                    flags.append("总计≈小计之和，明细不应重复计入")
                elif math.isclose(total_val, detail_sum, rel_tol=1e-6, abs_tol=tol):
                    flags.append("总计≈明细之和，小计为中间项不应叠加")
                else:
                    flags.append("总计与明细/小计均不匹配，需回查原始表")

        diff = None
        if totals and total_val is not None:
            ref = subtotal_sum if (subtotals and math.isclose(total_val, subtotal_sum, rel_tol=1e-6, abs_tol=tol)) else detail_sum
            diff = _f(total_val - ref)

        results.append({
            "group": gkey,
            "total_value": _f(total_val),
            "detail_sum": _f(detail_sum),
            "subtotal_sum": _f(subtotal_sum),
            "diff": diff,
            "unit_mismatch": unit_mismatch,
            "flags": flags,
        })

    print(json.dumps({"groups": results}, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def _identity(r):
    return tuple(str(r.get(k) or "") for k in ("entity", "metric", "period", "unit", "scope", "version"))


def cmd_dedup(args):
    records = load_records(args.input)
    seen = {}
    duplicates = []
    same_value_diff_period = {}
    for idx, r in enumerate(records):
        key = _identity(r)
        val = parse_value(r.get("value"))
        seen.setdefault(key, []).append(idx)

    for key, idxs in seen.items():
        if len(idxs) > 1:
            duplicates.append({"key": dict(zip(("entity", "metric", "period", "unit", "scope", "version"), key)),
                               "count": len(idxs), "records": [records[i] for i in idxs]})

    # 相同金额但不同期间（非重复，仅提示）
    val_period = {}
    for r in records:
        v = parse_value(r.get("value"))
        if v is None:
            continue
        e = r.get("entity"); m = r.get("metric")
        key = (e, m, v)
        val_period.setdefault(key, []).append(r.get("period"))
    for (e, m, v), periods in val_period.items():
        if len(set(p for p in periods if p)) > 1:
            same_value_diff_period.setdefault("%s/%s" % (e, m), []).append(
                {"value": _f(v), "periods": sorted(set(p for p in periods if p))})

    print(json.dumps({
        "duplicate_records": duplicates,
        "same_value_different_period": same_value_diff_period,
        "note": "以上仅为提示，禁止因数值相同直接删除记录或修改原始值",
    }, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_mutation(args):
    records = load_records(args.input)
    threshold = args.threshold
    groups = {}
    for r in records:
        f = unit_factor(r.get("unit"))
        v = parse_value(r.get("value"))
        if v is None or f is None:
            continue
        key = (r.get("entity"), r.get("metric"), r.get("scope"), canonical_unit(r.get("unit")))
        groups.setdefault(key, []).append((str(r.get("period")), v * f, r))

    flagged = []
    for key, items in groups.items():
        items.sort(key=lambda x: x[0])
        for i in range(1, len(items)):
            prev_p, prev_v, _ = items[i - 1]
            cur_p, cur_v, cur_r = items[i]
            if prev_v in (0, None):
                continue
            ratio = (cur_v - prev_v) / abs(prev_v) * 100
            if abs(ratio) >= threshold:
                flagged.append({
                    "entity": key[0], "metric": key[1], "scope": key[2], "unit": key[3],
                    "from_period": prev_p, "to_period": cur_p,
                    "from_value": _f(prev_v), "to_value": _f(cur_v),
                    "change_pct": _f(ratio),
                    "message": "跨期突变 ≥ %s%%，异常仅触发复核，禁止自动改数" % threshold,
                })

    flagged.sort(key=lambda x: -abs(x["change_pct"]))
    print(json.dumps({"threshold_pct": threshold, "flagged": flagged},
                     ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_cross(args):
    recs_a = load_records(args.input)
    recs_b = load_records(args.input2) if args.input2 else []

    # 若仅一份输入，按 source 字段拆分
    if not recs_b:
        srcs = {}
        for r in recs_a:
            srcs.setdefault(str(r.get("source") or ""), []).append(r)
        src_list = [s for s in srcs if s]
        if len(src_list) >= 2:
            recs_a = srcs[src_list[0]]
            recs_b = srcs[src_list[1]]

    def index(recs):
        idx = {}
        for r in recs:
            key = (str(r.get("entity")), str(r.get("metric")), str(r.get("period")))
            idx[key] = r
        return idx

    ia = index(recs_a)
    ib = index(recs_b)
    out = []
    for key in ia:
        if key not in ib:
            continue
        a, b = ia[key], ib[key]
        va, vb = parse_value(a.get("value")), parse_value(b.get("value"))
        fa, fb = unit_factor(a.get("unit")), unit_factor(b.get("unit"))
        ca, cb = canonical_unit(a.get("unit")), canonical_unit(b.get("unit"))

        # 先核对口径，再比金额
        scope_mismatch = str(a.get("scope") or "") != str(b.get("scope") or "")
        version_mismatch = str(a.get("version") or "") != str(b.get("version") or "")
        unit_mismatch = ca != cb

        amount_diff = None
        if va is not None and vb is not None and fa is not None and fb is not None:
            amount_diff = _f(va * fa - vb * fb)

        item = {
            "entity": key[0], "metric": key[1], "period": key[2],
            "value_a": va, "value_b": vb,
            "unit_a": a.get("unit"), "unit_b": b.get("unit"),
            "scope_a": a.get("scope"), "scope_b": b.get("scope"),
            "version_a": a.get("version"), "version_b": b.get("version"),
            "amount_diff": amount_diff,
            "warnings": [],
        }
        if scope_mismatch:
            item["warnings"].append("统计范围不一致，需先核对再比较金额")
        if version_mismatch:
            item["warnings"].append("数据版本不一致（可能有修订），需先核对再比较金额")
        if unit_mismatch:
            item["warnings"].append("单位不一致，金额差异已按基准单位(元)换算")
        if amount_diff is not None and not (scope_mismatch or version_mismatch) and not math.isclose(amount_diff, 0, rel_tol=1e-6, abs_tol=0.01):
            item["warnings"].append("金额差异非零，请回查修订脚注/分类变动/期间")

        out.append(item)

    print(json.dumps({"compared": out}, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="财务数值核验：换算/合计/去重/突变/跨文档比对")
    ap.add_argument("--pretty", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("normalize", help="单位换算")
    p1.add_argument("--input", required=True)
    p1.add_argument("--to", default="元")

    p2 = sub.add_parser("sum-check", help="合计与明细核对")
    p2.add_argument("--input", required=True)
    p2.add_argument("--tol", type=float, default=0.01)

    p3 = sub.add_parser("dedup", help="重复记录识别")
    p3.add_argument("--input", required=True)

    p4 = sub.add_parser("mutation", help="跨期突变检测")
    p4.add_argument("--input", required=True)
    p4.add_argument("--threshold", type=float, default=50.0)

    p5 = sub.add_parser("cross", help="跨文档重复披露比对")
    p5.add_argument("--input", required=True)
    p5.add_argument("--input2", default="")

    args = ap.parse_args(argv)
    return {
        "normalize": cmd_normalize,
        "sum-check": cmd_sum_check,
        "dedup": cmd_dedup,
        "mutation": cmd_mutation,
        "cross": cmd_cross,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
