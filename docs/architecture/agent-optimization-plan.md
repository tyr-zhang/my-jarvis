# my-jarvis Agent 运行时架构优化方案

> 文档日期：2026-12-30  
> 视角：资深 Agent 技术架构师 / Harness Engineering  
> 目标：系统性提升 `my-jarvis` Agent 运行时的 KV Cache 命中率、上下文抗退化能力、流式可观测性、多步执行效率、模型可靠性与可量化评测能力。

---

## 优化清单与落地状态

| 优先级 | 模块 | 核心机制 | 落地位置 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **P0** | Prompt Cache 动静分离 | System Prompt 仅保留静态稳定前缀，按 `query` 召回的动态记忆通过 `call_model_input_filter` 临时注入 | `my_jarvis/agent/core.py` | 已交付 |
| **P0** | 工具大输出外置（Observation Offloading） | 超阈值（默认 4KB）的命令输出自动落盘至 `DATA_DIR/tmp/obs/`，仅返回头尾摘要与路径指针 | `my_jarvis/tools/offload.py`、`tools/shell.py` | 已交付 |
| **P0** | 真流式执行 + 真实 Token 采集 | `Runner.run_streamed` 实时推送 `stream_delta` 与 `tool_event`，采集真实 `input/output/cached_tokens` 落入 `llm_usage` 表并接入 `/api/usage` | `agent/core.py`、`gateway/store.py`、`gateway/app.py`、`webui/workspaces.js` | 已交付 |
| **P1** | `CoreLoop` DAG 并行 + 预算护栏 | 新增 `ready_wave()` 拓扑波次并发调度与 `ExecutionBudget` 步数/耗时护栏 | `my_jarvis/agent/cognitive.py`、`agent/core_loop.py` | 已交付 |
| **P1** | 模型可靠性（瞬态重试 + Fallback） | 识别 429/5xx/超时做指数退避重试，多模型配置下支持自动降级备用路由 | `my_jarvis/agent/core.py` | 已交付 |
| **P2** | 间接提示词注入隔离 | 提供 `wrap_untrusted(text, source)` 边界包裹 `<untrusted_data>` 隔离外部数据与指令 | `my_jarvis/tools/offload.py` | 已交付 |
| **P2** | 离线 Eval Harness | 内置确定性 Golden Cases 评测套件与 `jarvis eval` CLI，一键量化路由/安全/预算/缓存稳定性 | `my_jarvis/agent/evals.py`、`entrances/cli.py` | 已交付 |
