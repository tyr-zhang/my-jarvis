# 核心概念

[English](concepts.md) · **简体中文**

六个对象解释了我的贾维斯（my-jarvis）的全部行为：

| | 回答的问题 | 存放位置 |
|---|---|---|
| **工作区** | 我在哪里干活？ | SQLite（`workspaces`） |
| **技能** | 这类事该怎么做？ | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **快捷指令** | 把这一件事做了（一个存好的脚本）。 | `~/.my-jarvis/shortcuts/<id>/` |
| **连接器** | 接到哪个外部系统？ | `~/.my-jarvis/connectors/<id>.yaml` |
| **工作流** | 跑什么、什么顺序、哪里要人确认？ | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **定时任务** | 什么时候跑？ | SQLite（`schedules`） |

快捷指令与连接器是同一件事的两层：连接器是管道（凭据、登录态、传输方式），
快捷指令是你起名并唤起的那个东西。快捷指令可以调连接器的工具，反之不行。

---

## 工作区

工作区是带独立记忆的会话容器。agent 的对话上下文以工作区 id 为键，不同工作区互不干扰；
你看到的对话记录（用户消息 + jarvis 回复）按工作区持久化在 `chat_msgs` 表，
重开页面自动回放最近 200 条（每工作区最多保留 500 条，随工作区删除/清理一并清除）。

两种类型：

| 类型 | 用途 | 行为 |
|------|------|------|
| **临时会话**（ephemeral） | 快速提问、一次性任务 | 空闲超过 30 天自动清理 |
| **项目**（project） | 持续进行的仓库/专项工作 | 永不自动删除；注入额外上下文 |

项目会在**每一轮**把三样东西注入 agent 的系统提示词：

- **工作目录**（workdir）——"文件类操作优先在此目录内进行"
- **项目笔记**（notes）——自由文本：约定、常用命令、背景
- **固定技能**（pinned_skills）——"相关任务先调用 `use_skill`"

每个入口还有默认临时工作区（`tmp-default-web`、`tmp-default-cli`…），保证不带工作区 id 的消息也有归属。

```
POST /api/workspaces {name, type: "project", workdir, notes, pinned_skills}
POST /api/chat       {text, workspace_id}
```

## 技能

技能是 agent 按需查阅的目录：

```
skills/weekly-report/
├── SKILL.md          # frontmatter + markdown 方法论（必需）
├── scripts/collect.sh
└── references/template.md
```

`SKILL.md`：

```markdown
---
name: weekly-report
description: 写周报的方法论——当用户要写周报/日报时使用
triggers:
  - 写周报
  - 帮我写日报
---
# 写周报

1. 收集本周 git log / 备忘录要点。
2. 按「进展 / 风险 / 下周计划」组织。
3. 语气客观、量化成果。

附件：scripts/collect.sh、references/template.md。
```

运转方式：

1. 启用的技能会以（名称 + 描述）列进 agent 系统提示词。
2. 任务匹配时，agent 调用 `use_skill("weekly-report")`。
3. 加载正文后，用普通、受权限管控的工具照做。
4. 附件可经 `read_skill_file(name, path)` 读取。

技能**不可执行**。要求"每次都一模一样地跑"的东西属于工作流。

管理方式：控制台新建、**从 git 仓库安装**（记录 url/ref/commit，`ls-remote` 检测更新，一键重装）、上传 zip 包、浏览器内编辑包内文件、启停、删除。

优先级：用户目录（`~/.my-jarvis/skills`）同名技能覆盖包内内置技能（`skills/`）。

**技能市场**在此之上提供多源：`builtin`、`git`（浅克隆到 `~/.my-jarvis/market/<source>/`）、`local`（本地目录）。默认包含两个公共技能仓库。

## 快捷指令

你存下来并起了名字的一个脚本——那些小事：看一眼磁盘、往便签追一句、
查一个需要登录的网站。

```
~/.my-jarvis/shortcuts/disk-usage/
├── manifest.yaml     # 名字、一级/二级分类、参数、风险等级、状态
└── script.sh         # shell | applescript | jxa | python | playwright
```

- **两级分类。** 一级固定六项（办公 / 文件 / 系统 / 网页 / 开发 / 其他），二级自由填写。
- **带类型的参数。** 文本类插值 `{{params.x}}`；`python` 类经 `JARVIS_PARAMS`
  以 JSON 收参，也支持 `{{params.x}}` 占位（执行前渲染到临时文件，不改写本体）。
- **自带风险等级。** 清单里的 `risk` 就是权限引擎判定的风险，所以 `readonly`
  直接跑，`destructive` 永远要确认。
- **可录制。** 录一次浏览器操作（`playwright codegen`）或你在桌面上的点击与键入
  （macOS / Windows），把生成的脚本存成快捷指令。浏览器录制期间输入的密码，
  在落盘前就被替换成参数占位符。

唤起方式：对话（`run_shortcut`）、控制台、工作流的 `shortcut` 节点、
或 `kind: shortcut` 的定时任务。

参考：[快捷指令](shortcuts.zh-CN.md)。

## 连接器

在 my-jarvis 里注册的一个 MCP server——外部系统的接入点，也是它的凭据与登录态的家。
my-jarvis 作为 MCP 客户端；可用的工具由对方 server 决定。

```yaml
# ~/.my-jarvis/connectors/local-docs.yaml
transport: stdio              # stdio | sse | http
stdio: { command: npx, args: [...] }
credentials: [API_TOKEN]       # 只存名字；值在系统钥匙串里
tool_filter: { allow: [], block: [] }
```

连上的工具会自动提供给 agent，但**每次调用都先过权限引擎**——按 `network` 类别判定，
而随包配置把它设为 `confirm`，即凡是出本机的调用统一确认。信得过某个工具之后，
用一条 `type: mcp` 规则单独放宽。每次调用都以 `mcp:<连接器>/<工具>` 记入审计。

参考：[连接器](connectors.zh-CN.md)。

## 通道

消息平台的绑定——你从哪儿跟 jarvis 说话。连接器的对偶（连接器把数据从外部
系统带进来）：绑定成功的通道成为消息协议层的入口。首个通道：**企业微信智能机器人**
（API 模式 · 长连接，只需 Bot ID + Secret，无需公网回调）。凭据进系统
钥匙串，发送白名单做闸门。个人微信非官方协议刻意不做。

参考：[通道](channels.zh-CN.md)。

## 工作流

工作流是流程定义：节点有向图 + 失败策略。

```yaml
id: daily-inspection
description: 磁盘巡检，超过阈值需要人工确认
on_failure: abort            # abort | continue | notify
on: {schedule: "0 8 * * *"}  # 可选触发器
params:
  top: {type: integer, default: 5}

nodes:
  - {id: start, type: start, next: check}
  - {id: check, type: script, next: gw, script: {kind: shell,
       text: "df -h / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'", risk: readonly}}
  - {id: gw, type: exclusive, transitions:
      [{when: "{{steps.check.output}} > 85", to: gate},
       {default: true, to: end}]}
  - {id: gate, type: human, summary: "磁盘 >85%，清理下载目录？", next: end}
  - {id: end, type: end}
```

生命周期：

```
candidate ──启用──► active ──禁用──► disabled
 （仅可演练）        （可运行/命中/定时）
```

- **candidate（草稿）**：可以演练，不能真实执行。
- **active（启用）**：可运行，对话中可命中，可被定时触发。

每次运行写入 `workflow_runs`：状态、逐节点状态与输出、耗时、触发来源（`manual`、`schedule:<id>`）、所属工作区。

编辑在**画布**上完成：拖拽节点、从节点右侧端口拉线、属性面板改字段；也可以一句话让模型生成草稿。

参考：[工作流](workflows.zh-CN.md)。

## 记忆

两层，都有作用域：

- **对话记忆** —— 按工作区隔离，存 `agent_sessions.db`。这个工作区里说过什么。
- **长期记忆** —— `memories` 表。agent 选择跨会话保留的东西：偏好、路径、约定。
  写入用 `save_memory`（同键更新而非重复新增），检索用 `search_memory`；
  作用域为 `global`（所有工作区生效）或 `workspace`（仅该工作区注入，随工作区删除）。

每轮提示词注入的是**预算内的选择**——置顶优先，其后按更新时间（默认 100 条），
范围为全局 + 当前工作区。控制台 → **记忆** 可查看、检索、编辑、置顶、归档、删除，
并预览下一轮实际会注入哪些。条目可设到期日，到期自动归档。

## 开发区

一个命名的代码目录 + 在其中运行的编码代理历史。代理档案
（`~/.my-jarvis/agents/*.yaml`）是可编辑的命令模板，驱动你已有的编码
CLI——CodeBuddy、Claude Code、Codex、opencode、Cursor Agent。一次运行过
权限引擎（写级、默认确认）、以独立进程组执行、输出直写日志文件、
永不阻塞对话、完成后推送摘要。开发区不是工作区：对话在工作区，代码在开发区。

参考：[开发区](devzones.zh-CN.md)。

## 定时任务

带类型化目标的 cron 条目：

| kind | payload | 效果 |
|------|---------|------|
| `llm` | `{prompt}` | agent 推理，结果推送到选定入口 |
| `skill` | `{skill, task?}` | 载入技能方法论后由 agent 执行 |
| `script` | `{kind, text, risk}` | 过权限引擎执行脚本（审计行记录真实判定；`destructive` 脚本无人值守时因无人批准而失败） |
| `shortcut` | `{shortcut, params?}` | 过权限引擎执行快捷指令（确认窗口 1 分钟——定时任务没人盯着） |
| `workflow` | `{workflow, params?}` | 流程图执行，记录 `trigger=schedule:<id>` |

每条记录保存 `last_run_at` / `last_status`，支持「立即执行」，结果推送到 `web`（控制台）、`cli` 或 `wecom`。

声明了 `on.schedule` 的工作流会以受保护的 `wf:<id>` 条目出现——在定时任务页不能删除或启停，请改工作流本身。

## 候选

把临时工作沉淀为 SOP 的飞轮：

```
成功会话 ──► 候选 ──审核 + 演练──► 启用的工作流
```

两个来源：

- agent 在多步任务成功后调用 `propose_sop`（结构化步骤 + 参数，可参数化的值抽成 `{{params.x}}`）；
- 在对话页点"把本会话固化为工作流"——从审计库挖掘执行成功（`exit_code = 0`）的命令，生成步骤序列。

转正会写出真实的工作流 manifest；单条命令转成单节点工作流。

## 确认与审计

判定为 `confirm` 的调用会以快照形式挂起，通过发起请求的入口征询用户。批准 → 执行 → `done`；拒绝或超时 → `rejected`。与此同时，无论允许、确认还是拒绝，每次工具调用都留下一条审计记录，可在**审计**页按判定、工具、入口、工作区过滤查询。
