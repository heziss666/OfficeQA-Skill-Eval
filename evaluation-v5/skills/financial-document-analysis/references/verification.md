# 核验记录和计算接口

## 1. 检索前的任务清单

task.json 示例。下列字段必填。期间名和指标名使用稳定、无首尾空格的字符串。

```json
{
  "periods": ["甲"],
  "metrics": ["part", "total"],
  "scope": "预算内全年，单位万元",
  "operation": "设备款占全年总支出百分比",
  "cross_check": ["part", "total"],
  "allow_gaps": false,
  "output_format": "百分数保留两位，单元素列表"
}
```

每期覆盖所有指标，分子、分母都要列入。跨期、跨表和关键金额主动复查。cross_check 列出需跨文档复查的指标。若题面明确只提供一份材料且允许同源核对，可用空数组，仍须核对表内依据。资料缺口仅在题意允许依当期可靠数据计算时设置 allow_gaps 为 true，不能因查找困难而降低要求。
排名题先按统一层级检查完整明细，保留候选列表与归并依据。候选随期间变化时可将每期的排名位置作为指标，位置必须能回溯至原部门与排名底表。修订可能改变排序时先重排再核验。脚本只能验证清单内的覆盖。

## 2. 提取时生成 records.json

用提取代码把每个期间和指标组成一条记录，写为一个 JSON 数组。不要在计算时再抄金额。

```json
[
  {
    "period":"甲","metric":"part",
    "primary":{"doc":"报告甲","loc":"p4 表一 设备 甲","unit":"万元","value":"48"},
    "followup":{"status":"found","doc":"报告乙","loc":"p5 表一 设备 上期","unit":"万元","value":"49","marker":"*","note":"分类漏记一万元，由其他项转入"},
    "resolution":{"type":"corrected","reason":"同一全年和范围内修正分类，总额未变"},
    "selected_id":"followup"
  },
  {
    "period":"甲","metric":"total",
    "primary":{"doc":"报告甲","loc":"p4 表一 合计 甲","unit":"万元","value":"200"},
    "followup":{"status":"found","doc":"报告乙","loc":"p5 表一 合计 上期","unit":"万元","value":"200"},
    "selected_id":"primary"
  }
]
```

- doc 标识原报告，同一报告的不同载体使用相同标识，loc 能定位页码或元素、表、行列和期间。value 用统一单位的十进制字符串。换算时用 raw 保留原值及倍率。遇到脚注写 marker 和 note 正文要点。
- 同报告其他表或更多候选放入可选的 `alternatives` 对象，例如 `{"detail":{"doc":"报告甲","loc":"p8 明细 设备 甲","unit":"万元","value":"48"}}`。每项用不同键和位置。selected_id 只能是 primary、可比的 followup 或实际候选键。
- followup 用不同文件中的同期间披露。found 填完整金额和定位。incomparable 也保留金额、定位和 note，不能入选。not_found 表示查过未披露，unavailable 表示无访问条件，两者均用 note 写明查找位置和原因，不填金额。未查不能当成缺口。
- 同一文件的两个表只能作为同源候选。仅需同源比较时用 alternatives，事先将该项排除在跨文档 cross_check 外。已要求独立复查时同源比较不能替代它。

## 3. 总额、扣除与零值

- “总额排除某项”先查原合计是否已扣。每侧分别列出原合计、已扣、应扣、保留和待定项。尽量用“原合计减应扣项”和“保留的互斥分项之和”相互核对。用普通小计代替总额要能解释差额。
- 同名收支分开判断交易性质，例如工程款与融资款、本金与利息。用相邻期明细核对分类变动，防止漏掉改为单列的项目或重复加回已合并项目。双向转拨按目标列和去向计一次。
- 选中直接披露的零时，在该候选的 `note` 说明零值依据。没有来源不能填零。若原表已经提供目标净额，可直接选用该净额。
- 自行合成的源金额在候选内写 `components`。用同单位、带符号的明细数组，每项包含 doc、loc、unit、value，按需保留 raw、marker、note。减项写负数，原始符号另存。定位精确到不同单元格，避免把小计与明细重复计入。至少两项，不嵌套，零分项也需 note。脚本按十进制核对总和。只提供一笔直接披露值时省略此字段。
- 例如原表总额 80，退回 5，合成净额的候选可写为
  `{"doc":"年报","loc":"p3 总额扣回","unit":"万元","value":"75","components":[{"doc":"年报","loc":"p3 总额","unit":"万元","value":"80"},{"doc":"年报","loc":"p3 退回","unit":"万元","value":"-5","raw":"5"}]}`。

## 4. 如何选版本

先核对起止日期、对象、币种及统计范围，区分完整财年、可比区间、过渡期。按原始单位和披露精度解释差额。
有差异时 resolution 必须记录 type 与具体 reason。即使结果舍入后相同也要处理。候选未解决填 unresolved。

| type | 选择依据 |
|---|---|
| matched | 金额一致且语义一致，可省略 resolution |
| corrected | 同口径明确更正，题目未指定版本时优先更正值 |
| as_reported | 题目指定当时披露版本，保留其他版本及理由 |
| reclassified 或 scope | 查增减、抵消、预算范围和分类变化，选分子分母一致的版本 |
| rounding | 根据披露倍率和精度确认舍入差，采用可比且精度合适的值 |

不可比时继续寻找其他可比来源。有分歧时以题目定义为基准，每次只改变一个有争议的选择，记录差额及依据。扣除项、列名或期间解释不足时先澄清，无法澄清则保留限制，不按预期答案选数。脚本不给脚注含义、来源真实性或未收录的其他指标背书。

## 5. 从核验结果计算

运行主文件中的命令，退出码 0 才可继续。blocked 不输出可用金额。ready_with_limitations 需检查资料限制是否确实允许。deltas 为同单位候选减主要披露。跨期同值可能是误抄，发现后回查。

以下是上述示例的计算程序。其他题目按需替换公式和最终格式，保留来源摘要校验。工作文件使用 UTF-8。先核对输入摘要，再按题面格式输出 result.json 中的 answer。

```python
from pathlib import Path
from decimal import Decimal
import hashlib, json

v = json.loads(Path("validated.json").read_bytes())
if v["status"] not in ("ready", "ready_with_limitations"):
    raise ValueError("核验未完成")
for name in ("task", "records"):
    if hashlib.sha256(Path(name + ".json").read_bytes()).hexdigest() != v["sha256"][name]:
        raise ValueError("记录有变化，请重新核验")
row = v["selected"]["甲"]
a, b = row["part"], row["total"]
if a["unit"] != b["unit"]:
    raise ValueError("先统一单位")
pct = Decimal(a["value"]) * 100 / Decimal(b["value"])
answer = f"[{pct:.2f}]"
Path("result.json").write_text(json.dumps({"sha256": v["sha256"], "answer": answer}), encoding="utf-8")
print(answer)
```
