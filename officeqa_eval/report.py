"""Compact reader views. Full evidence and provenance live in sibling JSON."""

from .analysis import aggregate, template, validate
from .io import read, save


def show(n):
    return "—" if n is None else str(n)


def rate(s):
    return " / ".join(
        f"{s[k]:.0%}" if s[k] is not None else "—" for k in ("pass_rate", "coverage")
    )


def report(r, out):
    p = out / "reports" / r["key"]
    save(p.with_suffix(".json"), r)
    lines = [
        f"# {r['key']} · {r['version']}",
        "",
        f"交付 {r['outcome']['answer']}　官方得分 {show(r['outcome']['score'])}　{r['outcome']['status']}",
        "",
        "## 逐项判定",
        "",
        "|项|状态|判据及观察|事件序号|",
        "|---|---|---|---|",
    ]
    for x in r["process"] + r["skill"]:
        lines.append(
            "|{} {}|{}|{}|{}|".format(
                x["rule"],
                x["target"],
                x["verdict"],
                x["reason"],
                ", ".join(i.split(":")[-1] for i in x["refs"]),
            )
        )
    lines += ["", "## 诊断与重放", ""]
    for x in r["diagnosis"]:
        lines.append(
            "- {} · {} · {} · {}".format(
                x["type"], x["position"], x["state"], x["impact"]
            )
        )
    for item in r["process"]:
        details = item["details"]
        if details.get("differences"):
            lines += ["", "|年度|实际采用|参考差额|", "|---|---:|---:|"]
            for y, v in details["differences"].items():
                lines.append(f"|{y}|{v['actual']}|{v['expected']}|")
            if details.get("consistent_with_omitting"):
                lines += [
                    "",
                    "逐年金额与漏掉这些组成项的唯一子集相符："
                    + ", ".join(details["consistent_with_omitting"])
                    + "。属于数值推断。",
                ]
    rep = r["replay"]
    if rep.get("input_sufficient"):
        lines += ["", f"只替换输入即可消除 {rep['input_effect']} 的绝对误差。"]
    lines += [
        "",
        rep.get("reason", rep["status"]),
        " · ".join(k + " = " + v["value"] for k, v in rep["arms"].items()),
        "",
        "以受限函数重构年度向量后的计算。不同输入随相同局部计算得到的变化不能说明模型动机。",
        "",
        "## 资源",
        "",
        " · ".join(
            f"{k} = {show(r['resources'].get(k))}"
            for k in [
                "scope",
                "totalTokens",
                "call_count",
                "failed_tools",
                "wall_ms",
                "turn_union_ms",
                "between_turns_ms",
                "tool_union_ms",
            ]
        ),
        "",
        "完整引用和差异见同名 JSON。",
    ]
    p.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def finish(out, rows, labels=None):
    metrics = aggregate(rows)
    save(out / "comparison.json", metrics)
    save(out / "labels-template.json", template(rows))
    save(out / "meta.json", validate(rows, read(labels) if labels else None))
    lines = [
        "# OfficeQA-Eval · 离线轨迹对照",
        "",
        "过程与遵循各列为已判定项通过率 / 覆盖率。破折号表示不可计算。连续会话的资源只在会话账本中出现一次。",
        "",
        "|运行|官方得分|过程|遵循|原生 Token|活动秒|工具|数值重放 A/B/C/D|",
        "|---|---|---|---|---:|---:|---:|---|",
    ]
    for r in rows:
        res = r["resources"]
        key = r["key"]
        lines.append(
            "|"
            + "|".join(
                [
                    f"[{key}](reports/{key}.md)",
                    show(r["outcome"]["score"]),
                    rate(r["quality"]),
                    rate(r["compliance"]),
                    *[
                        show(res.get(k))
                        for k in ("totalTokens", "legacy_seconds", "call_count")
                    ],
                    " / ".join(
                        r["replay"]["arms"].get(k, {}).get("value", "—") for k in "ABCD"
                    ),
                ]
            )
            + "|"
        )
    lines += [
        "",
        "## 条件分组",
        "",
        "|版本|调度|题数|可评分数|答对|完成率|续接|",
        "|---|---|---|---|---|---|---|",
    ]
    for g in metrics["groups"]:
        lines.append(
            "|"
            + "|".join(
                str(g[k])
                for k in [
                    "version",
                    "mode",
                    "n",
                    "scored",
                    "correct",
                    "completion",
                    "resumed",
                ]
            )
            + "|"
        )
    lines += [
        "",
        "同题配对、逐项分母与缺失情况见 comparison.json。仅作描述性比较，无法推断 Skill 因果效果。无人工标签时 meta.json 标记未验证。",
    ]
    (out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
