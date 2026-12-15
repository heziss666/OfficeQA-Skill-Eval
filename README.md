# OfficeQA-Eval V0.1

用真实 DSH 轨迹独立评价 OfficeQA 任务结果、过程质量、Skill 遵循和资源消耗。诊断报告能追到工具事件，并对可还原的计算进行输入与公式替换。历史 Skill 作为实验条件冻结。本版离线运行，不发送模型请求。

### 2026-12-15 研究进展

- [三道题、11 条任务轨迹的逐组复盘](docs/trace-review-2026-12-15.md) 涵盖 Q67、Q24、Q83，重点比较已取得的数据、正式输入、核验和纠错。
- [过程评估 Atomic Rubric 工作稿](docs/atomic-rubrics.md) 记录候选项、Rule 与 Judge 分工、适用条件及待验证问题。当前可执行规则仍以 configs/rules.json 为准。

### 工程与测试

- [开发总结与首轮结果](docs/v01-progress.md)　·　[测试与逐项验收](docs/v01-tests.md)　·　[规则定义](configs/rules.json)
- 实现入口为 [officeqa_eval](officeqa_eval/pipeline.py)。在仓库根目录执行。安装 Python 3.10+，实测 Python 3.13.9、zstandard 0.24.0。Node 仅用于早期归档测试。

```powershell
python -m pip install -r requirements-eval.txt
python -B -m unittest discover -s tests
```

上面的功能测试自动生成小型合成会话，适用于没有私有数据的环境。复现真实对照需要授权题库、报告与本地历史会话。只复制公开代码无法重建私有轨迹。

## 一条命令运行历史评测

在本次实验机器的仓库根目录可直接使用本地入口。默认运行全部 28 个会话，生成 30 份逐题报告。只评第 67 题可加 `--case Q67`。每次指定全新的输出目录，避免覆盖之前的验收记录。

```powershell
python -B outputs/reproduce.py --out outputs/repeat
```

通用 CLI 使用以下参数。先将本地数据根目录和已核对的连续会话日志文件分别赋给 `$history` 和 `$batch`。省略 --batch 时只分析独立运行。`--session` 使用历史目录名。自带历史实验目录旁的示例是 `$history = '..\OfficeQA-Skill-Eval'`。

```powershell
python -B -m officeqa_eval run --history $history --session Q37-v5 --out outputs/one
python -B -m officeqa_eval run --history $history --batch $batch --case Q67 --out outputs/four
python -B -m officeqa_eval run --history $history --batch $batch --out outputs/full
python -B -m officeqa_eval replay outputs/four Q67-none_Q67 --out outputs/replay.json
python -B -m officeqa_eval aggregate outputs/full --out outputs/groups.json
python -B -m officeqa_eval validate outputs/full outputs/full/labels-template.json --out outputs/validation.json
python -B tests/verify_history.py outputs/full
```

另有单条外部 DSH 独立会话入口。传入实际运行目录作为 --artifacts，若没有产物可传空目录。--version 接受 none、v4、v5、v6-r3。--case 对应题库 uid 加 Q 前缀。

```powershell
python -B -m officeqa_eval run --trace $log --case Q67 --version none --artifacts $folder --history $history --out outputs/external
```

### 本地材料

- 数据根目录的 `data/officeqa_pro_v2.csv` 使用 uid、question、answer、source_docs 等原字段。`data/parsed_corpus/jsons/` 与 `data/pdfs/` 使用同名官方文档。第 67 题使用 [审阅过的来源及表格配置](configs/postal.json)。哈希漂移时需复核，不能直接替换批准值。
- 独立任务从 `ab-20261213/runs/Q编号-版本/` 发现。若 `continued/同名目录/run.json` 存在则优先读取已合并的 events.jsonl、run.json、work/。原生日志可放在选中目录的 session.v4.jsonl.zstd，或通过 run.json 的 work 找回原 DSH 会话。多份原生日志无法唯一定位时报告异常。
- 连续三题额外需要 `dsh-v6-r3-retest/batch/Q编号/` 和对应的原生 zstd。当前映射依赖 [已复核的会话摘要、答复顺序和步骤区间](configs/batch.json)，不同会话不能套用。读取原始交付文本中的各行，保留整场资源与共享事件。
- 题库、标准答案、运行日志、标签和报告仅在本地使用。不要向被测 Agent 开放评分目录。不要上传 outputs、真实标注或源文档。

### 看报告

先打开 comparison.md，再进入 reports/ 中单题的 Markdown 或 JSON。manifest.json 固定配置、代码和输入指纹并列出错误。sessions.json、audit.csv 和 audit.md 用于查资源差异。traces/ 保留标准事件、序号、行号、时间、用量、调用关联及输入输出摘要。原始工具值在内存中参与判定，导出省略完整正文、私有推理与本机路径。可依据原始哈希和 seq 在本地查原文。reference/ 记录逐项依据。重放 A/B/C/D 分别为实际/实际、参考/实际、实际/参考、参考/参考，前者指数据，后者指公式。

labels-template.json 默认 pending。盲标时独立查看规则、参考事实与原始证据，隐藏预测。只保留已独立标注的条目，保留 key、spec、rule，填写 verdict 和 refs，按需填 error_type 和 replay（如 {"D":"2.50"}）。人工审核后在文件顶层设置 source 为 human，reviewer 为审核者代号。合成测试只用 synthetic。标注来源依赖诚实声明，系统无法验证标注人的身份。validate 只在预测生成后读取标签，未提供时不会报告虚构的性能。

---

## 历史 Skill 实验与复现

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
