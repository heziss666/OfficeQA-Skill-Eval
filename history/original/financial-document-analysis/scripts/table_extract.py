#!/usr/bin/env python3
"""表格解析工具：从 HTML / Markdown / JSON 中提取表格，保留逻辑行、合并单元格、
多级表头与父子层级，并对每张表给出解析状态（success / ambiguous / failed）。

设计原则（对应 skill-knowledge.md 规则 03/04/06/08/09）：
- 先重建逻辑行（处理换行、合并单元格），再剥离样式，避免"按位置拼接"。
- 遇到逻辑行数量不一致、合并单元格关系不明确、金额粘连、表头缺失时，
  标记为 ambiguous / failed，**绝不强制拼接数据**。
- 跨页续表只做"候选标记"，不自动合并，需人工按表号/续表标记/列标题/单位确认。

只读、幂等；结果以 JSON 输出到 stdout。
用法：
  python table_extract.py <文件> [--format auto|html|md|json] [--pretty]
"""

import argparse
import json
import re
import sys
from html.parser import HTMLParser

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
WHITESPACE_RE = re.compile(r"\s+")

TOTAL_KEYWORDS = ["合计", "总计", "小计", "汇总", "合计值", "total", "subtotal", "grand total"]
CONTINUATION_KEYWORDS = ["续", "续表", "续上", "cont.", "continued", "（续）"]


def normalize_text(text):
    """压缩空白但保留逻辑换行；用于单元格内文本。"""
    if text is None:
        return ""
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    return text.strip()


def count_numeric_tokens(text):
    """统计单元格内被空白/换行分隔的独立数字 token 数量（用于金额粘连检测）。"""
    tokens = WHITESPACE_RE.split(text)
    count = 0
    for tok in tokens:
        tok = tok.strip("()（）% %")
        if tok and NUM_RE.fullmatch(tok.replace(",", "")):
            count += 1
    return count


def looks_like_header_row(cells, is_all_header):
    """判断一行是否更像表头而非数据：全 <th> 或多数单元格为文本而非纯数字。"""
    if is_all_header:
        return True
    numeric = 0
    total = 0
    for c in cells:
        t = (c or "").strip()
        if not t:
            continue
        total += 1
        if count_numeric_tokens(t) == 1 and NUM_RE.fullmatch(t.replace(",", "")):
            numeric += 1
    if total == 0:
        return False
    return numeric / total < 0.5


def extract_tables_from_html(raw):
    parser = _HtmlTableParser()
    try:
        parser.feed(raw)
        parser.close()
    except Exception as exc:  # noqa: BLE001
        return [], [{"level": "fatal", "message": "HTML 解析异常: %s" % exc}]
    return parser.tables, parser.warnings


class _HtmlTableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.warnings = []
        self._reset_table()

    def _reset_table(self):
        self.in_table = False
        self.cur_cells = []       # 当前行的单元格
        self.cur_rows = []        # 已完成的行
        self.cur_cell = None      # dict(text, header, colspan, rowspan)
        self.in_cell = False
        self.cell_is_header = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self.in_table:
                self.warnings.append({"level": "warn", "message": "检测到嵌套表格，内层表格被忽略"})
                return
            self._reset_table()
            self.in_table = True
        elif tag == "tr" and self.in_table:
            self.cur_cells = []
        elif tag in ("td", "th") and self.in_table:
            self.in_cell = True
            self.cell_is_header = (tag == "th")
            self.cur_cell = {
                "text": "",
                "header": self.cell_is_header,
                "colspan": _int_attr(attrs.get("colspan"), 1),
                "rowspan": _int_attr(attrs.get("rowspan"), 1),
            }
        elif tag == "br" and self.in_cell:
            self.cur_cell["text"] += "\n"

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.in_cell:
            self.cur_cells.append(self.cur_cell)
            self.in_cell = False
            self.cur_cell = None
        elif tag == "tr" and self.in_table:
            self.cur_rows.append(self.cur_cells)
            self.cur_cells = []
        elif tag == "table" and self.in_table:
            self._finalize_table()

    def handle_data(self, data):
        if self.in_cell and self.cur_cell is not None:
            self.cur_cell["text"] += data

    def _finalize_table(self):
        if self.cur_cells:
            self.cur_rows.append(self.cur_cells)
        self.tables.append({
            "rows": [list(r) for r in self.cur_rows],
        })
        self.in_table = False


def _int_attr(val, default):
    try:
        if val is None:
            return default
        return max(1, int(str(val).strip()))
    except (ValueError, TypeError):
        return default


def extract_tables_from_markdown(raw):
    """解析 Markdown 管道表格。返回 (tables, warnings)。"""
    tables = []
    warnings = []
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.endswith("|"):
            table_lines = [line]
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith("|"):
                table_lines.append(lines[j].strip())
                j += 1
            parsed = _parse_md_table_lines(table_lines)
            if parsed is None:
                warnings.append({"level": "warn", "message": "第 %d 行附近的 Markdown 表格无法解析" % (i + 1)})
            else:
                tables.append(parsed)
            i = j
        else:
            i += 1
    return tables, warnings


def _parse_md_table_lines(table_lines):
    rows = []
    for ln in table_lines:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        rows.append(cells)
    if not rows:
        return None
    # 第二行若是分隔行（|---|）则跳过
    if len(rows) > 1 and all(re.fullmatch(r":?-{3,}:?", c or "") for c in rows[1]):
        del rows[1]
    return {"rows": rows, "markdown": True}


def extract_tables_from_json(raw):
    """解析常见 JSON 形状：列表套字典 / 列表套列表 / {headers, rows} / {columns, rows}。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [], [{"level": "fatal", "message": "JSON 解析失败: %s" % exc}]

    tables = []
    if isinstance(data, list):
        if data and all(isinstance(r, dict) for r in data):
            keys = []
            for r in data:
                for k in r:
                    if k not in keys:
                        keys.append(k)
            rows = [[str(r.get(k, "")) for k in keys] for r in data]
            tables.append({"rows": [keys] + rows, "json": True, "header_from_keys": True})
        elif data and all(isinstance(r, list) for r in data):
            tables.append({"rows": [list(r) for r in data], "json": True})
    elif isinstance(data, dict):
        hdr = data.get("headers") or data.get("columns")
        body = data.get("rows")
        if isinstance(hdr, list) and isinstance(body, list):
            rows = [list(hdr)] + [list(r) for r in body]
            tables.append({"rows": rows, "json": True})
    return tables, []


def build_grid(cells_by_row):
    """把带 colspan/rowspan 的单元格展开成对齐网格。

    返回 (grid, had_span)。grid 中每个元素为 dict(text, header, merged)。
    """
    grid = []
    had_span = False
    for row_idx, cells in enumerate(cells_by_row):
        while len(grid) <= row_idx:
            grid.append([])
        col = 0
        for cell in cells:
            if isinstance(cell, dict):
                text = normalize_text(cell.get("text", ""))
                header = bool(cell.get("header", False))
                colspan = max(1, int(cell.get("colspan", 1) or 1))
                rowspan = max(1, int(cell.get("rowspan", 1) or 1))
            else:
                text = normalize_text(cell)
                header = False
                colspan = rowspan = 1
            if colspan > 1 or rowspan > 1:
                had_span = True
            while col < len(grid[row_idx]) and grid[row_idx][col] is not None:
                col += 1
            while len(grid) < row_idx + rowspan:
                grid.append([])
            for rr in range(rowspan):
                while len(grid[row_idx + rr]) < col + colspan:
                    grid[row_idx + rr].append(None)
                for cc in range(colspan):
                    if rr == 0 and cc == 0:
                        grid[row_idx + rr][col + cc] = {"text": text, "header": header, "merged": False}
                    else:
                        grid[row_idx + rr][col + cc] = {"text": text, "header": header, "merged": True}
            col += colspan
    width = max((len(r) for r in grid), default=0)
    for r in grid:
        while len(r) < width:
            r.append({"text": "", "header": False, "merged": False})
    return grid, had_span


def build_headers(grid, header_row_count):
    """由多个表头行生成每列的多级表头路径。"""
    if header_row_count <= 0:
        return None, 0
    width = len(grid[0]) if grid else 0
    paths = []
    for c in range(width):
        parts = []
        for r in range(header_row_count):
            cell = grid[r][c] if r < len(grid) and c < len(grid[r]) else None
            txt = (cell or {}).get("text", "")
            if txt and txt not in parts:
                parts.append(txt)
        paths.append(" / ".join(parts) if parts else "(未命名列)")
    return paths, width


def classify_table(grid, had_span, header_row_count, warnings, index, continuation_of=None):
    """判定解析状态：success / ambiguous / failed，并补充警告。"""
    state = "success"
    reasons = []

    if not grid or all(not any(c.get("text") for c in row) for row in grid):
        state = "failed"
        reasons.append("表格为空或无可读取单元格")
        return state, reasons, warnings

    width = len(grid[0])

    # 表头缺失
    if header_row_count == 0:
        state = "ambiguous"
        reasons.append("表头缺失：未识别到表头行")

    # 金额粘连：数据单元格内含多个被空白分隔的数字
    for ri, row in enumerate(grid):
        if ri < header_row_count:
            continue
        for ci, cell in enumerate(row):
            if cell.get("merged"):
                continue
            txt = cell.get("text", "")
            if count_numeric_tokens(txt) >= 2:
                state = "ambiguous"
                reasons.append("金额粘连：第 %d 行第 %d 列单元格含多个数字（%r），停止按位置拼接" % (ri + 1, ci + 1, txt))

    # 逻辑行数量不一致（无 rowspan/colspan 可解释时才判为异常）
    if not had_span:
        header_width = width
        for ri in range(header_row_count, len(grid)):
            nonempty = sum(1 for c in grid[ri] if c.get("text"))
            if nonempty and nonempty != header_width:
                state = "ambiguous"
                reasons.append("逻辑行数量不一致：第 %d 行有 %d 个非空单元格，表头为 %d 列" % (ri + 1, nonempty, header_width))

    # 合并单元格关系无法明确解析
    if had_span:
        for ri, row in enumerate(grid):
            if any(c is None for c in row):
                state = "ambiguous"
                reasons.append("合并单元格关系不明确：第 %d 行存在无法填充的单元格" % (ri + 1))
                break

    # 跨页续表候选
    if continuation_of is not None:
        reasons.append("跨页续表候选：本表与表 %d 表头一致，需按表号/续表标记/列标题/单位确认后再合并" % continuation_of)

    if continuation_of is not None and state == "success":
        state = "ambiguous"

    for msg in reasons:
        warnings.append({"level": "warn", "message": msg, "table": index})
    return state, reasons, warnings


def parse_tables(raw, fmt):
    if fmt == "html":
        tables, warnings = extract_tables_from_html(raw)
        for t in tables:
            t["rows"] = [_normalize_cell_list(r) for r in t.get("rows", [])]
    elif fmt == "md":
        tables, warnings = extract_tables_from_markdown(raw)
        for t in tables:
            t["rows"] = [[normalize_text(c) for c in r] for r in t.get("rows", [])]
    elif fmt == "json":
        tables, warnings = extract_tables_from_json(raw)
        for t in tables:
            t["rows"] = [_normalize_cell_list(r) for r in t.get("rows", [])]
    else:
        tables, warnings = [], [{"level": "fatal", "message": "未知格式: %s" % fmt}]
    return tables, warnings


def _normalize_cell_list(row):
    out = []
    for c in row:
        if isinstance(c, dict):
            c["text"] = normalize_text(c.get("text", ""))
            out.append(c)
        else:
            out.append(normalize_text(c))
    return out


def detect_continuations(tables):
    """相邻表格若表头签名一致，标记为续表候选。"""
    sigs = []
    for t in tables:
        sigs.append(_header_signature(t))
    for i in range(1, len(tables)):
        prev = sigs[i - 1]
        cur = sigs[i]
        if prev and cur and prev == cur:
            tables[i]["continuation_of"] = i - 1
            tables[i]["continuation_candidate"] = True
    return tables


def _header_signature(table):
    rows = table.get("rows", [])
    if not rows:
        return None
    header_rows = []
    for r in rows:
        cells = [c if isinstance(c, str) else c.get("text", "") for c in r]
        is_all_header = all(isinstance(c, dict) and c.get("header") for c in r)
        if is_all_header or looks_like_header_row(cells, is_all_header):
            header_rows.append([c for c in cells])
        else:
            break
    if not header_rows:
        return None
    # 取首行非空单元格作为签名
    return tuple([c for c in header_rows[0] if c])


def analyze_tables(tables, warnings):
    results = []
    header_sig_chain = []
    for idx, t in enumerate(tables):
        cells_by_row = t.get("rows", [])
        # 转为 grid 需要的 dict 形式（md/json 行可能是字符串列表）
        norm_rows = []
        for r in cells_by_row:
            norm_r = []
            for c in r:
                if isinstance(c, dict):
                    norm_r.append(c)
                else:
                    norm_r.append({"text": c, "header": False, "colspan": 1, "rowspan": 1})
            norm_rows.append(norm_r)

        grid, had_span = build_grid(norm_rows)
        if not grid:
            results.append({
                "index": idx, "state": "failed", "headers": None, "rows": [],
                "column_count": 0, "row_count": 0, "warnings": [],
                "continuation_of": None, "continuation_candidate": False,
                "reasons": ["表格为空"],
            })
            continue

        # 确定表头行数
        header_row_count = 0
        for r in norm_rows:
            cells = [c.get("text", "") for c in r]
            is_all_header = all(c.get("header", False) for c in r)
            if is_all_header or looks_like_header_row(cells, is_all_header):
                header_row_count += 1
            else:
                break
        # 若仅有一行数据且无表头，header_row_count 可能误判为 1；保守处理
        if header_row_count >= len(grid):
            header_row_count = max(0, len(grid) - 1)

        headers, width = build_headers(grid, header_row_count)

        state, reasons, warnings = classify_table(grid, had_span, header_row_count, warnings, idx, t.get("continuation_of"))

        logical_rows = []
        for ri in range(header_row_count, len(grid)):
            cells = [c.get("text", "") for c in grid[ri]]
            if all(not c for c in cells):
                continue
            logical_rows.append({"line": ri + 1, "cells": cells})

        results.append({
            "index": idx,
            "state": state,
            "header_row_count": header_row_count,
            "headers": headers,
            "column_count": width,
            "row_count": len(logical_rows),
            "rows": logical_rows,
            "warnings": [w["message"] for w in warnings if w.get("table") == idx],
            "continuation_of": t.get("continuation_of"),
            "continuation_candidate": bool(t.get("continuation_candidate")),
            "reasons": reasons,
        })

    return results


def detect_format(path, fmt):
    if fmt and fmt != "auto":
        return fmt
    low = path.lower()
    if low.endswith((".html", ".htm")):
        return "html"
    if low.endswith((".md", ".markdown", ".txt")):
        return "md"
    if low.endswith(".json"):
        return "json"
    return "md"


def main(argv=None):
    ap = argparse.ArgumentParser(description="从 HTML/Markdown/JSON 提取表格并判定解析状态")
    ap.add_argument("path", help="输入文件路径")
    ap.add_argument("--format", choices=["auto", "html", "md", "json"], default="auto")
    ap.add_argument("--pretty", action="store_true", help="缩进输出 JSON")
    args = ap.parse_args(argv)

    try:
        with open(args.path, "r", encoding="utf-8-sig", errors="replace") as fh:
            raw = fh.read()
    except OSError as exc:
        print(json.dumps({"error": "无法读取文件: %s" % exc}, ensure_ascii=False))
        return 2

    fmt = detect_format(args.path, args.format)
    tables, warnings = parse_tables(raw, fmt)
    tables = detect_continuations(tables)
    results = analyze_tables(tables, warnings)

    states = {"success": 0, "ambiguous": 0, "failed": 0}
    for r in results:
        states[r["state"]] = states.get(r["state"], 0) + 1

    out = {
        "file": args.path,
        "format": fmt,
        "tables": results,
        "summary": {"tables": len(results), **states},
    }
    print(json.dumps(out, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
