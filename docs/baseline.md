# OfficeQA Skill 评测

用 DeepSeek、Qwen、Kimi 的 OpenAI 兼容 Chat Completions API 对 OfficeQA Pro V2 的同一批 8 题做基线。基线使用统一的文本搜索、片段读取工具。每题独立会话，输入原始英文问题。此实现是轻量 API Agent，成绩反映这套工具下的表现。每题持续到提交答案或接口报错，不设检索轮次上限。

## 准备题库

从仓库根目录执行。使用 Python 3.10+（含 SQLite FTS5）。在 Hugging Face 的 databricks/officeqa-pro-v2 页面申请访问，用获准账号登录。已有本地下载可直接从 prepare 开始。

```powershell
python -m pip install huggingface_hub
hf auth login
hf download databricks/officeqa-pro-v2 --repo-type dataset --include "officeqa_pro_v2.csv" --include "parsed_corpus/jsons/*.json" --local-dir data
python pilot.py prepare data
```

prepare 从按 uid 排序的 90 题用种子 42 抽 8 题并冻结清单，同时索引 1,435 份解析文档。V2 无官方难度分组。模型只收到问题、统一工具说明和检索结果。答案保存在评测端的 pilot/manifest.json。

## 配置与运行

在运行脚本的环境中设置 DEEPSEEK_API_KEY、QWEN_API_KEY、KIMI_API_KEY 。默认模型分别为 deepseek-v4-pro、qwen3.7-plus、kimi-k2.6，可用对应的 *_MODEL 覆盖。每家可选对应的 *_BASE_URL 指向兼容端点，应填到 /chat/completions 之前。Qwen 和 Kimi 默认使用中国区端点。密钥通过环境变量读取。

```powershell
python pilot.py run
python pilot.py run --skill path/to/SKILL.md
```

第二条用于后续文本 Skill 对照，会把指定 Markdown 加入系统指令。模型都使用同样的检索器与语料。这批题如参与 Skill 开发，可用来调试；验证泛化效果需要另留未参与开发的题。

pilot/summary-baseline.json 列出逐题逐模型结果、各模型计数和 all_24_correct。correct / wrong 为官方评分结果，error / pending 表示请求异常或配置缺失。只要有未完成请求，整体结论就是 null。重跑会跳过已完成的同配置题目，重新尝试 error / pending。runs 下保留提交答案和模型输出的检索动作。请串行运行。同题同配置的首次完成结果用于基线。

评分器 reward.py 来自 databricks/officeqa，版本 7b9a3c154ef9fb40215bb67934afc43e6799de16，使用其默认数值容差；见 LICENSE-APACHE、NOTICE。数据独立按 CC BY-SA 4.0 分发。
