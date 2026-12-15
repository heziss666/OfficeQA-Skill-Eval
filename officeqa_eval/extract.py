"""Evidence-only readers for common Python financial calculation transcripts."""

import ast
import re
from decimal import Decimal as D
from pathlib import PureWindowsPath

from .io import digest, read, sha


def refs(*calls):
    return list(
        dict.fromkeys(v for c in calls if c for v in (c["id"], c.get("result")) if v)
    )


def scripts(calls):
    """Link a successful file write to an observed Python invocation by filename."""
    written = {}
    for c in calls:
        if c["status"] != "ok":
            continue
        a = c["_args"]
        path = PureWindowsPath(a.get("file_path", "")).name
        if c["tool"] == "edit":
            written.pop(path, None)
        if c["tool"] == "write" and path.endswith(".py"):
            written[path] = c
        if c["tool"] not in ("pwsh", "bash", "shell"):
            continue
        cmd = a.get("command", "")
        for p, w in written.items():
            if re.search(
                r'(?im)(?:^|;)\s*python(?:3|\.exe)?\s+["\x27]?(?:[^\r\n"\x27;]*[/\\])?'
                + re.escape(p)
                + r'(?=["\x27\s;]|$)',
                cmd,
            ):
                yield c, w, w["_args"]["content"]
        m = re.fullmatch(r'\s*python(?:3)?\s+-c\s+(["\x27])(.*)\1\s*', cmd, re.S)
        if m:
            yield c, None, m[2]


def formula(code):
    """Recognized restricted shapes only. Caller also verifies against observed stdout."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return
    clean = ast.unparse(tree)
    if "s = sum(trimmed, Decimal(0))" in clean:
        clean = clean.replace("mean = s /", "mean = sum(trimmed, Decimal(0)) /")
    if not re.search(r"sorted\(|\.sort\(\)", clean) or not re.search(
        r"sum\(trimmed(?:, Decimal\(0\))?\) / (?:Decimal\()?len\(trimmed\)", clean
    ):
        return
    spec = {}
    m = re.search(r"(\w+) = (int|round)\(n \* ([\d.]+|frac)\)", clean)
    if m and f"[{m[1]}:n - {m[1]}]" in clean:
        f = m[3]
        if f == "frac":
            match = re.search(r"frac = Decimal\('([\d.]+)'\)", clean)
            if not match:
                return
            f = match[1]
        spec.update(trim=f, count=m[2])
    else:
        m = re.search(r"trimmed = \w+\[(\d+):-(\d+)\]", clean)
        if not m or m[1] != m[2]:
            return
        spec["drop"] = int(m[1])
    if ".quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)" in clean:
        spec.update(arithmetic="decimal", digits=2)
    elif re.search(r"round\(\w+, 2\)", clean):
        spec.update(arithmetic="float", digits=2)
    else:
        return
    return spec


def artifacts(folder):
    names = [
        "task.json",
        "records.json",
        "validated.json",
        "calculate.py",
        "workflow.json",
        "result.json",
    ]
    hashes = {f: sha(folder / f) for f in names if (folder / f).is_file()}
    data = {f[:-5]: read(folder / f) for f in hashes if f.endswith(".json")}
    result = data.get("result", {})
    bind = all(
        hashes.get(k + ".json")
        and result.get("sha256", {}).get(k) == hashes[k + ".json"]
        and data.get("validated", {}).get("sha256", {}).get(k) == hashes[k + ".json"]
        for k in ("task", "records")
    )
    if "workflow.json" in hashes:
        bind = (
            bind
            and result.get("calculator_sha256") == hashes.get("calculate.py")
            and result.get("validated_sha256") == hashes.get("validated.json")
        )
    return dict(hashes=hashes, bound=bool(bind), _data=data)


def block(text, case):
    return next(
        (p for p in re.split(r"(?m)^#{3,} ", text) if p.startswith(case + " ")), ""
    )


def workflow(calls, case):
    for c, w, code in scripts(calls):
        part = block(c["_out"], case)
        if "workflow.py" in code and part:
            return c, w, part
    return None, None, ""


def extract(calls, folder, art, task):
    """Reconstruct inputs, independent of gold values and of the submitted answer."""
    if not task:
        return
    case = task["case"]
    data = art["_data"]
    unit = task["unit"]
    hits = []
    earlier = None
    for c, w, code in scripts(calls):
        out = c["_out"]
        years = re.findall(
            r"year=(\d{4}) transport=[\d.]+ other\(non-transport\)=([\d.]+)", out
        )
        if years:
            earlier = (
                dict((y, str(D(v).quantize(D(".01")))) for y, v in years),
                refs(w, c),
            )
        spec = formula(code)
        answer = re.search(r"(?im)^(?:rounded|final|answer):\s*(-?[\d.]+)", out)
        if not spec or not answer:
            continue
        values = {}
        path = None
        used = False
        proof = refs(w, c)
        pairs = {}
        if "other.values()" in code and re.search(r"t\s*-\s*tr", code):
            rows = re.findall(
                r"(\d{4}) total=\s*([\d.]+) transport=\s*([\d.]+) other=\s*([\d.]+)",
                out,
            )
            if not rows or any(D(a) - D(b) != D(v) for _, a, b, v in rows):
                continue
            values = {y: v for y, a, b, v in rows}
            pairs = {y: [a, b] for y, a, b, v in rows}
            path = "difference"
        elif (
            "validated.json" in code
            and "selected" in code
            and re.search(r"total\s*-\s*transport", code)
        ):
            values = dict(re.findall(r"(?m)^(\d{4}) ([-\d.]+)\s*$", out))
            path = "difference"
            sel = data.get("validated", {}).get("selected", {})
            pairs = {
                y: [r["total"]["value"], r["transport"]["value"]]
                for y, r in sel.items()
                if "total" in r and "transport" in r
            }
            used = (
                art["bound"]
                and values.keys() == pairs.keys()
                and all(
                    D(pairs[y][0]) - D(pairs[y][1]) == D(v) for y, v in values.items()
                )
            )
        else:
            digits = re.search(r"vals\s*=\s*\[([0-9.,\s]+)\]", code)
            if not digits or not earlier:
                continue
            inputs = [v.strip() for v in digits[1].split(",") if v.strip()]
            if sorted(map(D, inputs)) != sorted(map(D, earlier[0].values())):
                continue
            values = earlier[0]
            proof = earlier[1] + proof
            path = "components"
        if values:
            hits.append(
                dict(
                    values=values,
                    formula=spec,
                    output=answer[1],
                    path=path,
                    unit=unit,
                    used=used,
                    refs=proof,
                    seq=c["seq"],
                    pairs=pairs,
                    code_hash=digest(code),
                    origin="derived",
                )
            )
    c, w, part = workflow(calls, case)
    if c and art["bound"] and "calculate.py" in art["hashes"]:
        code = (folder / "calculate.py").read_text(encoding="utf-8-sig")
        spec = formula(code)
        output = re.search(r"RESULT answer = ([-\d.]+)", part)
        sel = data["validated"]["selected"]
        keys = set(re.findall(r'row\[p\]\["([^"]+)"\]', code))
        if (
            spec
            and output
            and len(keys) == 1
            and "json.load(sys.stdin)" in code
            and data["result"]["answer"] == output[1]
        ):
            k = keys.pop()
            values = {y: row[k]["value"] for y, row in sel.items() if k in row}
            records = data.get("records", [])
            comps = {
                row["period"]: [
                    v["value"] for v in row["primary"].get("components", [])
                ]
                for row in records
                if row["metric"] == k and row.get("selected_id") == "primary"
            }
            trial = next(
                (
                    x
                    for x in calls
                    if x["seq"] < c["seq"] and case + " trimmed mean =" in x["_out"]
                ),
                None,
            )
            return dict(
                values=values,
                unit=unit,
                formula=spec,
                output=output[1],
                path="selected",
                used=True,
                refs=refs(w, c),
                seq=c["seq"],
                components=comps,
                trial_refs=refs(trial),
                trial_values=dict(
                    re.findall(
                        re.escape(case) + r" (\d{4}): \w+ = ([\d.]+)", trial["_out"]
                    )
                )
                if trial
                else {},
                code_hash=art["hashes"]["calculate.py"],
                origin="derived",
            )
    if hits:
        return hits[-1]
