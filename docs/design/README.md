# my-jarvis 设计文档索引

> 最后核对：2026-12-19。本文负责文档归属、能力状态和更新规则；具体行为以各主题的当前设计页及其实现证据为准。

## 1. 文档分层与唯一归属

| 层级 | 位置 | 职责 |
| --- | --- | --- |
| 系统总览 | [detailed-design.md](detailed-design.md) | 当前系统边界、模块关系、数据所有权和跨模块不变量 |
| 主题设计 | `site/design/*.html` / `site/en/design/*.html` | 当前实现的主题契约、关键流程、失败恢复、代码与测试证据；中英文同源维护 |
| 产品专项 | [bots.md](bots.md) | Bot 产品需求、数据/API、Host 调度和验收设计 |
| 历史决策 | [../architecture/gateway.md](../architecture/gateway.md) | 保留已确认、已取代的架构决策及日期，不再充当当前行为契约 |
| 使用文档 | `site/docs/` / `site/en/docs/` | 安装、配置与操作说明，不承担架构规范职责 |

**规则：**同一规范只在一个主题文档中展开。其他页面可以保留一句提醒并链接过去，不独立维护另一份规则。官网设计页直接修改 HTML，不引入第二套生成源。

## 2. 能力状态口径

- **已交付**：当前代码存在完整执行路径，并有测试或明确的冒烟验证入口。
- **部分实现**：主路径可用，但文档必须列出缺失的恢复、安全或平台能力。
- **规划中**：只有设计或讨论，不得写成当前行为。
- **已取代**：保留历史价值，但必须指向替代它的当前设计。

状态描述针对具体能力，不用“M1–M3 全部完成”掩盖其中某个子项的差异。

## 3. 当前主题覆盖矩阵

| 主题 | 当前权威设计 | 实现／文档状态 | 主要实现证据 |
| --- | --- | --- | --- |
| 系统导览 | [设计总览](../../site/design/index.html) | 当前执行闭环、运行形态比较与章节导航 | 本矩阵与各主题实现证据 |
| Gateway 与运行时 | [运行时与控制面](../../site/design/runtime.html) | 已交付；持续补齐运维契约 | `my_jarvis/gateway/app.py`、`protocol.py`、`session.py` |
| Agent 与模型 | [Agent 编排与模型路由](../../site/design/agents.html) | 当前为 YAML + Agents-as-Tools；旧 handoff 已取代 | `my_jarvis/agent/core.py`、`my_jarvis/subagents/` |
| 工作区 | [工作区与上下文](../../site/design/workspaces.html) | 概念与项目／临时会话已交付 | `gateway/router.py`、`gateway/store.py` |
| 会话、记忆与数据 | [会话、记忆与存储](../../site/design/sessions-memory.html) | 已交付；备份和恢复需按本文运行手册执行 | `gateway/session.py`、`gateway/store.py`、`agent/context.py` |
| 工作流执行 | [工作流执行引擎](../../site/design/workflow-engine.html) | 图执行已交付；权限规范独立维护 | `my_jarvis/workflow/graph.py`、`engine.py` |
| 工作流权限 | [入口与节点权限](../../site/design/workflow-permissions.html) | 已交付；入口批准不替代节点判定 | `workflow/engine.py`、`gateway/permission.py` |
| 快捷指令 | [录制、回放与敏感参数](../../site/design/shortcuts.html) | 已交付；录制恢复与进程清理属于核心契约 | `my_jarvis/shortcuts/` |
| 定时任务 | [调度与主动执行](../../site/design/schedules.html) | 已交付；重叠、错过触发等策略须以代码为准 | `gateway/scheduler.py` |
| 连接器与通道 | [外部系统集成](../../site/design/integrations.html) | MCP、企微长连接、WhatsApp；旧企微回调已取代 | `my_jarvis/connectors/`、`my_jarvis/channels/` |
| 笔记本 | [来源、生成任务与产物](../../site/design/notebooks.html) | 已交付；来源信任与任务恢复是设计的一部分 | `my_jarvis/notebooks/` |
| 机器人 | [Bot 产品专项](bots.md) / [公开设计](../../site/design/bots.html) | 私聊、群聊、互发、Primary、导入导出和定时发言已交付 | `my_jarvis/bots/`、`tests/test_bots.py` |
| 开发区 | [上下文与受管执行](../../site/design/devzones.html) | 概念已交付；Profile／Goal／恢复细节持续深化 | `my_jarvis/devzones/` |
| 终端与跨平台进程 | [终端与进程生命周期](../../site/design/processes.html) | 按平台实现；受管进程不等于 OS 沙箱 | `my_jarvis/terminal/`、`my_jarvis/devzones/runner.py` |
| 知识与资产 | [证据、候选与发布](../../site/design/knowledge.html) | 记忆与候选两条链、四类沉淀产物、入口清单；候选不可执行；发布必须经过验证与用户确认 | `my_jarvis/assets/`、`my_jarvis/tools/memory.py`、`tests/test_assets.py`、`tests/test_memory.py` |
| 知识库（代码来源） | [知识库产品专项](knowledge-base.md) / [使用文档](../../site/docs/knowledge-base.html) | 已交付：公开 Git 仓库登记/克隆/6h 同步、同步时自动更新 codegraph 索引、只读查询工具与内置技能；不做语义索引 | `my_jarvis/knowledge/`、`my_jarvis/tools/codegraph.py`、`tests/test_knowledge.py` |
| 安全与运维 | [信任边界与运行恢复](../../site/design/security-operations.html) | 当前安全边界及运行手册；未承诺的能力明确列出 | `my_jarvis/netpolicy.py`、`my_jarvis/tools/`、`tests/test_hardening.py` |

## 4. 每篇主题设计的最低内容

1. 目标、非目标、当前实现状态。
2. 领域对象、模块所有权和关键不变量。
3. 至少一条真实成功链路，以及一条失败／超时／取消链路。
4. 数据、配置、API 或状态机契约；不适用时说明原因。
5. 权限、隐私、提示词注入或供应链边界。
6. 并发、重启、恢复、保留和删除语义。
7. 日志、审计、排障入口及对应测试。
8. 已取代方案与后续规划，且不得与当前实现混写。

## 5. 修改文档时的检查清单

- 行为描述已对照当前代码和测试，而不是复制历史版本。
- 新增当前能力有实现证据；规划能力带有明确标记。
- 规范只修改其权威主题页，引用方同步检查链接。
- 中英文页面结构、表格、状态标签和限制语义一致。
- 新增公开页面已加入 `tests/test_site.py::DESIGN_TOPICS`，并验证上下篇、锚点和双语互链。
- 运行 `uv run pytest tests/test_site.py -q`；涉及其他代码时运行完整测试。
