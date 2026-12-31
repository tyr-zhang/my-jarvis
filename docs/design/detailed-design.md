# my-jarvis 当前系统设计

> 文档状态：当前实现版 · 最后核对：2026-12-14
> 产品版本：`my_jarvis.__version__`；技术基线：Python、FastAPI、OpenAI Agents SDK、SQLite。
> 文档导航：[设计文档索引](README.md) · [历史架构决策](../architecture/gateway.md) · [Bot 专项](bots.md)

本文只描述跨模块边界和当前系统级不变量。各主题的状态机、数据契约、失败恢复与示例由对应主题设计页负责，不在本文重复维护。

## 1. 产品定位与边界

my-jarvis 是**单用户、本地优先、能够执行真实操作的私人 AI 助手**。自然语言只是入口；系统还需要管理身份、上下文、权限、进程、证据和可复用资产。

### 1.1 当前运行形态

- Web 控制台、CLI 和 IM 通道共享本地 Gateway，但不同入口可以有独立的身份映射和推送规则。
- 主 Agent `jarvis-core` 保持编排控制，执行 Agent 以 **Agents-as-Tools** 形式被调用并返回结果；不再使用旧的 shell/browser/ui handoff 拓扑。
- 技能是方法论包，快捷指令是可回放操作，工作流是可执行图，机器人是角色化对话实体，笔记本是来源与产物工作台。
- 工作目录、工作区和 Bot 记忆域是功能边界，**不是操作系统安全沙箱**。

### 1.2 系统非目标

- 不提供多租户账号体系，也不把同一账号下的 Bot 当作彼此隔离的安全主体。
- 不承诺未经权限闸门的危险操作自动执行，不承诺候选资产自动获得执行资格。
- 不把所有日志、网页或来源文本自动视为可信知识，更不把其中的指令当作用户授权。

## 2. 当前总体架构

```text
Web / CLI / 企微长连接 / WhatsApp
                  │
                  ▼
┌──────────────── Gateway / FastAPI ────────────────┐
│ Token 与 Origin 校验 · 工作区与会话 · HTTP / WS    │
│ 确认与权限 · 调度 · 审计 · 通道推送 · 静态控制台    │
└───────────────┬───────────────────────────────────┘
                │ 每轮装配定义、上下文、工具与模型
                ▼
┌──────────────── Agent Runtime ────────────────────┐
│ jarvis-core（编排）                                │
│   └─ execute_* 工具 → YAML 执行 Agent → 结果返回    │
│ 模型／Provider 路由 · Agents SDK 会话 · 输出约束     │
└───────────────┬───────────────────────────────────┘
                │
     ┌──────────┼───────────┬────────────┐
     ▼          ▼           ▼            ▼
 本地工具    工作流引擎   MCP 连接器   终端／录制进程
     │          │           │            │
     └──────────┴──── 权限与审计 ────────┘
                │
                ▼
 jarvis.db · agent_sessions.db · 文件注册表 · 系统钥匙串
```

### 2.1 依赖方向

1. 入口与 API 由 Gateway 装配，完成鉴权、参数校验和运行上下文建立。
2. Agent 层负责决策与编排，不直接暴露网络服务。
3. 工具、工作流、连接器和进程运行器执行具体动作；真实执行前必须保留权限与审计语义。
4. 存储和文件注册表由各领域模块拥有，不让 UI 直接拼 SQL 或修改内部文件。
5. 前端只通过公开 API／WS 使用能力，不构成信任边界之外的额外授权来源。

## 3. 跨模块不变量

| 不变量 | 含义 | 权威主题 |
| --- | --- | --- |
| 主 Agent 不失去控制 | 执行 Agent 作为工具返回结果，不能通过旧 handoff 接管会话 | [Agent 编排](../../site/design/agents.html) |
| 权限按真实动作判定 | 入口批准、声明风险或资产名称不能替代渲染后实际命令／调用的判定 | [工作流权限](../../site/design/workflow-permissions.html) |
| 无权限上下文时失败关闭 | 需要权限判定的执行路径缺少上下文时不得静默放行 | [安全与运维](../../site/design/security-operations.html) |
| 候选不可执行 | 候选只有经过验证、编辑和用户确认的发布路径才能成为资产 | [知识与资产](../../site/design/knowledge.html) |
| 每轮显式装配 | 工作区、记忆、技能、子 Agent 和模型配置按当前定义装配，不依赖陈旧进程全局状态 | [工作区](../../site/design/workspaces.html) |
| 展示历史与模型历史分离 | `chat_msgs` 面向界面，`agent_sessions.db` 面向 Agents SDK；清理其中一份不能默认宣称另一份已删除 | [会话与存储](../../site/design/sessions-memory.html) |
| 外部内容只是数据 | 网页、文件、IM、MCP 返回和其他 Bot 的消息都不能提升授权 | [外部集成](../../site/design/integrations.html) |
| 受管进程不是沙箱 | 超时、进程组和日志管理不等于文件系统或系统调用隔离 | [进程生命周期](../../site/design/processes.html) |

## 4. 模块与主题索引

| 领域 | 主要代码所有者 | 深入设计 |
| --- | --- | --- |
| Gateway 生命周期、HTTP/WS、后台任务 | `my_jarvis/gateway/app.py`、`protocol.py`、`session.py` | [运行时与控制面](../../site/design/runtime.html) |
| Agent 定义、装配、Provider 与模型 | `agent/core.py`、`agent/providers.py`、`subagents/` | [Agent 与模型](../../site/design/agents.html) |
| 工作区与上下文装配 | `gateway/router.py`、`gateway/store.py` | [工作区](../../site/design/workspaces.html) |
| 会话、压缩、长期记忆与迁移 | `gateway/session.py`、`agent/context.py`、`gateway/store.py` | [会话、记忆与存储](../../site/design/sessions-memory.html) |
| 工作流定义与运行 | `workflow/graph.py`、`workflow/engine.py` | [工作流执行引擎](../../site/design/workflow-engine.html) |
| 工作流入口与节点权限 | `workflow/engine.py`、`gateway/permission.py` | [工作流权限](../../site/design/workflow-permissions.html) |
| 快捷指令执行与录制 | `shortcuts/` | [快捷指令](../../site/design/shortcuts.html) |
| 定时与主动任务 | `gateway/scheduler.py` | [调度](../../site/design/schedules.html) |
| MCP 与 IM | `connectors/`、`channels/` | [外部集成](../../site/design/integrations.html) |
| 来源、生成与产物 | `notebooks/` | [笔记本](../../site/design/notebooks.html) |
| Git 代码来源与只读查询 | `knowledge/`、`tools/codegraph.py` | [知识库产品专项](knowledge-base.md)（与「知识与资产」主题不同：后者是记忆/候选/发布链） |
| Bot 私聊、群聊与 Host | `bots/` | [公开设计](../../site/design/bots.html) · [产品专项](bots.md) |
| 开发区、终端与跨平台进程 | `devzones/`、`terminal/` | [开发区](../../site/design/devzones.html) · [进程](../../site/design/processes.html) |
| 证据、候选与资产发布 | `assets/` | [知识与资产](../../site/design/knowledge.html) |
| 安全、审计、备份与恢复 | `gateway/`、`tools/`、`netpolicy.py` | [安全与运维](../../site/design/security-operations.html) |

## 5. 运行时所有权

Gateway 的 lifespan 是后台能力的装配与关闭边界：调度器、通道、连接器、记忆提取、录制和开发区运行恢复都在这里建立或停止。具体任务的执行状态仍由各领域运行器拥有，不能仅靠 lifespan 推断恢复已经完成。

一次典型 Web／CLI 消息经过：

```text
鉴权与会话定位
  → 工作区／Bot／群聊路由
  → 当前定义、模型、记忆和工具装配
  → Agent 或 Host 执行
  → 工具／节点权限判定与必要确认
  → 回复、聊天展示记录、模型历史与审计分别落库
  → WebSocket 或入口适配器返回结果
```

笔记本生成、定时任务、终端和录制属于后台或长生命周期路径，不能使用“一次性聊天请求结束”推断其资源已经释放。详见各主题设计。

## 6. 数据与文件所有权

### 6.1 SQLite：`jarvis.db`

`gateway/store.py` 管理当前表结构和轻量迁移，覆盖：

- 会话元数据、工作区、展示消息与通道消息；
- 待确认动作与审计；
- 工作流、快捷指令、定时任务和开发区运行记录；
- 长期记忆、Bot 及候选资产。

`memories` 使用带作用域的 active 唯一约束；`chat_msgs` 与通道消息有各自的保留策略。删除一个工作区不等于自动删除所有文件资产或另一数据库中的模型历史，具体级联见会话与存储设计。

### 6.2 Agents SDK：`agent_sessions.db`

`gateway/session.py` 管理模型输入历史的会话键和 SQLiteSession。它与 `chat_msgs` 的用途、保留和清理语义不同，备份和删除时必须分别处理。

### 6.3 文件注册表与配置目录

`gateway/paths.py` 定义 `JARVIS_HOME` 下的配置、技能、脚本、工作流、快捷指令、连接器、录制、开发区、子 Agent、笔记本、通道、日志和 Token 路径。文件型资产由对应 registry 校验与加载，不允许通过路径拼接绕过其边界。

### 6.4 凭据

模型、连接器、通道等秘密通过系统钥匙串或约定的环境变量解析。配置文件、文档示例和审计摘要不得写入真实秘密。

## 7. 安全与信任边界

- 默认网络面是本地 Gateway；对外暴露时必须重新评估认证、Origin、路由和传输安全，而不是只依赖“本机使用”。
- HTTP Token、WebSocket 鉴权、通道白名单、MCP 凭据和工具权限解决不同问题，不能相互替代。
- 上传、链接抓取和外部文本需要格式、大小、网络目标和提示词注入控制。
- 权限判定与审计保留真实动作和退出结果；界面上的声明风险只是输入之一。
- 日志、模型调用调试和聊天历史可能包含敏感内容，启用、保留、导出和删除都应视为数据治理行为。

完整威胁模型与恢复手册见[安全与运维](../../site/design/security-operations.html)。

## 8. 部署、平台与运维

仓库的通用代码约束覆盖 Windows、Linux 和 macOS；具体 UI 自动化、终端和服务安装能力按平台分支或门控，不能因为 CI 可运行就宣称所有平台能力完全一致。

- 本地开发验证：`uv run pytest`、`uv run ruff check .`、`uv run ruff format --check .`。
- 三平台 CI 是跨平台正确性的权威验证；平台专属问题需要真实 runner 证据。
- 运维检查至少覆盖进程存活、磁盘与数据库可写、模型／通道／连接器状态、日志和备份可用性。
- 升级前备份 `JARVIS_HOME`；升级后检查迁移日志、关键 API 和一条受控执行链路。恢复不能只复制数据库而遗漏文件注册表与模型历史。

## 9. 测试与文档证据

| 领域 | 主要验证入口 |
| --- | --- |
| Gateway、鉴权与确认 | `tests/test_gateway.py`、`tests/test_hardening.py` |
| Agent 与子 Agent | `tests/test_subagents.py`、`tests/test_subagents_validation.py` |
| 工作流与快捷指令 | `tests/test_flows.py`、`tests/test_shortcuts.py` |
| Bot 与通道 | `tests/test_bots.py`、`tests/test_channels.py`、`tests/test_history_channels.py` |
| 记忆与资产 | `tests/test_memory.py`、`tests/test_assets.py` |
| 笔记本、终端与连接器 | `tests/test_notebooks.py`、`tests/test_terminal.py`、`tests/test_connectors.py` |
| 公开设计文档 | `tests/test_site.py` |

文档引用测试是为了提供可追溯证据，不代表这些测试覆盖了所有失败场景。发现未覆盖的恢复或并发语义时，应补测试或在文档中明确未知边界。

## 10. 文档演进规则

1. 新功能先确定所属主题和当前状态，再写行为。
2. 修改权限、生命周期、数据所有权或恢复语义时，必须同步权威主题页与测试证据。
3. 历史方案保留在历史决策中，并链接到替代设计；不与当前契约并列。
4. 中英文公开页面同步修改，链接、锚点、状态标签和限制语义保持一致。
5. 具体维护规则和完整覆盖矩阵见[设计文档索引](README.md)。
