#!/usr/bin/env python3
"""文档批量检索工具：扫描目录、定位目录/章节标题、关键词组合与同义字段搜索、
候选表格定位、来源位置返回、未命中范围统计与输出规模控制。

设计原则（对应 skill-knowledge.md 规则 01/02/04/05/07）：
- 先看结构（标题/表名），再按关键词定位，避免仅凭关键词共现选表。
- 支持同义字段（同一对象多种命名）组合搜索。
- 按"跨度标签"（如年份）统计命中覆盖，输出连续漏检区间，辅助回查。

只读、幂等；结果以 JSON 输出到 stdout。
用法：
  python document_search.py <目录或文件> --all "教育部,支出" [--synonym "对象=教育部|教育部办公厅"] [--tables] ...
"""

import argparse
import json
import os
import re
import sys
from html.parser import HTMLParser

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
NUM_RANGE_RE = re.compile(r"^\d+$")


def _terms_from_csv(s):
    if not s:
        return []
    return [t.strip() for t in s.split(",") if t.strip()]


def _parse_synonyms(s):
    """解析 --synonym '组名=a|b|alt; 组名2=c|d' -> {组名: [a, b, alt]}"""
    groups = {}
    if not s:
        return groups
    for part in s.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            name, alts = part.split("=", 1)
        else:
            name, alts = part, part
        groups[name.strip()] = [a.strip() for a in alts.split("|") if a.strip()]
    return groups


class _HtmlSegments(HTMLParser):
    """从 HTML 中抽取标题段与表格段。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.segments = []
        self._buf = []
        self._kind = None
        self._title = ""
        self._line = 1
        self._in_table = False
        self._table_title = ""
        self._table_line = 1
        self._table_buf = []
        self._heading_stack = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush_heading()
            self._kind = "heading"
            self._title = ""
            self._line = self.getpos()[0]
            self._buf = []
            self._heading_stack.append(tag)
        elif tag == "table":
            self._in_table = True
            self._table_buf = []
            self._table_line = self.getpos()[0]
            self._table_title = self._current_title()
        elif self._in_table and tag in ("td", "th"):
            self._buf = []

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush_heading()
            if self._heading_stack:
                self._heading_stack.pop()
        elif tag == "table":
            if self._in_table:
                text = " ".join(self._table_buf)
                self.segments.append({
                    "kind": "table",
                    "title": self._table_title or "(未命名表格)",
                    "text": text,
                    "line": self._table_line,
                })
                self._in_table = False
                self._table_buf = []

    def handle_data(self, data):
        if self._in_table:
            self._table_buf.append(data)
        elif self._kind == "heading":
            self._buf.append(data)

    def _current_title(self):
        for seg in reversed(self.segments):
            if seg["kind"] == "heading":
                return seg["title"]
        return ""

    def _flush_heading(self):
        if self._kind == "heading":
            title = "".join(self._buf).strip()
            self.segments.append({
                "kind": "heading",
                "title": title or "(未命名标题)",
                "text": title,
                "line": self._line,
            })
            self._kind = None
            self._buf = []


def iter_segments(path):
    low = path.lower()
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return

    if low.endswith((".html", ".htm")):
        parser = _HtmlSegments()
        try:
            parser.feed(raw)
            parser.close()
            parser._flush_heading()
        except Exception:  # noqa: BLE001
            pass
        for seg in parser.segments:
            yield seg
        return

    if low.endswith(".json"):
        yield from _segments_json(raw)
        return

    # Markdown / 纯文本
    yield from _segments_markdown(raw)


def _segments_markdown(raw):
    lines = raw.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = HEADING_RE.match(line.strip())
        if m:
            title = m.group(2).strip()
            text_parts = [title]
            j = i + 1
            while j < n and not HEADING_RE.match(lines[j].strip()) and not lines[j].strip().startswith("|"):
                text_parts.append(lines[j])
                j += 1
            yield {"kind": "heading", "title": title, "text": " ".join(text_parts), "line": i + 1}
            i = j
            continue
        if line.strip().startswith("|"):
            title = lines[i - 1].strip() if i > 0 and lines[i - 1].strip() else "(表格)"
            text_parts = [line]
            j = i + 1
            while j < n and lines[j].strip().startswith("|"):
                text_parts.append(lines[j])
                j += 1
            yield {"kind": "table", "title": title, "text": " ".join(text_parts), "line": i + 1}
            i = j
            continue
        if line.strip():
            yield {"kind": "line", "title": "", "text": line.strip(), "line": i + 1}
        i += 1


def _segments_json(raw):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    if isinstance(data, list):
        for idx, item in enumerate(data):
            if isinstance(item, dict):
                title = str(item.get("name") or item.get("title") or item.get("id") or idx)
                text = " ".join("%s %s" % (k, v) for k, v in item.items())
                yield {"kind": "record", "title": title, "text": text, "line": idx + 1}
            else:
                yield {"kind": "record", "title": str(idx), "text": str(item), "line": idx + 1}
    elif isinstance(data, dict):
        hdr = data.get("headers") or data.get("columns")
        body = data.get("rows")
        if isinstance(body, list):
            for idx, row in enumerate(body):
                text = " ".join(str(c) for c in row)
                title = str(row[0]) if row else ""
                yield {"kind": "table", "title": title, "text": text, "line": idx + 1}


def segment_matches(seg, must_all, any_terms, synonym_groups, kinds_filter):
    if kinds_filter and seg["kind"] not in kinds_filter:
        return None, []
    text = seg["text"]
    title = seg["title"] or ""
    haystack = (title + " " + text).lower()
    matched = []

    for t in must_all:
        if t.lower() in haystack:
            matched.append(t)
        else:
            return None, []

    for name, alts in synonym_groups.items():
        if any(a.lower() in haystack for a in alts):
            matched.append(name)
        else:
            return None, []

    if any_terms:
        if not any(t.lower() in haystack for t in any_terms):
            return None, []

    return seg, matched


def extract_span(path, raw_head, span_regex):
    if not span_regex:
        return None
    try:
        rx = re.compile(span_regex)
    except re.error:
        return None
    for candidate in (path, raw_head):
        m = rx.search(candidate)
        if m and m.groups():
            return m.group(1)
        if m and m.group(0):
            return m.group(0)
    return None


def _snip(text, n):
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    return text[: n - 1] + "…"


def contiguous_runs(values):
    """把缺失的整数标签列表聚合成连续区间，如 [2021,2022,2024] -> ['2021-2022', '2024']"""
    if not values:
        return []
    nums = sorted(int(v) for v in values if str(v).isdigit())
    if len(nums) != len(values):
        return [str(v) for v in values]
    runs = []
    start = prev = nums[0]
    for x in nums[1:]:
        if x == prev + 1:
            prev = x
        else:
            runs.append("%d" % start if start == prev else "%d-%d" % (start, prev))
            start = prev = x
    runs.append("%d" % start if start == prev else "%d-%d" % (start, prev))
    return runs


def main(argv=None):
    ap = argparse.ArgumentParser(description="批量扫描文档并检索标题/关键词/同义字段/候选表格")
    ap.add_argument("path", help="目录或单个文件")
    ap.add_argument("--ext", default=".md,.txt,.html,.htm,.json", help="文件扩展名，逗号分隔")
    ap.add_argument("--all", default="", help="必须同时命中的关键词（逗号分隔，AND）")
    ap.add_argument("--any", default="", help="至少命中其一的关键词（逗号分隔，OR）")
    ap.add_argument("--synonym", default="", help="同义字段组，形如 '对象=教育部|教育部办公厅; 指标=支出|费用'")
    ap.add_argument("--headings", action="store_true", help="仅在标题段检索")
    ap.add_argument("--tables", action="store_true", help="仅在表格段检索")
    ap.add_argument("--limit", type=int, default=200, help="最大返回结果数")
    ap.add_argument("--snippet", type=int, default=160, help="摘要长度")
    ap.add_argument("--span-regex", default="", help="从文件名/文首提取跨度标签（如年份）的正则，取第一个捕获组")
    ap.add_argument("--span-expected", default="", help="期望的完整跨度标签列表，逗号分隔，用于缺口统计")
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)

    must_all = _terms_from_csv(args.all)
    any_terms = _terms_from_csv(args.any)
    synonym_groups = _parse_synonyms(args.synonym)

    if not (must_all or any_terms or synonym_groups):
        print(json.dumps({"error": "至少需要提供 --all / --any / --synonym 中的一种查询条件"}, ensure_ascii=False))
        return 2

    kinds_filter = set()
    if args.headings:
        kinds_filter.add("heading")
    if args.tables:
        kinds_filter.add("table")
        kinds_filter.add("record")

    files = []
    if os.path.isdir(args.path):
        exts = tuple(e.strip().lower() for e in args.ext.split(",") if e.strip())
        for root, _dirs, names in os.walk(args.path):
            for name in names:
                if name.lower().endswith(exts):
                    files.append(os.path.join(root, name))
    else:
        files = [args.path]

    files.sort()
    results = []
    scanned = 0
    coverage = {}
    span_of_file = {}

    for path in files:
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                head = fh.read(2000)
        except OSError:
            continue
        scanned += 1
        span = extract_span(path, head, args.span_regex)
        span_of_file[path] = span
        if span is not None:
            coverage.setdefault(span, {"files": 0, "hits": 0})
            coverage[span]["files"] += 1

        for seg in iter_segments(path):
            seg, matched = segment_matches(seg, must_all, any_terms, synonym_groups, kinds_filter)
            if seg is None:
                continue
            if span is not None:
                coverage[span]["hits"] += 1
            results.append({
                "file": path,
                "kind": seg["kind"],
                "title": seg["title"],
                "line": seg["line"],
                "span": span,
                "matched": sorted(set(matched)),
                "snippet": _snip(seg["text"], args.snippet),
            })

    total_matches = len(results)
    truncated = total_matches > args.limit
    results = results[: args.limit]

    # 未命中范围统计
    present = set(k for k, v in coverage.items() if v["hits"] > 0)
    expected = [e.strip() for e in args.span_expected.split(",") if e.strip()]
    if not expected and span_of_file and args.span_regex:
        spans = [v for v in span_of_file.values() if v is not None]
        numeric = [int(s) for s in spans if NUM_RANGE_RE.match(str(s))]
        if numeric and len(numeric) == len(spans):
            expected = [str(x) for x in range(min(numeric), max(numeric) + 1)]
    missing = [e for e in expected if e not in present] if expected else []

    out = {
        "query": {
            "all": must_all,
            "any": any_terms,
            "synonym": {k: v for k, v in synonym_groups.items()},
            "kinds": sorted(kinds_filter) or ["all"],
        },
        "scanned": {"files": scanned, "matches": total_matches, "truncated": truncated},
        "results": results,
        "coverage": {
            "span": coverage,
            "expected": expected,
            "missing": missing,
            "miss_ranges": contiguous_runs(missing),
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
