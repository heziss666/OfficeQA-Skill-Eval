# V0.1 测试记录与验收

环境为 Windows、Python 3.13.9、zstandard 0.24.0。运行位置为仓库根目录。真实数据运行前，按 README 设置 $history、$batch，重跑需改用新的输出目录。运行日志和返回码在本机 outputs/acceptance/。

## 实际执行

```powershell
python -B -m unittest discover -s tests
python -B -m unittest discover -s evaluation-v4
python -B -m unittest discover -s evaluation-v5
python -B -m unittest discover -s evaluation-v6/evals
python -B -m unittest discover -s evaluation-v6-r3/evals
node --test evaluation-v4/archive.test.cjs
python -B evaluation-v6-r3/evals/grade.py evaluation-v6-r3/evals/sample evaluation-v6-r3/evals/answers.json --reviews evaluation-v6-r3/evals/reviews.json
ruff check officeqa_eval tests
python -B -m officeqa_eval run --history $history --batch $batch --case Q67 --out outputs/q67
python -B -m officeqa_eval run --history $history --batch $batch --out outputs/history
python -B -m officeqa_eval run --history $history --session Q37-v5 --out outputs/other
python -B tests/verify_history.py outputs/history
python -B -m officeqa_eval replay outputs/q67 Q67-none_Q67 --out outputs/acceptance/replay.json
python -B -m officeqa_eval aggregate outputs/history --out outputs/acceptance/aggregate.json
python -B -m officeqa_eval validate outputs/history outputs/history/labels-template.json --out outputs/acceptance/meta.json
```

Python 新增 42 项、原有 28 + 17 + 46 + 68 项，共 201 项通过。Node 1 项通过。最终失败 0、跳过 0。合成评分回归、Ruff、真实历史核对和独立 CLI 检查均成功。重放与管线内 JSON 相等，独立聚合与 comparison.json 相等。运行新项目无需调用外部 API。

开发中暴露过四个问题。对称数组会让错误公式也得到正确值，已增加非对称对照。增强摘要核对后，测试夹具缺少输入哈希，已补齐。序列缺口新增一条预警，测试改为核对具体原因。初版重新聚合读取文件顺序不同，已统一排序并增设回归。原有测试没有发现失败。

## 验收矩阵

| 目标 | 状态 | 实际证据及边界 |
|---|---|---|
| 单命令运行 | 通过 | q67 与 history 的 manifest.errors 均为空 |
| 读取真实 DSH | 通过 | 28 份会话索引，1272 次独立及 75 次连续调用与返回配对，原始调用指向助手消息 |
| 独立事实 | 通过 | q67/reference/Q67.json 记录 144 项披露、30 项推导及冲突。程序交叉核对和模型读图，非人工金标 |
| 官方判分 | 通过 | verify_history.py 对照 27 项历史判分，首题四组复现 0、1、1、0 |
| 过程质量 | 通过 | Q67 真实运行逐项给出七条判定，外部事实缺失时不推测。仅首题有完整数值路径 |
| Skill 遵循 | 通过 | v4 输入关联、v5 直接计算、r3 批量补录与基线 N/A 分开判定。只覆盖五条候选规则 |
| 资源统计 | 部分通过 | 真实用量、调用、工具区间及续接间隔可查。提供商请求数、精确完整请求耗时、账单缺失 |
| 错误定位 | 通过 | 基线 seq 370–387、批次 seq 510–528 均可追到原始记录。定位可信度待独立验证 |
| 反事实重放 | 通过 | 四组 A/D 通过后均完成 B/C，独立 replay 对照一致 |
| 跨组分析 | 通过 | 30 份报告、27 个同题组间配对，连续实验未纳入独立配对 |
| 评测器验证 | 部分通过 | 模板、加载、合成标签混淆矩阵、定位、类别、重放测试已通过。真实 meta.json 为 no_independent_labels，不报告真实性能 |
| 可追溯报告 | 通过 | 原生事件引用、文件哈希、规则、代码摘要和逐题 JSON/Markdown 可查，重复聚合一致 |

合成测试覆盖重复、续接、乱序、并发、缺返回、缺用量与零值、批次拆分、错误恢复、替代路径、碰巧正确、核验放行及绕过、输入和公式单错与交互、替换不兼容、参考争议、缺测分母等。受控 Q999 测试从合成 zstd 开始。在真实 Q37-v5 上另跑单条入口，结果及资源可用，缺少任务参考的深度条目维持 UNKNOWN。未测试任意第三方脚本的语义等价性、未实施付费 Judge、外部人工盲标或新模型因果实验。
