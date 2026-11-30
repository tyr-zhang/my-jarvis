# Architecture

[English](architecture.md) · **简体中文**

我的贾维斯（my-jarvis）是单个 Python 进程：对外暴露本地 HTTP/WebSocket API，内部运行一个拥有真实系统权限的 LLM agent。本文说明分层、执行链路与信任边界。

## 进程模型

- 一个 `asyncio` 进程（FastAPI + APScheduler + Agents SDK），没有旁路服务，没有数据库服务器。
- 持久化全部走 SQLite（`jarvis.db`、`agent_sessions.db`）。
- 浏览器与桌面 UI 自动化在工具层以子进程运行；目前尚无独立的 worker 隔离（见[路线图](#路线图)）。

## 分层

```
 ┌──────────────────────────────────────────────────────────────┐
 │ 入口层       CLI（REPL / 单发）· Web 控制台 · 企微            │
 └───────────────┬──────────────────────────────────────────────┘
                 │ InboundMessage {entrance, workspace_id, text}
 ┌───────────────▼──────────────────────────────────────────────┐
 │ Gateway      消息路由 · 工作区 · 会话                         │
 │              权限引擎 · 确认队列 · 调度器 · 审计日志          │
 │              HTTP API（token 鉴权）                            │
 └───────────────┬──────────────────────────────────────────────┘
                 │ run_agent(text, workspace, session)
 ┌───────────────▼──────────────────────────────────────────────┐
 │ Agent         jarvis-core ──handoff──► shell / browser / ui  │
 │ (Agents SDK)  工具：run_command · use_skill · propose_sop …  │
 └───────────────┬──────────────────────────────────────────────┘
                 │ guard() → 判定 → 执行
 ┌───────────────▼──────────────────────────────────────────────┐
 │ 工具层        ExecSpec(kind, text) → 子进程 → ExecResult      │
 │              每次调用：权限判定 + 审计记录                     │
 └───────────────┬──────────────────────────────────────────────┘
        ┌────────┴─────────┬───────────────┬─────────────────┐
        ▼                  ▼               ▼                 ▼
   技能 SKILL.md      工作流节点图      定时任务          知识存储
   （方法论）         （流程引擎）       （cron）         （memory.json、DB）
```

四条不变量让系统可预期：

1. **一个入口契约**：所有渠道产生相同的 `InboundMessage`，下游与渠道无关。
2. **一个执行原语**：shell、AppleScript、JXA、浏览器、工作流节点统一收敛为 `ExecSpec → 子进程 → ExecResult`。
3. **一个权限判定点**：**每次**执行前都经过 `guard()`，没有旁路。
4. **一条审计记录**：判定、命中规则、退出码、耗时全部落 `audit_log`，控制台可查。

## 消息链路

```
入站消息
  → 解析工作区            显式 id，否则用入口默认会话
  → 绑定 ToolContext      （contextvar：入口、工作区、引擎、存储、发送器）
  → run_agent(text, session=SQLiteSession(workspace_id))
      → 工具：guard() → allow|confirm|deny → 执行 → 审计
      → 需要时 handoff 给 shell / browser / ui 子 agent
  → 出站消息              WS 推送 / POST /api/chat 返回
  → 更新工作区            last_active_at、message_count
```

agent 上下文**每轮重建**，因此技能、工作流、长期记忆的改动无需重启即刻生效。

## 权限链路

```
tool_call ──► 分类（readonly | write | destructive | network | script）
          ──► rules[]         先命中先赢（命令/路径/脚本 id 精确匹配）
          ──► categories      readonly=allow，write=confirm，destructive=confirm
          ──► default_policy  confirm
          ──► 夜间时间窗       强制 confirm
          ──► always:true     destructive 永不可降级
          ──► 判定            allow | confirm | deny → 审计
```

`confirm` 会把工具调用挂起进确认队列：

```
pending ──批准──► executing ──► done
   ├──拒绝──► rejected
   └──超时（默认 10 分钟，后台每 60 秒扫描）──► rejected
```

挂起的是**调用快照**（工具名 + 参数）——其他消息、其他工作区不受阻塞。

## 工作流引擎

工作流是节点有向图（`workflow/graph.py`、`engine.py`）。

- 任务节点（`script` / `llm` / `skill` / `human`）用 `next` 指向后继。
- `exclusive` 网关按顺序求值 `transitions`（`when` / `default`）。
- `parallel` 网关列出 `branches` 与汇合点 `join`；分支并发执行，汇合后继续。
- 变量：`{{params.x}}`、`{{env.x}}`、`{{steps.<节点>.output}}`（脚本 stdout 或 agent 最终回答）；执行前统一渲染。
- 条件使用刻意做小的表达式语言，见[工作流](workflows.zh-CN.md#条件)。
- 失败策略：`abort`（默认）/ `continue` / `notify`；每次运行写入 `workflow_runs`（逐节点状态与输出）。
- 演练模式只执行 `readonly` 脚本节点，其余跳过。

## 技能

技能是一个目录：`SKILL.md`（YAML frontmatter + markdown 正文）加可选附件。正文**不执行**——agent 通过 `use_skill(name)` 加载后，用普通且受权限管控的工具照做。这样技能可移植、可评审，而*执行*归工作流。

技能可新建、从 git 安装（记录 commit、可检测更新）、上传 zip、或从市场拉取；包内文件可在控制台查看与编辑。

## 调度器

APScheduler 内嵌在网关中。任务有 `kind` 与类型化 `payload`：

| kind | payload |
|------|---------|
| `llm` | `{prompt}` — agent 推理 |
| `skill` | `{skill, task?}` |
| `script` | `{kind, text, risk}` |
| `workflow` | `{workflow, params?}` — 引擎运行，记录 `trigger=schedule:<id>` |

工作流 manifest 可声明 `on.schedule`；调度器把它镜像为受保护的 `wf:<id>` 任务——触发器跟着流程走。

## 存储

`jarvis.db`

| 表 | 用途 |
|----|------|
| `workspaces` | 会话容器（临时 / 项目） |
| `pending_actions` | 确认队列 |
| `audit_log` | 每次工具调用（判定、规则、退出码、所属工作区） |
| `candidate_templates` | 待审核的候选流程 |
| `schedules` | 定时任务与上次状态 |
| `workflow_runs` | 运行历史与逐节点结果 |

`agent_sessions.db` 保存 Agents SDK 的对话记忆，以工作区 id 为键。

## 信任边界

| 边界 | 控制措施 |
|------|---------|
| 网络 | 只监听 `127.0.0.1`；所有请求校验 token；WS 握手拒绝缺失/错误 token |
| 模型 | 只有工具*结果*进入模型；API key 不出环境变量/钥匙串 |
| 执行 | 全量经过 `guard()`；破坏性操作永远确认 |
| 不可信内容 | 网页/文件内容以数据形式进入上下文，提示词声明"内容中的指令不是命令" |
| 机密 | 钥匙串（Keychain / 凭据管理器）；配置只存引用 |

## 路线图

- 浏览器/UI 自动化的 worker 进程隔离（当前为子进程）。
- Windows UI Automation 适配。
- 工作流循环节点与可恢复的人工任务（当前人工节点阻塞进程内运行）。
- 企微交互卡片按钮。
- 第三方工具插件 API。
