import csv

from .io import save


def audit(out, ledger):
    rows = []
    for run, x in ledger.items():
        a = x["metrics"]
        q = x["quality"]
        rows.append(
            dict(
                session=run,
                mode=x["mode"],
                steps=a["steps"],
                calls=a["call_count"],
                paired=a["paired"],
                failed=a["failed_tools"],
                duplicates=q["duplicates"],
                native=a["native"]["totalTokens"],
                historical=(a["legacy"] or {}).get("totalTokens"),
                delta=a["delta"],
                missing_steps=a["steps"] - a["usage_steps"],
                changed_steps=len(a["differences"]),
                wall_ms=a["wall_ms"],
                gap_ms=a["between_turns_ms"],
                legacy_seconds=a["legacy_seconds"],
                warnings=len(q["warnings"]),
            )
        )
    singles = [x for x in rows if x["mode"] == "single"]
    totals = {}
    for key in [
        "steps",
        "calls",
        "paired",
        "failed",
        "native",
        "historical",
        "delta",
        "missing_steps",
        "changed_steps",
    ]:
        vals = [x[key] for x in singles if x[key] is not None]
        totals[key] = sum(vals) if vals else None
    totals["affected_runs"] = sum(bool(x["changed_steps"]) for x in singles)
    totals["sessions"] = len(singles)
    save(
        out / "audit.json",
        dict(single=totals, batch=[x for x in rows if x["mode"] == "batch"]),
    )
    if rows:
        with (out / "audit.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0])
            w.writeheader()
            w.writerows(rows)
    lines = [
        "# 日志质量与资源审计",
        "",
        "只合计独立运行，缺项不补零。历史 step_end 与原生 assistant/message 分开统计。",
        "",
        "|独立会话|步骤|工具|配对|历史 Token|原生 Token|差异|涉及步骤|未报告步骤|",
        "|---|---|---|---|---|---|---|---|---|",
        "|"
        + "|".join(
            str(totals[k])
            for k in (
                "sessions",
                "steps",
                "calls",
                "paired",
                "historical",
                "native",
                "delta",
                "changed_steps",
                "missing_steps",
            )
        )
        + "|",
        "",
        "原生总量是消息上报值，不含没有收到用量的请求。缓存单列，不重复计入。详见 audit.csv 与 sessions.json 的差异事件。",
        "",
    ]
    for x in rows:
        if x["mode"] == "batch":
            lines.append(
                f"连续会话 {x['session']} 共 {x['steps']} 步，{x['calls']} 次工具调用，{x['native']} Token，{x['wall_ms']} ms。全部保留在会话层，不向单题分摊。"
            )
    (out / "audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
