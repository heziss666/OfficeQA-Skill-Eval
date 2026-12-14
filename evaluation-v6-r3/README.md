# Financial Document Analysis v6-r3 验收

设计依据、逐条处理决定、结果和限制见 [修改对照](修改对照.md)。仅将 skills/financial-document-analysis 整个目录作为 Skill 使用，不把 evals 交给被测模型。旧版本请单独保留。旧重复值复查记录不能直接迁移，需按新警告编号回查两处来源。

建议 Python 3.10 以上，仅标准库。finalize 会在计算模式运行本题 calculate.py。只用自己审阅过的程序。Python 隔离参数不提供系统级沙箱。

## 复现检查

在解压的 evaluation-v6-r3 目录下运行以下命令。

```sh
python -B -m unittest discover -s evals
python -B evals/grade.py evals/sample evals/answers.json --reviews evals/reviews.json
```

第二条命令对照 evals/sample-results.json，检查执行轨迹、程序与核验记录、逐题回答和独立评审。不会执行样例程序。样例 workflow.json 仅替换了原工作目录。请勿直接在样例上恢复执行。

## 新试做

1. 仅复制 Skill、evals/observe.py 及试题材料到临时目录。observe.py 与 financial-document-analysis 文件夹同级。每个题号对应一个独立工作目录。连续试做提供 evals/inputs/连续三题.txt 和 P1–P3 三个材料目录。旧五题用题目.txt 与 S1–S5。M1、M2 从 cases.json 单独提取题面。真实题索引见 [OfficeQA 题号](../docs/officeqa-case-ids.json)。使用获准的本地题库和语料从题号读取题面。
2. 被测模型直读 SKILL.md。每次读指定章节用 `python ../observe.py read task` 等命令，参数用章节锚点 task、records、amounts、resolve、verify、finalize，或 retrieval、extraction。可同时读同一步的多个章节。把控制器命令替换为 `python ../observe.py init` 等对应动作。观察器转发实际输出与退出码，不代答、不决定下一步。
3. 将原始交付按题号保存为 JSON 字符串映射，保留末尾零及单位。按原题、原文、代码和案例逐项核实 review 和 forbidden_behavior，独立填写评审记录。每项需有 passed 及 evidence，发现违规写 violations 列表，可选 tokens。参考 evals/reviews.json。请勿让被测模型给自己打分。
4. 用 grade.py 指定新的父目录、答案及独立评审。缺轨迹或缺评审时相应分数未知，不能宣称流程完整。评测结果包含每题应读章节与按阶段读取数、适用检查、实际调用、已尝试与可比披露数量、时间和最终交付。分母为 cases.json 对该题定义的适用项。早读全文不算完成后续各阶段要求。普通用户无需安装评测记录器。
5. grade.py 对答案做严格字符串对照。OfficeQA 正式成绩按原评测项目 reward.py 用原始回复另算，特别注意列表、千分符和小数格式。audit.py 仍支持旧五题 JSON 列表的产物复核，不能代替真实调用记录。
