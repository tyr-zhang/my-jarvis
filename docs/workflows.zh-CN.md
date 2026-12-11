# 工作流

[English](workflows.md) · **简体中文**

工作流是由小型流程引擎执行的节点有向图。它是我的贾维斯（my-jarvis）里唯一的可执行编排原语；技能教 *怎么做*，工作流决定 *跑什么、什么顺序、哪里必须由人拍板*。

![工作流画布](images/workflow-canvas.png)

## 存放位置

```
~/.my-jarvis/workflows/<id>/manifest.yaml
```

`<id>` 为 slug（`^[a-z0-9][a-z0-9_-]{2,63}$`）。旧的单命令 manifest 与 v2 的 `steps:` 定义会在读取时自动转换为节点图，老文件照常可用。

## 定义

```yaml
id: daily-inspection
version: 3
description: 磁盘巡检，超阈值需人工确认            # 用于对话命中
trigger_examples: ["检查磁盘", "看看磁盘空间"]
status: active                                     # candidate | active | disabled
on_failure: abort                                  # abort | continue | notify
timeout: 1800
on: {schedule: "0 8 * * *", entrance: "web"}       # 可选触发器
params:
  top: {type: integer, default: 5, description: 显示几行}
start: start                                       # 入口节点
nodes: [...]
```

每次保存都会校验：

- 恰好一个 `start` 节点，至少一个 `end` 节点；
- 每个任务节点都有 `next`（或显式指向 `end`）；
- 网关的出边指向存在的节点，节点 id 唯一；
- `parallel` 至少 2 个分支起点且有 `join`；
- 每条排他转移含 `when` 或 `default`；
- `on_failure ∈ {abort, continue, notify}`；`on.schedule` 为合法 cron。

## 节点参考

每个节点需要唯一 `id`（字母开头，可含字母、数字、`_`、`-`）。

### `start` / `end`

```yaml
{id: start, type: start, next: first-node}
{id: end, type: end}
```

### `script` — 执行命令

```yaml
{id: check, type: script, next: gw,
 script:
   kind: shell            # shell | applescript | jxa | browser | playwright | entry
   text: "df -h / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'"
   risk: readonly         # readonly | write | destructive
   timeout: 120}
```

- **输出**：`stdout`（去首尾空白，取末 2000 字符）→ `{{steps.check.output}}`。
- **演练**：仅当 `risk: readonly` 时真正执行，其余跳过并标记。
- `kind: entry` 运行工作流目录中的旧式入口文件，参数经 `JARVIS_PARAMS` 传入。

### `llm` — 模型调用

```yaml
{id: summarize, type: llm, next: end,
 prompt: "用一句话总结：磁盘已用 {{steps.check.output}}%",
 output: summary}        # 可选，具名输出
```

- agent **带正常工具上下文**运行，可以调用工具（每次调用都过权限判定并留审计）。
- **输出**：agent 最终回答 → `{{steps.summarize.output}}`；设置了 `output` 时另有 `{{steps.summarize.summary}}`。

### `skill` — 套用技能方法论

```yaml
{id: report, type: skill, skill: weekly-report,
 task: "写本周周报", next: end}
```

引擎加载 `SKILL.md`，把"按此方法论执行，任务是：<task>"交给 agent。技能不存在或未启用则节点失败。

### `shortcut` — 执行一条快捷指令

```yaml
{id: check, type: shortcut, shortcut: disk-usage,
 params: {path: "{{params.target}}"}, output: usage, next: gate}
```

按 id 执行一条[快捷指令](shortcuts.zh-CN.md)。参数值可引用 `{{params.x}}` 与
`{{steps.<id>.output}}`。指令不存在或已禁用时该节点失败。

与 `script` 不同，本节点按快捷指令**自身的风险等级**过权限引擎，因此流程中途仍可能
弹确认。

### `connector` — 调连接器工具

```yaml
{id: fetch, type: connector, connector: jira, tool: search_issues,
 arguments: {jql: "assignee = currentUser()"}, output: issues, next: end}
```

调用一个在线[连接器](connectors.zh-CN.md)（MCP server）的某个工具。工具的文本输出
成为该节点的输出。参数值可引用 `{{params.x}}` 与 `{{steps.<id>.output}}`。

每次调用都单独判定（归 `network` 类别，默认 `confirm`），并以
`mcp:<连接器>/<工具>` 记入审计——对整条流程的一次性批准不覆盖对外副作用。
连接器离线时该节点带原因失败。

### `human` — 人工确认关卡

```yaml
{id: gate, type: human, summary: "磁盘 92%，清理下载目录？", timeout_min: 10, next: clean}
```

走统一确认队列。无人可批准（定时/无头运行）时超时 → 节点失败 → 按 `on_failure` 处理。批准则继续，批准动作留审计。

### `exclusive` — 排他分支

```yaml
{id: gw, type: exclusive, transitions:
  [{when: "{{steps.check.output}} > 85", to: gate},
   {when: "{{params.mode}} == \"force\"", to: gate},
   {default: true, to: end}]}
```

转移**按顺序**求值，第一个为真的 `when` 胜出，`default` 兜底。若都不匹配且没有 default，运行在网关处正常结束（不报错）。

### `parallel` — 并发与汇合

```yaml
{id: fork, type: parallel, branches: [a, b], join: merge}
{id: a, type: script, script: {...}, next: merge}
{id: b, type: script, script: {...}, next: merge}
{id: merge, type: end}
```

分支并发启动，各自沿链条走到 `join` 节点；全部完成后继续。

## 变量

| 变量 | 值 |
|------|----|
| `{{params.x}}` | 全局参数（已应用默认值） |
| `{{env.x}}` | `params.x` 的别名 |
| `{{steps.<id>.output}}` | script → **stdout**；`llm` / `skill` → 最终回答；`human` → 无 |
| `{{steps.<id>.<name>}}` | `llm` / `skill` 节点的具名输出（`output: name`） |

模板在**执行前**渲染进脚本文本或提示词。单个值上限 2000 字符。

## 条件

条件表达式刻意做得很小——个人自动化不需要完整表达式语言。

1. 先**渲染**：`{{params.n}} > 10` → `50 > 10`。
2. 以最先出现的运算符切分。运算符匹配顺序为 `<=`、`>=`、`==`、`!=`、`<`、`>`（长运算符优先，避免把 `<=` 读成 `<`）。
3. 两侧引号被去除（`"force"` → `force`）。
4. 若**两侧都能解析为数字**，六个运算符都做数值比较。
5. 否则只支持 `==` / `!=`（字符串相等）；`<` `>` `<=` `>=` 返回假。
6. **没有运算符**时按真值判断：`""`、`false`、`0`、`no`、`null`、`none`（不区分大小写）为假，其余为真。适合判断"这个节点有输出吗"。

坑：

- `95%`、`1,024`、`95 %` 都**不是**数字——数值比较会落到 `default`。脚本请只输出裸数字。
- 没有匹配分支且没有 `default` 的网关会静默结束。永远保留一个 default 分支。

## 失败策略与演练

| `on_failure` | 效果 |
|---|---|
| `abort` | 在失败节点停止（默认） |
| `continue` | 继续执行；运行状态记为 `completed_with_errors` |
| `notify` | 中止，并把失败摘要推送到入口 |

**演练**只执行 `readonly` 的脚本与快捷指令节点；`llm`、`skill`、`connector`、`human` 与写入/破坏性脚本跳过并标记为 skipped。启用前用它验证连线与只读步骤。

只有 `active` 的工作流才能真实执行。

运行中命中需要批准的闸门——`human` 节点，或被判为 `confirm` 的 `shortcut` /
`connector` 节点——时，运行面板会就地轮询确认队列，把**批准 / 拒绝按钮**直接
渲染在输出区。批准则继续跑；置之不理则确认超时、该节点失败。

## 运行与历史

- 对话中：启用的工作流列在系统提示词里，匹配时调度中心把 `workflow_id` 与
  `params_json` 交给工作流执行 agent，由它调用 `run_script`。
- 控制台：**运行** → 演练或完整执行。
- 定时：`on.schedule`，或 `kind: workflow` 的定时任务。

每次运行写入 `workflow_runs`：

```json
{"run_id": "98ffa092a434", "workflow_id": "daily-inspection", "status": "succeeded",
 "mode": "full", "trigger": "manual", "steps": [
   {"id": "check", "type": "script", "status": "ok", "output": "exit=0 (13ms)…"},
   {"id": "gw", "type": "exclusive", "status": "ok", "output": "→ gate"}]}
```

可在 **工作流 → 历史** 查看，或 `GET /api/workflows/{id}/runs`。

## 导出与导入

页头的 **导出 / 导入** 用于备份与换机迁移，与快捷指令同一套交互：

- **导出**：抽屉里勾选流程（全选 = 全量），下载
  `my-jarvis-workflows-<日期>.json`。每条 = 规整后的完整 manifest——节点图、
  节点里内联的脚本、`on.schedule` 触发器、状态；旧 `steps[]` 格式在导出前
  已自动转为等价节点图。
- **导入**：选文件（校验 `format: jarvis-workflows` 标记）→ 预览每条是
  **新建** 还是 **已存在** → 选同名策略（跳过 / 覆盖）。逐条校验，
  个别失败（如 id 与技能冲突、cron 非法）单独列出原因，不阻断其余。

导入一律写入用户目录。含 `on.schedule` 的 active 流程导入后由触发器同步
**立即挂上定时**——迁移定时巡检类流程时留意目标机的执行入口。API 层面是
`POST /api/workflows/export` 与 `POST /api/workflows/import`（见 [api.md](api.md)）。

## 在画布上编辑

| 操作 | 方式 |
|------|------|
| 加节点 | 工具栏按钮（脚本 / LLM / 技能 / 快捷指令 / 连接器 / 人工 / 排他 / 并行 / 结束） |
| 移动 | 拖拽节点 |
| 连线 | 从节点右侧圆点拖到目标节点 |
| 改字段 | 选中节点 → 右侧属性面板 |
| 删除 | 选中节点或连线按 `Delete`（或面板按钮） |
| 平移/缩放 | 空白处拖拽平移，滚轮以光标为中心缩放 |

新节点会自动接线（从当前选中节点出、接向 `end`）；保存时若 `start` 未连线，自动连到第一个游离节点。节点坐标保存在 manifest 的 `pos` 中，布局稳定；缺坐标的图按 BFS 自动排版。

更想用说的？**新建 → 自然语言**会让模型生成节点图 JSON（注入你真实的技能名），服务端校验后直接在画布上打开草稿。启用前不会执行任何东西。

## 示例

### 每日报告

```yaml
nodes:
  - {id: start, type: start, next: collect}
  - {id: collect, type: llm, prompt: "收集本仓库昨天的 git 提交", output: commits, next: write}
  - {id: write, type: skill, skill: weekly-report, task: "根据以下内容写日报：{{steps.collect.commits}}", next: gate}
  - {id: gate, type: human, summary: "发送这份报告？", next: send}
  - {id: send, type: script, script: {kind: shell, text: "echo '{{steps.write.output}}' > ~/report.md", risk: write}, next: end}
  - {id: end, type: end}
on_failure: notify
```

### 带闸门的清理

```yaml
nodes:
  - {id: start, type: start, next: check}
  - {id: check, type: script, script: {kind: shell, risk: readonly,
      text: "df / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'"}, next: gw}
  - {id: gw, type: exclusive, transitions: [{when: "{{steps.check.output}} > 85", to: clean}, {default: true, to: end}]}
  - {id: clean, type: script, script: {kind: shell, risk: write,
      text: "find ~/Downloads -type f -mtime +30 -delete"}, next: end}
  - {id: end, type: end}
```

## CLI

```bash
jarvis workflows list
jarvis runs <workflow-id>
jarvis scripts promote <id>     # 启用 / 恢复（沿用旧命令名）
jarvis scripts disable <id>
```
