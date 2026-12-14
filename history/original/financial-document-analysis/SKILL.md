---
name: financial-document-analysis
description: >
  在大量财务报告、财政报告、扫描版 PDF 及其结构化解析文件（HTML/JSON/Markdown）中，
  执行信息检索、表格数据提取、跨文档/跨年度计算与结果验证。触发场景：需要从多个
  PDF 或 JSON 文档定位目标信息、解析复杂表格（跨页续表、多级表头、合并单元格）、
  识别同义字段、核对不同统计口径、做跨期金额计算与交叉验证、发现缺失/重复/异常数据时。
  提供确定性 Python 脚本（文档检索、表格解析、数值核验）与回查原页的验证机制，
  保证提取数据的来源可追溯、计算精确、结果可复核。当用户要求检索财务数据、提取表格、
  核对跨年度数字或验证计算结果时都应激活本 Skill。
---

# financial-document-analysis

## 概述 (Overview)

面向复杂财务文档环境的检索、提取、计算与验证。核心价值：把 13 条实战经验固化为
可执行流程与确定性脚本，让 Agent 在长篇报告、扫描件和结构化文件中准确定位目标、
可靠提取表格、精确计算并交叉复核，避免仅凭关键词共现或肉眼估算导致的错误。

## 核心指令 (Core Instructions)

> **复杂度自适应**：单一文档、单表、无需跨文档计算的简单任务，只走步骤 1、4、7、8，
> 跳过批量检索与覆盖核对。所有脚本只读、幂等、输出 JSON；数字一律引用脚本输出，禁止肉眼估算。

### 步骤 1：理解问题，拆解目标

- 拆解需要的数据点（对象 / 指标 / 期间）与计算目标。
- 列出待取字段清单与最终输出格式，**严格遵循用户指定格式**。
- 判断复杂度，决定走精简路径（步骤 1→4→7→8）还是完整路径。

### 步骤 2：分析文档结构与命名

- 先看目录、章节名、表名；无目录则看页眉、汇总页标题。
- 扫描标题结构：`python scripts/document_search.py <目录或文件> --all "<关键词>" --headings`
- 识别不同文档模板/版式，记录同义字段（同一对象多种命名、别名）。

### 步骤 3：制定检索计划，识别模板

- 跨年度优先查官方历史汇总表（R02），核对覆盖范围、口径、单位、修订说明。
- 同义字段组合检索，批量定位候选表：
  `python scripts/document_search.py <目录> --all "教育部,支出" --synonym "对象=教育部|教育部办公厅" --tables --span-regex "20\d{2}" --span-expected "2020,2021,2022"`
- 读 `coverage.missing` / `miss_ranges`：连续漏检区间 → 回查目录与表头，确认是否出现新模板。

### 步骤 4：提取目标数据

- 解析表格并读状态：`python scripts/table_extract.py <文件> --format html`
- 仅 `state=success` 采用；`ambiguous` / `failed` 转步骤 6，**不得强制拼接**。
- 每条数据按 `data-record-schema.md` 记录完整来源链（文件/页码/表名/行/列/期间/单位/脚注/原始值/核验状态）。

### 步骤 5：检查覆盖完整性与统计口径

- 用 `document_search.py` 的 `coverage` 逐项标「已定位 / 已取数 / 已核验」，排查缺失、重复、异常值。
- 核对单位、统计范围、期间、数据版本是否一致；**口径不一致不直接比较金额**。

### 步骤 6：异常回查与交叉验证

- 区分三类失败：检索失败 / 解析失败 / 数据本身缺失（见 `anomaly-handling.md`），走各自回退路径。
- 解析异常 → 回查原始 PDF 对应页面（用环境已有 PDF 读取/页面渲染/图像理解能力核对表头与行列）。
- 原页不可读 → 找独立披露同一数据的表；跨文档重复披露用 `python scripts/verify_values.py cross --input a.json --input2 b.json`。
- 仍无法确认 → 标注「未核实」，保留疑点，不猜测填补。

### 步骤 7：计算

- 用可执行代码计算（`python -c` 或 `verify_values.py`），保留中间精度，输入必须为已核验数据。
- 单位统一：`python scripts/verify_values.py normalize --input data.json --to 亿元`
- 合计核对：`python scripts/verify_values.py sum-check --input data.json`（识别小计与明细重复相加）。

### 步骤 8：验证结果并输出

- 复核重复值与跨期突变：`dedup` / `mutation`；异常只触发复核，**禁止自动改数**。
- 按用户格式输出；关键数据缺失且无法验证时说明缺口，不猜测填补，不修改原始资料。

## 参考文件说明

| 文件 | 内容 |
|---|---|
| `references/index.md` | 参考文件与脚本的总索引 |
| `references/extraction-rules.md` | 13 条规则的动作化细则（检索/提取/验证判据） |
| `references/anomaly-handling.md` | 异常信号清单、三类失败区分、回查/交叉验证决策矩阵 |
| `references/data-record-schema.md` | 数据记录字段规范、精度与舍入、逐题保存/切题恢复 |
| `scripts/document_search.py` | 批量扫描、标题/关键词/同义字段检索、候选表定位、未命中范围统计 |
| `scripts/table_extract.py` | HTML/Markdown/JSON 表格解析，success/ambiguous/failed 状态 |
| `scripts/verify_values.py` | 单位换算、合计核对、去重、跨期突变、跨文档比对 |
