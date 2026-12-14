# 核验记录和计算接口

## 1. 检索前的任务清单

task.json 示例。所有字段必填。期间名和指标名使用稳定、无首尾空格的字符串。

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

每期覆盖所有指标，分子、分母都要列入。来自同一张简单表且无复核需求时 cross_check 可为空数组。跨期、跨表和影响结果的关键金额默认列入复查。资料缺口仅在题意允许依当期可靠数据计算时设置 allow_gaps 为 true，不能因查找困难而降低要求。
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

- doc 采用一致的文档标识，loc 能定位页码或元素、表、行列和期间。value 用统一单位的十进制字符串。换算时用 raw 保留原值及倍率。遇到脚注写 marker 和 note 正文要点。
- 同报告其他表或更多候选放入可选的 `alternatives` 对象，例如 `{"detail":{"doc":"报告甲","loc":"p8 明细 设备 甲","unit":"万元","value":"48"}}`。每项用不同键和位置。selected_id 只能是 primary、可比的 followup 或实际候选键。
- followup 用不同文件中的同期间披露。found 填完整金额和定位。incomparable 也保留金额、定位和 note，不能入选。not_found 表示查过未披露，unavailable 表示无访问条件，两者均用 note 写明查找位置和原因，不填金额。未查不能当成缺口。
- 同一文件的两个表只能作为同源候选。仅需同源比较时用 alternatives，事先将该项排除在跨文档 cross_check 外。已要求独立复查时同源比较不能替代它。

## 3. 如何选版本

先核对起止日期、对象、币种及统计范围，区分完整财年、可比区间、过渡期。按原始单位和披露精度解释差额。
有差异时 resolution 必须记录 type 与具体 reason。即使结果舍入后相同也要处理。候选未解决填 unresolved。

| type | 选择依据 |
|---|---|
| matched | 金额一致且语义一致，可省略 resolution |
| corrected | 同口径明确更正，题目未指定版本时优先更正值 |
| as_reported | 题目指定当时披露版本，保留其他版本及理由 |
| reclassified 或 scope | 查增减、抵消、预算范围和分类变化，选分子分母一致的版本 |
| rounding | 根据披露倍率和精度确认舍入差，采用可比且精度合适的值 |

不可比时继续寻找其他可比来源。不同候选会改变结论时分别试算，记录差异，不能按预期答案选数。脚本不给脚注含义、来源真实性或未收录的其他指标背书。

## 4. 从核验结果计算

运行主文件中的命令，退出码 0 才可继续。blocked 不输出可用金额。ready_with_limitations 需检查资料限制是否确实允许。deltas 为同单位候选减主要披露。跨期同值可能是误抄，发现后回查。

以下是上述示例的计算程序。其他题目按需替换公式和最终格式，保留来源摘要校验。任务目录中仅保留本次结果。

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
