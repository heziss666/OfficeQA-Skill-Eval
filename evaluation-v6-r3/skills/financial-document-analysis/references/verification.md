# 核验记录和计算接口

<a id="task"></a>
## 1. 检索前的任务清单

按原题建立 task.json，UTF-8 编码。下例以一份年报和一份后期报告为材料。

```json
{
  "question": "计算甲年设备款占全年实际支出的百分比，保留两位小数。",
  "mode": "calculate",
  "periods": ["甲"],
  "metrics": ["part", "total"],
  "metric_definitions": {"part":"设备实际支出", "total":"全年实际总支出"},
  "scope": "甲年全年预算内，万元",
  "operation": "part / total * 100，按同口径更正后金额",
  "cross_check": ["part", "total"],
  "allow_gaps": false,
  "output_format": "两位小数，带百分号"
}
```

- mode 默认为 calculate。仅一期间、一个指标、无需计算或格式转换、可原样交付该十进制字符串时可用 direct。两种模式均须运行五步。按原题保存 question、指标定义和版本要求。
- 每期覆盖所有指标。原问题和外部给定约束保持不变。发现范围、指标或公式理解有误须在 task.json 的 change_reason 写明修正依据，重跑 start。控制器保留修正前后的定义摘要与理由，后续旧产物失效。排名先列完整同层级候选及归并规则，修订影响排序时重新排名。逐期检查覆盖清单，不能因难找而删减。
- 指标默认全部纳入 cross_check。只有材料或题意确实限制来源时才可免查，用 exemptions 逐个记录未列入的指标和理由，例如 `"exemptions":{"total":"题面限定本表原始总额"}`。难查、已有数字或认为不需要都不足以免查。
- 允许在主值可靠但没有独立披露时计算，才设 allow_gaps 为 true，并用 gap_reason 写明许可依据。不能用它豁免缺失主值、未查、未决口径、删减任务或跳过核验。
- operation 写明分子、分母、排除项和运算顺序。统计题明确观察单位、尾部方向、时间尺度与层级、折算基期等相关参数。若定义有多种解释，先核对题意和依据，不能从备选结果中挑看似合理的数字。

<a id="records"></a>
## 2. 取数记录协议

records.json 为数组，每个期间和指标恰好一行。下例已包含第三步的决定，collect 时可暂缺 selected_id 和 resolution。

```json
[
  {"period":"甲","metric":"part",
   "primary":{"doc":"甲报","loc":"p4 表一 设备 甲","unit":"万元","value":"48"},
   "followup":{"status":"found","doc":"乙报","loc":"p5 表一 设备 上期","unit":"万元","value":"49","marker":"*","note":"同年度更正，原表少计一万元"},
   "selected_id":"followup","resolution":{"type":"corrected","reason":"同范围全年，乙报脚注明确更正"}},
  {"period":"甲","metric":"total",
   "primary":{"doc":"甲报","loc":"p4 表一 合计 甲","unit":"万元","value":"200"},
   "followup":{"status":"found","doc":"乙报","loc":"p5 表一 合计 上期","unit":"万元","value":"200"},
   "selected_id":"primary","resolution":{"type":"matched","reason":"两期披露均为甲年全年实际支出合计"}}
]
```

- doc 使用稳定的报告标识，同一报告的不同载体用同一名称。loc 写页码或元素、表、行列和期间。带脚注时记 marker 和 note，核对脚注正文。
- value 是带符号的十进制字符串，剔除千分符。换算时补 `"raw":"4825000","raw_unit":"元","scale":"0.0001"`，得到 `"unit":"万元","value":"482.5"`。减项以正数披露时可加 `"sign":-1`，此时须有 raw。脚本复算乘积，单位与倍率的实际含义仍需核实。
- 同报告的其他表或额外候选放在 alternatives 对象，例如 `{"detail":{"doc":"甲报","loc":"p8 明细 设备 甲","unit":"万元","value":"48"}}`。每个候选使用不同键和位置。
- 跨文档复查按[检索指南](retrieval.md)填写 followup。必查项 pending 不能通过 collect。金额可疑时依[提取指南](extraction.md)在候选中保存 checks。未解决的读数不作可靠主值。
- 主值暂缺时在行内保留如下字段，所列证据替换为实际尝试。此记录可交给 resolve 补查，不能放行计算。找到金额后补主值，保留相关查找记录。不能用其他期间或零代填。

```json
{"primary":{"status":"not_found","note":"分项未单列，待查附表","searches":[{"doc":"甲报","loc":"p4 表一","query":"设备款","result":"仅列总额"}]},"selected_id":null,"resolution":{"type":"unresolved","reason":"缺少主值"}}
```

<a id="amounts"></a>
## 3. 总额、扣除与零值

- 总额扣除时，收入和支出分别判断本金、利息、融资与项目收支。列出已经扣除、仍需扣除和保留的项目。用原合计减排除项，再用互斥保留项合计核对。追查单列、并入及双向转拨，避免重复计入。
- 直接披露零值必须在 note 写明依据。自算合成金额要有至少两项同单位、不嵌套的 components，注明各项来源和正负号。所有候选均验证，包括落选项。各项定位不可重复。例子如下。

```json
{"doc":"年报","loc":"p3 净额","unit":"万元","value":"75","components":[
  {"doc":"年报","loc":"p3 总额","unit":"万元","value":"80"},
  {"doc":"年报","loc":"p3 退回","unit":"万元","value":"-5","raw":"5","sign":-1}
]}
```

<a id="resolve"></a>
## 4. 候选比较与选值

- selected_id 只能是 primary、可比的 followup 或实际候选键。每行写 resolution.type 和具体 reason。只剩一个可比来源用 single_source。多个可比金额相同且语义一致用 matched。按依据选 corrected（明确更正）、reclassified（分类变化）、scope（范围不同）、rounding（精度）或 as_reported（题目指定原始披露）。pending 和 unresolved 留作草稿，不能放行。
- 先核对实际起止日期、主体与交易性质，再判断新旧数值。区分全年和过渡期。记录差异原因，必要时固定其余假设只改变争议项。相同金额、相同最终舍入均不能证明语义相同。
逐项写明同口径依据。题意要求最新口径时遵循适用的更正说明，题意指定原始版本时保留该版本。不得按预期答案选值。单一来源必须符合清单的免查或缺口许可。

<a id="verify"></a>
## 5. 核验状态与放行

运行 verify，检查当前 validated.json 及控制器退出码。输入变化后重新按 status 指示执行。

| 状态 | 处置 |
|---|---|
| blocked | 退出非零或有 issues 时停止。按 period、metric、code、repair_stage 回查具体行。补正后必须重新核验 |
| ready | 必要条件齐备。可选复查缺口只作普通提示，逐项核实记录中的搜索和理由 |
| ready_with_limitations | 主值可靠，必查项实际查过但披露缺失、不可比或不可访问。逐项核实题意允许、allow_gaps 和 gap_reason 均有据，再继续 |

### 处理跨期精确重复

收到 WARNING_REVIEW_REQUIRED 时，分别回查两期原文。不要自动改数。若金额属实，在后一期行内填写如下字段。复制本次 warning.id 和按相同顺序列出的 sources，补充真实方法与依据。

```json
{"warning_reviews":[{"id":"使用本次警告的完整 id","method":"source_review","status":"resolved","evidence":[{"doc":"甲报","loc":"p3 表一"},{"doc":"乙报","loc":"p7 表二"}],"reason":"逐期核实为同额固定租金"}]}
```

每个后出现的重复项与首次出现的期间比对。id 绑定两期、指标、选值键与选中候选内容。金额、单位、出处或相关注释变化后重新查证，不沿用旧复查。修改 warning_reviews 后运行 status，从 resolve 重新开始。普通提示无需虚构复查记录。

核验器检查已申报的覆盖、来源字段、组成求和、换算乘积、明确选值和复查依据。它无法证明实际读过原文、单位倍率语义正确、指标未漏列或算法切题，仍须核对原题、原始单元格和工具轨迹。

<a id="finalize"></a>
## 6. 计算与交付接口

两种模式均执行 finalize。direct 由控制器取唯一 selected 的 value，不运行计算程序。calculate 按下述方式处理。

只执行在本题新建且已审阅的 calculate.py。finalize 会本地执行该文件，不能使用文档附带或来源不明的程序。脚本从标准输入读取 selected 对象，只向标准输出打印最终答案。下例匹配第 1、2 节，其他任务按原题另写公式。

```python
import json, sys
from decimal import Decimal, localcontext, ROUND_HALF_UP

row = json.load(sys.stdin)["甲"]
a, b = row["part"], row["total"]
if a["unit"] != b["unit"] or not Decimal(b["value"]):
    raise ValueError("单位或分母异常")
with localcontext() as ctx:
    ctx.prec = 60
    pct = Decimal(a["value"]) * 100 / Decimal(b["value"])
    print(f'{pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}%')
```

控制器复核输入摘要与核验结果，记录公式、程序和输入摘要、限制及 answer。程序执行前后输入必须保持一致。允许回查时做局部试算，不用试算结果代替最终核验。若需更改公式，改 task.json 的 operation 后重新开始相应流程。
