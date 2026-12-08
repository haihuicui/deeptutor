# DeepTutor 智能体质量测评(DeepEval)

基于 [DeepEval](https://github.com/confident-ai/deepeval) 的智能体输出质量测评,**零入侵**设计:

- 不修改 `deeptutor/`、`tests/`、`pyproject.toml` 任何一行;全部代码在本目录
- 进程内白盒调用 pipeline(不经 HTTP/WS,不需要启动服务)
- 所有运行时数据(设置、知识库、工作区)写入隔离的 `evals/.eval-home/`(可用 `DEEPTUTOR_EVAL_HOME` 改址),**绝不触碰你的真实数据目录**
- 裁判模型(judge)复用项目配置的 LLM,无需 `deepeval login` / OpenAI 账号

## 测评对象与指标

| 套件 | 数据集 | 硬门禁(确定性) | LLM 裁判指标 |
|---|---|---|---|
| Chat 问答(agentic RAG) | `datasets/chat_rag.json`(6 条,中英各半) | 答案非空;检索上下文存在(KB seed 或 rag 工具) | AnswerRelevancy ≥0.6、Faithfulness ≥0.7;ContextualRecall/Precision 仅观测 |
| TestCase 用例生成 | `datasets/testcase_req.json`(4 条:1 条 full + 3 条 analysis) | 测试点非空;分类/设计方法/优先级白名单;quote 校验比例 ≥0.7;用例 schema(步骤/预期完整、无 metadata.issues、数量窗口) | GEval: coverage_completeness、(full 模式再加 case_executability / step_consistency)≥0.6 |

> Chat 的"检索证据"说明:chat pipeline 会把 KB 检索结果**预置进系统提示**(SOURCES 事件,不产生工具调用),模型也可能在循环内再调 `rag` 工具。因此确定性门禁检查"检索上下文是否存在",而不是"rag 工具是否被调用"。

## 快速开始

```bash
pip install -r evals/requirements.txt

# 方式一:deepeval pytest 入口(逐条目 pass/fail)
deepeval test run evals/ -v
python -m pytest evals/test_chat_eval.py -v        # 只跑 chat
python -m pytest evals/test_testcase_eval.py -v    # 只跑 testcase

# 方式二:聚合报告 + 录制/回放
python -m evals.run --suite all --record           # 跑全量并录制 pipeline 输出
python -m evals.run --suite chat --replay          # 用录制结果重打分(调阈值零 agent 成本)
```

## 凭证配置

二选一:

1. **环境变量**(CI 推荐):
   - `DEEPTUTOR_EVAL_API_KEY` / `DEEPTUTOR_EVAL_MODEL`(必填)
   - `DEEPTUTOR_EVAL_EMBEDDING_MODEL`(必填,chat 套件建索引需要)
   - `DEEPTUTOR_EVAL_BASE_URL`(默认 `https://api.openai.com/v1`)
   - `DEEPTUTOR_EVAL_EMBEDDING_API_KEY` / `DEEPTUTOR_EVAL_EMBEDDING_BASE_URL`(可选,默认复用 LLM 的)
   - `DEEPTUTOR_EVAL_JUDGE_MODEL`(可选,默认与被测模型相同)
2. **零配置**:未设置时自动(只读)复用本仓库 `data/user/settings/model_catalog.json` 中已激活的 llm/embedding 配置。

其他环境变量:

- `DEEPTUTOR_EVAL_HOME`:固定评测运行时目录;复用已建好的 KB 索引(默认 `evals/.eval-home`,已 gitignore)
- `DEEPTUTOR_EVAL_MAX_ITEMS`:只跑每个数据集前 N 条(调试切片)
- `DEEPEVAL_TELEMETRY_OPT_OUT`:conftest 默认置 `YES`

## 成本与耗时参考(DeepSeek 档模型)

- chat 全量:6 条 × (1-3 轮 agent + 4 个裁判指标) ≈ 6-7 分钟
- testcase 全量:1 条 full(分析+生成,约 15-25 次 agent 调用)+ 3 条 analysis ≈ 8-15 分钟
- `--record` 后 `--replay` 只消耗裁判调用

## 目录说明

```
evals/
  _env.py            # 环境变量与隔离 home(必须在任何 deeptutor import 前生效)
  conftest.py        # pytest 引导:home 隔离、marker 注册、catalog/KB fixtures
  settings_seed.py   # 向隔离 home 写入 model_catalog.json
  judge.py           # DeepTutorJudgeLLM(DeepEvalBaseLLM):项目配置驱动的裁判
  capture.py         # StreamBus 事件收集 → CapturedTurn
  checks.py          # 确定性断言(硬门禁,无 LLM)
  metrics.py         # DeepEval 指标工厂
  reporting.py       # scores.jsonl 计分记录
  runners/           # chat_runner.py / testcase_runner.py(进程内调用 pipeline)
  datasets/          # 黄金测试集(JSON)
  corpus/            # chat RAG 专用语料(答案只存在于这些文档)
  test_chat_eval.py / test_testcase_eval.py   # pytest 入口
  run.py             # CLI:--suite/--record/--replay + 聚合 JSON 报告
```

## 扩展新智能体

复用 `capture.py` 的总线收集器与 runner 骨架:为新 pipeline 写一个
`runners/<agent>_runner.py`(组装 UnifiedContext → 调用 pipeline → 返回
Captured 结构),加一份数据集与 `test_<agent>_eval.py`。question 出题、
research 深度研究可按此模式追加。
