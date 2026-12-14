#!/usr/bin/env python3
"""功能测试：用独立构造的合成数据验证三个脚本的核心行为。

不使用任何真实评测集的题目与答案。测试通过临时目录构造夹具，调用脚本子进程，
解析其 JSON 输出并断言预期行为。

运行：python tests/run_tests.py
退出码：0=全部通过，1=存在失败
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")

TABLE_EXTRACT = os.path.join(SCRIPTS, "table_extract.py")
DOC_SEARCH = os.path.join(SCRIPTS, "document_search.py")
VERIFY = os.path.join(SCRIPTS, "verify_values.py")

PASS = []
FAIL = []


def run_py(script, *args):
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    proc = subprocess.run(
        [sys.executable, script, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError("脚本退出码 %d\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr))
    return json.loads(proc.stdout)


def write(path, content):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  PASS  %s" % name)
    else:
        FAIL.append(name)
        print("  FAIL  %s  %s" % (name, detail))


def main():
    tmp = tempfile.mkdtemp(prefix="fin_skill_test_")
    print("临时目录: %s" % tmp)

    # ── 1. 正常表格提取 ─────────────────────────────
    html_normal = """<table>
<tr><th>部门</th><th>金额</th></tr>
<tr><td>教育部</td><td>100</td></tr>
<tr><td>科技部</td><td>200</td></tr>
</table>"""
    f = os.path.join(tmp, "normal.html")
    write(f, html_normal)
    r = run_py(TABLE_EXTRACT, f)
    t = r["tables"][0]
    check("正常表格提取 state=success", t["state"] == "success", str(t["state"]))
    check("正常表格提取 2 行数据", t["row_count"] == 2, str(t["row_count"]))

    # ── 2. 多行 HTML ─────────────────────────────
    html_multiline = """
    <html>
      <body>
        <table>
          <tr>
            <th>部门</th>
            <th>金额</th>
          </tr>
          <tr>
            <td>教育部</td>
            <td>100</td>
          </tr>
        </table>
      </body>
    </html>
    """
    f = os.path.join(tmp, "multiline.html")
    write(f, html_multiline)
    r = run_py(TABLE_EXTRACT, f)
    t = r["tables"][0]
    check("多行 HTML 解析 success", t["state"] == "success", str(t["state"]))
    check("多行 HTML 行名保留", t["rows"][0]["cells"][0] == "教育部", str(t["rows"]))

    # ── 3. br 换行及金额分隔（金额粘连） ─────────────
    html_br = """<table>
<tr><th>部门</th><th>金额</th></tr>
<tr><td>教育部</td><td>1,234<br>5,678</td></tr>
</table>"""
    f = os.path.join(tmp, "br_amount.html")
    write(f, html_br)
    r = run_py(TABLE_EXTRACT, f)
    t = r["tables"][0]
    check("br 金额粘连判定 ambiguous", t["state"] == "ambiguous", str(t["state"]))
    check("金额粘连有 warning", any("金额粘连" in w for w in t["warnings"]), str(t["warnings"]))

    # ── 4. 多级表头和父子分类 ───────────────────────
    html_multi = """<table>
<tr><th>类别</th><th colspan="2">支出</th></tr>
<tr><th></th><th>预算</th><th>决算</th></tr>
<tr><td>教育部</td><td>100</td><td>110</td></tr>
</table>"""
    f = os.path.join(tmp, "multiheader.html")
    write(f, html_multi)
    r = run_py(TABLE_EXTRACT, f)
    t = r["tables"][0]
    check("多级表头 header_row_count=2", t["header_row_count"] == 2, str(t["header_row_count"]))
    check("多级表头路径 支出/预算", "支出 / 预算" in t["headers"], str(t["headers"]))
    check("多级表头路径 支出/决算", "支出 / 决算" in t["headers"], str(t["headers"]))

    # ── 5. 跨页续表 ───────────────────────────────
    html_cont = """<table>
<tr><th>部门</th><th>金额</th></tr>
<tr><td>教育部</td><td>100</td></tr>
</table>
<table>
<tr><th>部门</th><th>金额</th></tr>
<tr><td>科技部</td><td>200</td></tr>
</table>"""
    f = os.path.join(tmp, "continuation.html")
    write(f, html_cont)
    r = run_py(TABLE_EXTRACT, f)
    check("跨页续表检测到 2 张表", len(r["tables"]) == 2, str(len(r["tables"])))
    t1 = r["tables"][1]
    check("续表候选标记", t1["continuation_candidate"] is True, str(t1["continuation_candidate"]))
    check("续表不自动合并(state=ambiguous)", t1["state"] == "ambiguous", str(t1["state"]))

    # ── 6. 逻辑行数量不一致 ────────────────────────
    html_inconsistent = """<table>
<tr><th>部门</th><th>金额</th><th>单位</th></tr>
<tr><td>教育部</td><td>100</td></tr>
</table>"""
    f = os.path.join(tmp, "inconsistent.html")
    write(f, html_inconsistent)
    r = run_py(TABLE_EXTRACT, f)
    t = r["tables"][0]
    check("逻辑行数量不一致判定 ambiguous", t["state"] == "ambiguous", str(t["state"]))
    check("逻辑行不一致有 warning", any("逻辑行数量不一致" in w for w in t["warnings"]), str(t["warnings"]))

    # ── 7. 缺失年度（未命中范围统计） ────────────────
    for yr in ("2020", "2022", "2023"):
        write(os.path.join(tmp, "report_%s.txt" % yr), "教育部 支出 若干数据\n")
    r = run_py(DOC_SEARCH, tmp, "--all", "教育部,支出", "--ext", ".txt",
               "--span-regex", r"20\d{2}", "--span-expected", "2020,2021,2022,2023")
    check("缺失年度 coverage.missing 含 2021", "2021" in r["coverage"]["missing"], str(r["coverage"]["missing"]))
    check("缺失年度 miss_ranges 非空", len(r["coverage"]["miss_ranges"]) > 0, str(r["coverage"]["miss_ranges"]))
    check("缺失年度命中 3 份", r["scanned"]["matches"] == 3, str(r["scanned"]["matches"]))

    # ── 8. 重复金额（真重复记录） ───────────────────
    f = os.path.join(tmp, "dup.json")
    write(f, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 100},
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 100},
        {"entity": "科技部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 100},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "dedup", "--input", f)
    check("重复记录识别 1 组", len(r["duplicate_records"]) == 1, str(r["duplicate_records"]))
    check("重复记录 count=2", r["duplicate_records"][0]["count"] == 2, str(r["duplicate_records"]))
    check("不同对象的同金额不判为重复", "教育部/支出" not in r["same_value_different_period"], str(r["same_value_different_period"]))

    # ── 9. 不同统计期间的相同金额（非重复） ───────────
    f = os.path.join(tmp, "periods.json")
    write(f, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2021", "unit": "亿元", "value": 100},
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 100},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "dedup", "--input", f)
    check("不同期间同金额不判为重复记录", len(r["duplicate_records"]) == 0, str(r["duplicate_records"]))
    check("不同期间同金额被提示", "教育部/支出" in r["same_value_different_period"], str(r["same_value_different_period"]))

    # ── 10. 单位换算 ──────────────────────────────
    f = os.path.join(tmp, "unit.json")
    write(f, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 123.45},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "normalize", "--input", f, "--to", "万元")
    nv = r["records"][0]["normalized_value"]
    check("单位换算 亿元->万元 值正确", abs(nv - 1234500.0) < 0.001, str(nv))
    check("单位换算 单位字段更新", r["records"][0]["normalized_unit"] == "万元", str(r["records"][0]["normalized_unit"]))

    # ── 11. 历史数据修订（版本不一致） ───────────────
    fa = os.path.join(tmp, "ver_a.json")
    fb = os.path.join(tmp, "ver_b.json")
    write(fa, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 100,
         "version": "决算", "scope": "中央"},
    ]}, ensure_ascii=False))
    write(fb, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 105,
         "version": "修订", "scope": "中央"},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "cross", "--input", fa, "--input2", fb)
    item = r["compared"][0]
    check("修订版本差异被标记", any("数据版本不一致" in w for w in item["warnings"]), str(item["warnings"]))
    check("修订金额差异非零", item["amount_diff"] is not None and abs(item["amount_diff"]) > 0, str(item["amount_diff"]))

    # ── 12. 合计核对（小计+明细重复相加） ────────────
    f = os.path.join(tmp, "sum.json")
    write(f, json.dumps({"records": [
        {"entity": "教育类", "metric": "支出", "period": "2022", "unit": "亿元", "value": 50, "role": "subtotal", "parent": "全国"},
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 30, "role": "detail", "parent": "全国"},
        {"entity": "科技部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 20, "role": "detail", "parent": "全国"},
        {"entity": "全国", "metric": "支出", "period": "2022", "unit": "亿元", "value": 50, "role": "total", "parent": "全国"},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "sum-check", "--input", f)
    g = r["groups"][0]
    check("合计核对识别小计+明细重复相加", any("小计+明细重复相加" in fl for fl in g["flags"]), str(g["flags"]))
    check("合计核对明细不应重复计入", any("明细不应重复计入" in fl for fl in g["flags"]), str(g["flags"]))

    # ── 13. 跨期突变检测 ──────────────────────────
    f = os.path.join(tmp, "mutation.json")
    write(f, json.dumps({"records": [
        {"entity": "教育部", "metric": "支出", "period": "2021", "unit": "亿元", "value": 100, "scope": "中央"},
        {"entity": "教育部", "metric": "支出", "period": "2022", "unit": "亿元", "value": 300, "scope": "中央"},
    ]}, ensure_ascii=False))
    r = run_py(VERIFY, "mutation", "--input", f, "--threshold", "50")
    check("跨期突变检测命中", len(r["flagged"]) == 1, str(r["flagged"]))
    check("跨期突变 change_pct=200", abs(r["flagged"][0]["change_pct"] - 200.0) < 0.001, str(r["flagged"]))

    # ── 汇总 ──────────────────────────────────────
    print("\n" + "=" * 60)
    print("结果: %d 通过 / %d 失败" % (len(PASS), len(FAIL)))
    print("=" * 60)
    if FAIL:
        print("失败项:")
        for name in FAIL:
            print("  - %s" % name)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
