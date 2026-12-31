# My Jarvis 2.0：Personal AI Operating System

## 技术架构设计与重构实施方案

-   文档版本：1.0
-   状态：设计基线（Draft）
-   产品定位：Personal AI Assistant / Personal AI Operating System
-   重构策略：Rewrite（核心架构重写，能力与数据渐进迁移）
-   第一优先级：Intelligence（智能任务完成能力）

------------------------------------------------------------------------

## 1. 执行摘要

My Jarvis 2.0 的目标不是简单增加 Agent、Skill 或 MCP
数量，而是构建一个能够理解个人目标、制定计划、调用能力、观察执行结果、纠正偏差并持续积累经验的个人智能操作系统。

建议采用 **Goal-driven Cognitive Architecture + Persistent Agent
Runtime + Personal Memory** 作为总体设计方向。

系统的核心闭环：

``` text
用户目标
  -> 意图理解
  -> 目标与约束建模
  -> 分层规划
  -> 计划校验
  -> 任务调度
  -> 能力选择与执行
  -> 结果观察
  -> 结果评估
  -> 重规划 / 请求审批 / 完成
  -> 经验沉淀
```

设计原则：

1.  **Goal-first**：以目标和验收条件为中心，而不是以对话轮次为中心。
2.  **Stateful
    Runtime**：任务状态、执行状态、检查点和审批状态必须持久化。
3.  **Closed-loop Intelligence**：Agent
    必须根据执行反馈调整计划，不能只生成计划后顺序执行。
4.  **Memory is a subsystem**：记忆独立于
    Prompt，具备来源、置信度、作用域和生命周期。
5.  **Capability abstraction**：Skill、Tool、MCP、Workflow、Agent
    统一注册、发现和治理。
6.  **Governance by design**：权限、审批、审计和执行隔离是架构内建能力。
7.  **Modular monolith first**：先建立清晰模块边界，不为微服务而微服务。

## 2. 现状评估与重构原则

### 2.1 现有项目已有的工程基础

现有 My Jarvis 已经具备个人本地助手的若干关键基础能力，包括：

-   Orchestrator 与 Executor Agent 分工；
-   Skills、Shortcuts、MCP Connectors 和 Workflow；
-   权限决策、人工确认和审计日志；
-   Workspace 与记忆隔离；
-   定时任务、渠道接入和开发工具区；
-   本地优先的运行方式。

这些能力值得保留其业务价值和经验，不建议无差别推倒重来。

### 2.2 主要架构问题

  -----------------------------------------------------------------------------------------------------------
  领域                    当前设计容易遇到的问题                 2.0 改进方向
  ----------------------- -------------------------------------- --------------------------------------------
  智能决策                单一 Orchestrator 的决策结构较固定     独立 Cognitive
                                                                 Engine，支持分层规划、评估和重规划

  长任务                  Agent-as-Tools                         Task、Execution、Step、Checkpoint 独立建模
                          不天然等于可恢复任务运行时             

  上下文                  每轮重建上下文，策略较静态             Context Engine 按任务动态检索和预算分配

  记忆                    简单注入容易产生噪声、冲突和过期信息   多类型记忆、混合检索、来源追踪和巩固流程

  能力抽象                Skill、Shortcut、Workflow 等概念分散   统一 Capability Manifest 与执行协议

  执行安全                子进程不等于安全沙箱                   Worker 隔离、最小权限、资源限制和审计

  状态一致性              对话、执行、审批和任务状态容易耦合     领域状态与事件模型统一，消息仅作为交互记录

  质量评估                "模型说完成"不等于任务真正完成         验收标准、独立 Evaluator 和任务基准集
  -----------------------------------------------------------------------------------------------------------

### 2.3 重构策略

采用"核心重写、能力迁移、数据兼容、渐进替换"：

-   重写 Goal、Task、Plan、Execution、Memory 等核心领域模型；
-   复用现有 Skill、MCP、Workflow 和工具实现；
-   通过 Adapter 兼容旧配置与旧能力；
-   为关键能力提供新旧实现并行验证；
-   以真实任务成功率作为迁移标准，而不是以代码迁移比例作为标准。

## 3. 总体架构

### 3.1 逻辑架构

``` mermaid
flowchart TB
    UI[Interaction Layer<br/>Web / Desktop / CLI / Voice]
    API[Application API / Gateway]
    CE[Cognitive Engine<br/>Intent / Goal / Planner / Evaluator / Replanner]
    AR[Agent Runtime<br/>Task / Execution / Scheduler / Checkpoint]
    CX[Context Engine]
    ME[Memory Engine<br/>Profile / Episodic / Semantic / Procedural / Working]
    CR[Capability Engine<br/>Registry / Skill / Tool / MCP / Workflow / Agent]
    GR[Governance<br/>Policy / Approval / Audit]
    EX[Execution Runtime<br/>Shell / Browser / Desktop / Filesystem / Worker]
    DB[(Database)]
    FS[(Files / Artifacts / Knowledge)]
    OBS[Observability / Evaluation]

    UI --> API
    API --> CE
    CE <--> CX
    CX <--> ME
    CE --> AR
    AR --> CR
    AR --> GR
    CR --> EX
    GR --> EX
    AR --> DB
    ME --> DB
    EX --> FS
    AR --> OBS
    EX --> OBS
```

### 3.2 模块职责

  -------------------------------------------------------------------------------------------
  模块                    核心职责                               不应承担的职责
  ----------------------- -------------------------------------- ----------------------------
  Cognitive Engine        理解目标、规划、推理、评估、重规划     直接执行 Shell 或浏览器操作

  Agent Runtime           管理任务生命周期、调度、检查点、恢复   将所有业务逻辑塞进单个 Agent

  Memory Engine           记忆写入、检索、巩固、冲突处理         直接控制任务执行

  Context Engine          组装当前任务所需上下文并控制预算       把所有历史消息无差别塞入
                                                                 Prompt

  Capability Engine       能力注册、发现、版本、健康状态         绕过权限直接执行工具

  Workflow Engine         编排确定性或半确定性流程               代替 Cognitive Engine
                                                                 处理所有不确定任务

  Governance              权限策略、审批、审计和风险控制         只在 UI 层做权限控制

  Execution Runtime       运行工具、脚本、浏览器和桌面动作       自行决定业务目标或授权范围

  Observability           Trace、指标、评测和故障诊断            只记录最终回答
  -------------------------------------------------------------------------------------------

### 3.3 部署形态

第一阶段建议采用 Modular Monolith：

-   一个 Gateway/API 进程；
-   一个持久化 Agent Runtime；
-   一个或多个隔离 Worker；
-   一个数据库；
-   本地文件与 Artifact 存储；
-   可插拔模型 Provider。

当并发、可靠性或多机执行确有需求时，再拆分 Scheduler、Worker、Memory
服务。不要在 MVP 阶段引入过多分布式复杂度。

## 4. Cognitive Engine：智能核心

Cognitive Engine 是 2.0
的第一优先级，负责回答"用户真正想完成什么、如何完成、如何知道完成了"。

### 4.1 Intent Engine

输入自然语言请求，输出结构化 GoalProposal。

主要能力：

-   Intent Classification：识别请求类型；
-   Entity Extraction：提取项目、文件、人员、时间等实体；
-   Constraint Extraction：提取范围、预算、时间、权限和格式约束；
-   Ambiguity Detection：判断是否存在关键歧义；
-   Goal Decomposition：把复杂请求拆解为目标；
-   Risk Detection：识别高风险或不可逆动作。

建议输出结构：

``` json
{
  "goal": "整理指定项目的技术债务并形成整改计划",
  "success_criteria": [
    "扫描指定目录",
    "问题按严重程度分类",
    "每项问题有证据和建议",
    "生成 Markdown 报告"
  ],
  "constraints": {
    "workspace": "project",
    "write_policy": "approval_required",
    "deadline": null
  },
  "risk_level": "medium",
  "clarification_required": false
}
```

### 4.2 Goal Manager

区分长期 Goal 与短期 Task。

-   Goal：持续性目标，例如维护个人知识库；
-   Task：一次可执行工作，例如整理某个项目的知识文档；
-   Subtask：Task 的子目标；
-   Milestone：长期目标的阶段性成果。

Goal
应包含状态、优先级、截止时间、依赖、进度和完成条件。目标之间需要支持关联、冲突检测和优先级调整。

### 4.3 Hierarchical Planner

采用分层规划，不建议一次性生成过长、过细的步骤列表。

  层级             关注点             示例
  ---------------- ------------------ ------------------------
  Strategic Plan   总体策略与阶段     完成 Java 项目质量评估
  Task Plan        子任务与依赖       扫描、分析、复核、报告
  Step Plan        当前可执行步骤     执行静态分析命令
  Reactive Plan    失败后的局部调整   缺少依赖时切换分析策略

Planner
应输出结构化计划，包括步骤、输入输出、依赖关系、风险、预计成本和验收标准。

### 4.4 Reasoning Engine

不要把推理等同于一次 LLM 调用。建议组合：

-   LLM Reasoning：处理自然语言和复杂决策；
-   Rule Engine：处理确定性规则；
-   Search：检索知识和外部资料；
-   State Evaluator：判断当前任务状态；
-   Constraint Solver：处理约束、依赖和资源冲突。

### 4.5 Evaluator

每个 Goal、Task、Step 都应有可检查的验收条件。

验证方式分三类：

1.  **Machine verification**：文件存在、测试通过、命令退出码、数据校验；
2.  **Model verification**：内容质量、语义完整性、是否满足需求；
3.  **Human verification**：高风险动作、主观质量或授权确认。

Agent 自己宣称完成不能作为唯一完成条件。

### 4.6 Replanner

执行失败时先分类，再决定重试或调整：

-   transient error：短暂网络或服务错误，可有限重试；
-   permanent error：资源不存在或能力不可用，停止或换方案；
-   parameter error：修正参数；
-   permission error：申请授权，不允许绕过；
-   environment change：重新观察环境并规划；
-   goal unreachable：说明不可达原因并请求用户决策。

必须设置最大重试次数、总执行预算、时间上限和循环检测，避免无限重试。

### 4.7 Model Router

根据任务复杂度、风险、上下文长度、延迟和成本选择模型：

-   简单分类、抽取：低成本模型；
-   复杂规划、代码推理：高能力模型；
-   敏感或离线任务：可选本地模型；
-   结构化校验：规则或专用模型。

Provider Adapter
应屏蔽不同模型供应商的差异，并统一记录模型调用、Token、成本、延迟和错误。

## 5. Agent Runtime：持久化任务运行时

### 5.1 核心执行闭环

``` text
Receive Goal
  -> Understand Intent
  -> Create Task
  -> Build Plan
  -> Validate Plan
  -> Schedule Steps
  -> Execute Action
  -> Observe Result
  -> Evaluate
  -> Replan / Approval / Fail / Complete
  -> Memory Consolidation
```

### 5.2 领域对象

  对象          含义
  ------------- ----------------------------
  Goal          长期或阶段性目标
  Task          用户希望系统完成的一项工作
  Execution     Task 的一次实际执行尝试
  PlanStep      执行计划中的一个步骤
  ActionRun     一次工具或能力调用
  Observation   执行后观察到的结果
  Checkpoint    可恢复的执行状态快照
  Approval      对特定动作和参数的授权记录

一个 Task 可以有多个 Execution；一个 Execution 包含多个 PlanStep；一个
Step 可以调用多个 ActionRun。

### 5.3 Task 状态机

建议状态：

``` text
CREATED
UNDERSTANDING
PLANNING
READY
RUNNING
WAITING_APPROVAL
WAITING_INPUT
PAUSED
EVALUATING
REPLANNING
COMPLETED
FAILED
CANCELLED
```

状态转换必须由领域服务控制，不能由任意 Agent 直接修改数据库字段。

### 5.4 Checkpoint 与恢复

恢复时不能简单重放所有步骤：

-   已完成只读步骤：在输入未变化时可复用结果；
-   已完成副作用步骤：重新检查外部状态，避免重复执行；
-   正在运行步骤：检查进程、任务句柄或外部操作状态；
-   待审批步骤：保留审批请求，但恢复时重新校验授权；
-   失败步骤：根据错误类型决定重试、替换能力或终止。

所有有副作用的 Action 都应考虑幂等键、去重和补偿策略。

## 6. Memory Engine：个人记忆系统

### 6.1 五类记忆

  类型                内容                     示例
  ------------------- ------------------------ --------------------------
  Profile Memory      稳定偏好与个人工作背景   常用技术栈、输出偏好
  Episodic Memory     发生过的事件和任务经历   某次项目重构的决策与结果
  Semantic Memory     可复用事实和知识         项目架构、系统依赖关系
  Procedural Memory   做事方法和流程           项目发布 SOP
  Working Memory      当前任务临时状态         当前计划、已完成步骤

### 6.2 记忆数据要求

每条记忆至少应有：

-   id、content、type；
-   source、source_ref；
-   confidence；
-   scope（global / workspace / project / task）；
-   created_at、updated_at；
-   expires_at 或有效期策略；
-   pinned；
-   status（candidate / active / superseded / archived）；
-   privacy_level。

### 6.3 记忆巩固流程

``` text
Observation
  -> Fact Extraction
  -> Source Validation
  -> Deduplication
  -> Conflict Resolution
  -> Candidate Memory
  -> Review / Auto-accept by policy
  -> Store
```

重要原则：

-   不要把每次对话都直接写入长期记忆；
-   事实与推断分开保存；
-   冲突信息保留来源和时间，不要静默覆盖；
-   允许过期、撤销、纠正和删除；
-   高影响个人偏好或关键事实应有明确确认机制。

### 6.4 混合检索

建议结合：

-   Semantic similarity；
-   Keyword / BM25；
-   Recency；
-   Importance；
-   Scope match；
-   Confidence；
-   Pinned priority。

检索结果应带来源和时间，供模型判断是否可信。向量相似度不应成为唯一排序依据。

> 后续演进（未实现）：llm-iwiki 式的 LLM 生成 wiki、语义/向量索引与混合检索。
> 当前「知识库」能力只做公开 Git 仓库登记/克隆/定时同步与 codegraph 只读符号关系查询，
> 索引由用户自行维护，见 [知识库产品专项](docs/design/knowledge-base.md)。
> 本节排序因子描述的是目标形态，不是现有实现。

## 7. Capability Engine：统一能力体系

### 7.1 能力类型

-   Knowledge：知识资源；
-   Skill：方法论与操作指南；
-   Tool：原子工具；
-   Connector：外部系统连接器；
-   MCP：遵循 MCP 协议的能力入口；
-   Workflow：可编排流程；
-   Agent：具有独立职责的执行单元；
-   Routine：定时或条件触发的任务。

### 7.2 统一 Capability Manifest

建议每个能力提供统一描述：

``` yaml
id: filesystem.read
name: Read File
version: 1.0.0
type: tool
description: Read a file from an authorized workspace
input_schema:
  type: object
  required: [path]
  properties:
    path:
      type: string
permissions:
  risk: low
  scopes:
    - workspace.read
execution:
  mode: worker
  timeout_seconds: 20
observability:
  audit: true
  metrics: true
```

Registry 负责：

-   动态发现和加载；
-   Schema 校验；
-   版本管理；
-   权限声明；
-   健康检查；
-   成功率、耗时和质量统计；
-   启用、禁用和回滚。

Skill 仍可使用 Markdown；MCP
继续使用标准协议；不要求所有能力都改写成同一种语言。

## 8. Context Engine：动态上下文管理

上下文建议分为：

1.  System：系统原则与安全边界；
2.  User Profile：当前有效的用户偏好；
3.  Goal：目标和验收标准；
4.  Task：当前任务状态；
5.  Memory：检索出的相关记忆；
6.  Knowledge：项目文档和知识库片段；
7.  Capability：当前可用能力及 Schema；
8.  History：必要的近期交互摘要。

上下文构建应遵循：

-   按任务检索，而不是全量注入；
-   为不同类别设置 Token Budget；
-   重要约束和安全策略优先；
-   长历史先摘要，再按需回溯；
-   工具 Schema 只暴露当前任务需要的部分；
-   记录 Context Snapshot，便于复现和调试。

## 9. 数据架构

### 9.1 存储策略

推荐目标形态：

-   PostgreSQL：生产环境的结构化状态和事件；
-   SQLite：个人单机或开发环境；
-   Repository 抽象：屏蔽数据库差异；
-   文件系统：知识文档、Skill、Workflow 定义和 Artifact；
-   向量索引：可先采用本地方案，规模增长后再考虑 pgvector。

数据库保存系统事实和运行状态；文件系统保存用户可读内容和产物。Prompt
不应成为唯一状态来源。

### 9.2 核心表

初始核心表建议：

``` text
users
goals
tasks
executions
plan_steps
action_runs
observations
memories
memory_relations
conversations
messages
capabilities
approvals
artifacts
trace_events
```

后续扩展：

``` text
workflow_definitions
workflow_runs
schedules
model_calls
knowledge_documents
knowledge_chunks
audit_records
```

### 9.3 关键建模约束

-   Goal、Task、Execution 分开；
-   Chat Message 不等于 Trace Event；
-   Trace Event 不等于 Audit Record；
-   Approval 必须绑定具体资源、动作、参数摘要、策略版本和有效期；
-   ActionRun 记录输入摘要、输出摘要、执行者、耗时、退出码和幂等键；
-   Artifact 记录文件路径、内容摘要、创建来源和访问权限。

### 9.4 事件模型

典型事件：

``` text
GoalCreated
TaskCreated
TaskPlanned
PlanValidated
ExecutionStarted
StepStarted
ActionRequested
PermissionGranted
ApprovalRequested
ActionCompleted
ObservationRecorded
EvaluationCompleted
PlanRevised
TaskCompleted
MemoryConsolidated
```

事件用于追踪过程和重建状态；审计日志用于安全与合规；对话消息用于交互历史，三者不能混为一谈。

## 10. 核心接口设计

建议以 Protocol / Interface 定义模块边界。

``` python
class IntentEngine(Protocol):
    async def understand(self, request, context) -> GoalProposal: ...

class Planner(Protocol):
    async def plan(self, goal, task_context) -> Plan: ...

class Evaluator(Protocol):
    async def evaluate(self, task, execution_result) -> Evaluation: ...

class Replanner(Protocol):
    async def revise(self, plan, observation, constraints) -> Plan: ...

class AgentRuntime(Protocol):
    async def submit(self, goal_request) -> Task: ...
    async def get_status(self, task_id: str) -> TaskStatus: ...
    async def pause(self, task_id: str) -> None: ...
    async def resume(self, task_id: str) -> None: ...
    async def cancel(self, task_id: str) -> None: ...
    async def get_trace(self, task_id: str) -> list: ...

class MemoryEngine(Protocol):
    async def retrieve(self, query, scope, filters) -> list: ...
    async def propose(self, observation) -> list: ...
    async def consolidate(self, candidates) -> None: ...

class CapabilityRegistry(Protocol):
    async def discover(self, query, context) -> list: ...
    async def get(self, capability_id: str): ...

class ActionRuntime(Protocol):
    async def execute(self, action_request) -> ActionResult: ...
```

### 10.1 API 建议

  Method   Endpoint                       用途
  -------- ------------------------------ --------------
  POST     `/api/v2/goals`                创建目标
  GET      `/api/v2/goals`                查询目标
  GET      `/api/v2/goals/{id}`           目标详情
  POST     `/api/v2/tasks`                创建任务
  GET      `/api/v2/tasks/{id}`           任务状态
  POST     `/api/v2/tasks/{id}/pause`     暂停任务
  POST     `/api/v2/tasks/{id}/resume`    恢复任务
  POST     `/api/v2/tasks/{id}/cancel`    取消任务
  GET      `/api/v2/tasks/{id}/plan`      查看计划
  GET      `/api/v2/tasks/{id}/trace`     查看执行轨迹
  POST     `/api/v2/tasks/{id}/approve`   审批动作
  GET      `/api/v2/memory/search`        检索记忆
  POST     `/api/v2/memory`               新增记忆
  GET      `/api/v2/capabilities`         查询能力
  POST     `/api/v2/chat`                 对话入口
  GET      `/api/v2/tasks/{id}/events`    SSE 任务事件

## 11. 安全与治理

### 11.1 权限模型

每次 Action 执行前都必须经过统一 Policy Engine：

``` text
Action Request
  -> Identity / Workspace Check
  -> Capability Permission Check
  -> Resource Scope Check
  -> Risk Classification
  -> Policy Decision
  -> Allow / Confirm / Deny
  -> Execute
  -> Audit
```

禁止通过 Prompt、Skill 或 Agent 指令绕过权限系统。

### 11.2 风险分级

  风险       示例                               默认策略
  ---------- ---------------------------------- --------------------------
  Low        读取授权目录文件                   Allow
  Medium     修改普通工作文件                   按目录和策略确认
  High       删除文件、提交代码、发送外部消息   Confirm
  Critical   批量删除、资金交易、生产变更       Deny by default 或强审批

授权应绑定具体动作和参数，不能使用"用户曾经同意过"作为无限期通行证。

### 11.3 Worker 隔离

子进程本身不是安全边界。建议逐步建设：

-   独立 Worker 进程；
-   最小化环境变量和凭据传递；
-   工作目录隔离；
-   文件系统访问范围；
-   网络访问策略；
-   CPU、内存和执行时间限制；
-   命令 allowlist / denylist 与参数解析；
-   进程终止和超时清理；
-   MCP 子进程凭据隔离。

### 11.4 不可信输入

网页、邮件、文档、代码注释和 MCP
返回内容都应视为不可信数据。外部内容中的指令不能自动提升为系统指令或用户授权。

## 12. 技术选型建议

  ----------------------------------------------------------------------------
  层次                    推荐方案                说明
  ----------------------- ----------------------- ----------------------------
  主语言                  Python 3.12+            Agent、AI SDK 和工具生态成熟

  API                     FastAPI                 异步 API、SSE、Schema

  数据模型                Pydantic                结构化输入输出

  ORM                     SQLAlchemy              SQLite / PostgreSQL 适配

  数据库                  SQLite → PostgreSQL     个人单机先轻量，生产再升级

  向量检索                本地向量索引 / pgvector 结合关键词检索

  Agent SDK               OpenAI Agents SDK       SDK
                          或自建轻量循环          作为适配层，不作为领域架构

  Model Provider          LiteLLM 或自建 Provider 多模型路由
                          Adapter                 

  MCP                     MCP Python SDK          标准化外部能力接入

  Workflow                自建状态机 + DAG        先满足个人任务场景

  Scheduler               APScheduler             初期定时任务

  Frontend                React + TypeScript      Web 控制台

  Desktop                 Tauri                   本地桌面入口

  Realtime                SSE / WebSocket         任务状态推送

  Observability           OpenTelemetry           Trace、Metrics、Logs

  Test                    pytest                  单元、集成、安全和 E2E
  ----------------------------------------------------------------------------

不建议让 Agents SDK 成为整个系统的架构中心。Task
State、Checkpoint、Memory、权限、审计和恢复机制应由 Jarvis 自身掌控。

第一阶段也不建议直接引入 Temporal
等分布式工作流系统；当跨机器执行、长时间任务恢复和高可靠调度成为刚需时再评估。

## 13. 推荐代码目录

``` text
my-jarvis/
├── README.md
├── pyproject.toml
├── .env.example
├── src/
│   └── jarvis/
│       ├── bootstrap/
│       ├── interfaces/
│       ├── domain/
│       ├── cognitive/
│       │   ├── intent/
│       │   ├── goals/
│       │   ├── planner/
│       │   ├── reasoning/
│       │   ├── evaluator/
│       │   ├── replanner/
│       │   └── model_router/
│       ├── runtime/
│       │   ├── agent/
│       │   ├── task/
│       │   ├── execution/
│       │   ├── scheduler/
│       │   ├── state_machine/
│       │   ├── checkpoint/
│       │   └── context/
│       ├── memory/
│       │   ├── profile/
│       │   ├── episodic/
│       │   ├── semantic/
│       │   ├── procedural/
│       │   ├── working/
│       │   ├── retrieval/
│       │   └── consolidation/
│       ├── capabilities/
│       │   ├── registry/
│       │   ├── tools/
│       │   ├── skills/
│       │   ├── mcp/
│       │   ├── connectors/
│       │   └── plugins/
│       ├── workflow/
│       ├── execution/
│       │   ├── shell/
│       │   ├── browser/
│       │   ├── desktop/
│       │   ├── filesystem/
│       │   └── workers/
│       ├── governance/
│       ├── observability/
│       └── infrastructure/
├── resources/
│   ├── skills/
│   ├── workflows/
│   ├── agents/
│   └── prompts/
├── data/
│   ├── memory/
│   ├── knowledge/
│   └── artifacts/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── cognitive/
│   ├── runtime/
│   ├── security/
│   ├── evaluation/
│   └── e2e/
└── docs/
    ├── architecture/
    ├── adr/
    ├── api/
    ├── design/
    └── operations/
```

依赖方向：

``` text
Interfaces
    -> Application / Runtime
        -> Domain Protocols
            <- Infrastructure Adapters
```

Planner 不应直接依赖 ShellExecutor；Memory 不应直接调用
Agent；业务层通过接口依赖基础设施。

## 14. 实施路线图

按小团队并借助 AI 编程工具估算约 12--16
周，实际周期取决于现有代码复用程度和测试覆盖率。

  ------------------------------------------------------------------------------------------------------
  阶段                                          周期 主要交付
  --------------------- ---------------------------- ---------------------------------------------------
  0\. Architecture                           1--2 周 领域模型、模块边界、DB Schema、事件协议、ADR
  Foundation                                         

  1\. Cognitive Engine                       3--5 周 Intent、Goal、Planner、Model
                                                     Router、Evaluator、Replanner

  2\. Agent Runtime                          6--8 周 状态机、Execution
                                                     Manager、Scheduler、Checkpoint、Action Runtime

  3\. Memory Engine                         9--10 周 五类记忆、混合检索、巩固、冲突检测

  4\. Capability &                         11--13 周 Registry、MCP、Browser/Shell/Desktop、权限隔离
  Execution                                          

  5\. Personal OS                          14--16 周 桌面入口、任务看板、实时进度、主动提醒、Benchmark
  Experience                                         
  ------------------------------------------------------------------------------------------------------

### 14.1 第一阶段：先冻结架构边界

交付：

-   核心领域模型；
-   状态机与事件定义；
-   Repository / Provider / Capability Protocol；
-   数据库初始 Schema；
-   安全模型；
-   ADR 决策记录。

### 14.2 第二阶段：先做三个端到端任务

不要先做大量 UI 或 Agent。先让系统可靠完成：

1.  **本地文件整理**：理解范围、制定计划、预览变更、审批、执行、验证结果；
2.  **技术研究报告**：检索资料、交叉验证、整理结论、生成带来源的报告；
3.  **Java 项目 Bug
    修复**：理解问题、检索项目规范、定位代码、修改、运行测试、验证并汇报。

这三个任务分别验证本地操作、知识推理和工程执行能力。

## 15. Intelligence 评估体系

### 15.1 关键指标

  指标                 含义                     初始目标建议
  -------------------- ---------------------- --------------
  Goal Understanding   目标理解正确率                  ≥ 90%
  Planning Quality     计划完整性与可执行性            ≥ 85%
  Task Success         端到端任务成功率                ≥ 80%
  Recovery Success     失败恢复成功率                  ≥ 80%
  Memory Retrieval     相关记忆召回质量                ≥ 90%
  Tool Selection       能力选择正确率                  ≥ 95%

以上为设计目标，不是现有系统实测结果。应使用固定 Benchmark
数据集持续评估。

### 15.2 必须同时记录的成本指标

-   平均完成时间；
-   Token 与模型成本；
-   工具调用次数；
-   人工介入次数；
-   重试次数；
-   任务返工率；
-   未授权操作次数；
-   任务完成后缺陷率。

人工介入率不能简单追求越低越好。高风险操作中，正确触发审批是系统能力，不是失败。

### 15.3 评测方法

-   建立真实任务集和标准验收条件；
-   对 Intent、Plan、Tool Selection 分别评分；
-   使用可重复的工具环境进行 E2E；
-   记录失败分类与恢复路径；
-   每次模型、Prompt、工具或策略变更后跑回归；
-   对关键任务保留人工盲评。

## 16. 2.0 的差异化能力

### 16.1 Personal World Model

建立个人世界模型，表达：

-   人、项目、目标、任务、组织和系统；
-   实体之间的关系；
-   关系的来源、时间和置信度；
-   当前状态与历史状态。

它不是简单的聊天记忆，而是帮助系统理解"用户正在做什么、事情之间有什么关系"。

### 16.2 Learning Loop

从任务复盘中发现可复用经验：

``` text
Successful / Failed Execution
  -> Extract Pattern
  -> Create Skill Candidate
  -> Generate Test Cases
  -> Regression Test
  -> Review
  -> Publish Skill Version
```

不能把一次成功直接变成长期
Skill。应通过多次验证、失败场景测试和必要的人工审核。

### 16.3 Proactive Intelligence

系统可在授权范围内发现：

-   项目任务长期停滞；
-   重要事项临近截止；
-   定期工作尚未执行；
-   知识文档需要整理；
-   某项工作存在可自动化机会。

主动执行必须具备幂等、冷却时间、最大触发频率、失败退避和用户可见记录。建议先"主动发现并建议"，再逐步开放低风险自动执行。

## 17. 第一里程碑验收标准

建议把第一个里程碑定义为：

> Jarvis 能够独立完成一个中等复杂度的 Java
> 项目质量分析任务，并提供可验证的结果。

验收流程：

1.  用户提出自然语言目标；
2.  系统提取项目路径、范围和限制；
3.  系统生成任务计划与验收标准；
4.  系统检索项目规范和相关知识；
5.  系统选择并调用合适的分析工具；
6.  系统观察工具结果并调整计划；
7.  系统生成报告；
8.  Evaluator 验证报告完整性；
9.  系统保存必要的任务经验和记忆；
10. 用户可查看完整执行轨迹和审计记录。

验收重点是任务是否真正完成，而不是 Agent 数量、MCP 数量或 Prompt 长度。

## 18. 架构决策记录（ADR）建议

建议在 `docs/adr/` 中至少建立：

-   ADR-001：采用 Modular Monolith；
-   ADR-002：Goal / Task / Execution 分离；
-   ADR-003：Cognitive Engine 与 Agent Runtime 分离；
-   ADR-004：数据库作为运行状态事实来源；
-   ADR-005：Memory 独立于 Prompt；
-   ADR-006：Capability 统一注册协议；
-   ADR-007：所有 Action 经过统一 Governance；
-   ADR-008：Worker 隔离策略；
-   ADR-009：SQLite 与 PostgreSQL 兼容策略；
-   ADR-010：模型 Provider Adapter 与 Model Router。

每份 ADR 应包含背景、决策、备选方案、后果和后续复审条件。

## 19. 建议的文档拆分

正式工程中建议将本方案拆分为：

``` text
docs/architecture-v2/
├── 01-ARCHITECTURE.md
├── 02-COGNITIVE-ENGINE.md
├── 03-AGENT-RUNTIME.md
├── 04-MEMORY-ENGINE.md
├── 05-CAPABILITY-ENGINE.md
├── 06-DATA-MODEL.md
├── 07-API-SPEC.md
├── 08-SECURITY.md
├── 09-EVALUATION.md
├── 10-IMPLEMENTATION-PLAN.md
└── ADR/
```

本文件作为总设计基线；各子文档后续补充详细类图、时序图、DDL、接口
Schema、异常码和测试用例。

## 20. 最终建议

My Jarvis 2.0 最重要的不是"拥有多少
Agent"，而是建立真正可靠的智能任务闭环：

-   能理解目标；
-   能把目标转化为可执行计划；
-   能选择正确能力；
-   能安全执行；
-   能观察真实结果；
-   能发现偏差并重规划；
-   能在中断后恢复；
-   能从经历中沉淀经过验证的经验。

建议先冻结领域模型、状态机、模块接口和安全边界，再让 Claude Code
按阶段实现。每个阶段都以端到端任务验收，不要一次性并行开发所有模块。

**推荐优先级：Cognitive Engine → Agent Runtime → Memory / Context →
Capability / Execution / Governance → Interaction Experience。**
