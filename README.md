# OfficeQA Skill Eval

一个财务文档分析 Skill 和配套评测项目。用 OfficeQA 的跨期取数、报表修订和计算任务检验两件事：模型能否答对，以及 Trace 能否证明它真的核对过来源和计算过程。

最近的 DSH 连续三题试验里，v6-r3 生成的三份核验记录都能重放，三题均未得分。Trace 显示模型先完成取数和试算，最后才批量运行控制器。这个结果揭示了当前实现的边界：控制器能验证命令顺序和记录一致性，真实检索顺序仍需从外部 Trace 判断。

- [Skill 设计历程](docs/design-history.md)
- [实验结果与已知问题](docs/findings.md)
- [与 Agent Insight 的关系](docs/agent-insight.md)
- [当前 Skill v6-r3](evaluation-v6-r3/skills/financial-document-analysis/SKILL.md)
- [实验复现与新试做](evaluation-v6-r3/README.md)
- [早期 API 基线](docs/baseline.md)

## 离线复现

在仓库根目录运行。需要 Python 3.10+，评分、核验和合成测试使用标准库。

```sh
python -B -m unittest discover -s evaluation-v6-r3/evals
python -B evaluation-v6-r3/evals/grade.py evaluation-v6-r3/evals/sample evaluation-v6-r3/evals/answers.json --reviews evaluation-v6-r3/evals/reviews.json
```

在 DSH 工作目录的 `.agents/skills/` 下放入完整的 v6-r3 Skill 目录。交给被测 Agent 的材料只需题面、获准文档及 Skill。评测者另外保留标准答案、评分规则和执行记录。仓库根目录的 `skills/` 用于历史 v4 实验。

公开材料包括代码、历史 Skill、合成测试和脱敏实验摘要。真实题通过题号关联本地获准语料。原始 Trace 和运行环境留在各自实验端。

## 来源与许可

OfficeQA 评分器保留上游 Apache 2.0 许可和归属记录。OfficeQA Pro v2 数据由原发布方提供，使用其数据访问和许可条款。当前仓库其余自有材料的授权以权利人声明为准。[NOTICE](NOTICE) · [OfficeQA 上游](https://github.com/databricks/officeqa) · [OfficeQA Pro v2](https://huggingface.co/datasets/databricks/officeqa-pro-v2)
