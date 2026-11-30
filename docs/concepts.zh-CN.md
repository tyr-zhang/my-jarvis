# 核心概念

[English](concepts.md) · **简体中文**

四个对象解释了我的贾维斯（my-jarvis）的全部行为：

| | 回答的问题 | 存放位置 |
|---|---|---|
| **工作区** | 我在哪里干活？ | SQLite（`workspaces`） |
| **技能** | 这类事该怎么做？ | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **工作流** | 跑什么、什么顺序、哪里要人确认？ | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **定时任务** | 什么时候跑？ | SQLite（`schedules`） |

---

## 工作区

工作区是带独立记忆的会话容器。agent 的对话历史以工作区 id 为键，不同工作区互不干扰。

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

## 定时任务

带类型化目标的 cron 条目：

| kind | payload | 效果 |
|------|---------|------|
| `llm` | `{prompt}` | agent 推理，结果推送到选定入口 |
| `skill` | `{skill, task?}` | 载入技能方法论后由 agent 执行 |
| `script` | `{kind, text, risk}` | 直接子进程，审计记为 `schedule:script` |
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
