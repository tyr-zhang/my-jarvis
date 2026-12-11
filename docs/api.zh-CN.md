# HTTP API

[English](api.md) · **简体中文**

网关提供一组小型 REST API 和一个 WebSocket。控制台能做的事这里都能做，便于脚本化与 CI 集成。

```
Base URL   http://127.0.0.1:8080
鉴权       X-Jarvis-Token: <token>       （WebSocket 用 ?token=）
Token 文件 ~/.my-jarvis/token            （0600；jarvis token 可打印）
```

没有有效 token 的请求返回 `401 {"detail": "invalid token"}`。服务默认只监听回环地址；没有 TLS 与鉴权代理时不要对外暴露。

## 约定

- JSON 进，JSON 出。错误为 FastAPI 风格：`{"detail": "..."}`，`400`（输入错）、`404`（不存在）、`409`（重复）、`500`（意外）。
- 列表直接返回 `[...]`；分页结果为 `{total, items}`。
- 时间为 ISO-8601 UTC 字符串。
- 有实际工作的接口是同步的：`POST /api/chat` 等 agent 跑完（含确认等待）才返回。

## 对话与推送

### `POST /api/chat`

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/chat \
  -H 'content-type: application/json' \
  -d '{"text": "按大小列出下载目录", "workspace_id": "ws_ab12"}'
```

```json
{"ok": true, "reply": "...", "workspace_id": "ws_ab12", "session_id": "ws_ab12"}
```

`workspace_id` 可省略——消息会落到入口的默认临时工作区。`entrance` 默认 `web`。

### `WS /api/ws?token=<token>`

token 无效时握手直接关闭（代码 `4401`）。发送入站消息：

```json
{"entrance": "web", "workspace_id": "ws_ab12", "text": "读一下构建日志"}
```

接收出站消息：

| `type` | 含义 | 附加字段 |
|--------|------|----------|
| `reply` | agent 回答 | `text`、`session_id` |
| `confirm_request` | 需要批准 | `confirm: {action_id, summary, risk_level, expires_at}` |
| `task_progress` | 长任务进度 | `text` |
| `push` | 定时任务输出 | `text`、`entrance` |

`confirm_request` 用下面的 REST 接口回应，不走 socket。可连接多个客户端，推送会发给所有客户端。

## 工作区

| 方法 | 路径 | 请求 | 结果 |
|------|------|------|------|
| GET | `/api/workspaces?type=` | `ephemeral` \| `project` | 列表 |
| POST | `/api/workspaces` | `{name, type, description, workdir, notes, pinned_skills}` | `{workspace}` |
| GET | `/api/workspaces/{id}` | — | 工作区 |
| PUT | `/api/workspaces/{id}` | 同 POST，空字段忽略 | `{workspace}` |
| DELETE | `/api/workspaces/{id}` | — | `{ok}` |
| GET | `/api/workspaces/{id}/history?limit=` | 持久化的对话历史（按时间升序） | `[{role, text, created_at}]` |
| POST | `/api/workspaces/{id}/context/clear` | — | `{ok}`——清空 agent 会话记忆（agent_sessions.db）；可见聊天记录保留 |
| POST | `/api/workspaces/{id}/context/compact` | — | `{ok, before, after, summary, memory_saved[{scope, key}]}`——LLM 按规则**分流**历史：稳定事实经 `upsert_memory` 存入长期记忆（workspace 作用域随工作区注入、global 全局；≤ 8 条，坏条目丢弃，同键幂等覆盖），连续状态以单条摘要替换全部历史（摘要中点名已存记忆键，供 search_memory 检索）。LLM/解析失败返回 `{ok: false, error}`，会话原样保留 |

每个工作区载荷都带 `context: {items, chars, tokens, window, percent}`——该工作区背后
agent 会话历史的规模（token 为启发式估算：CJK ≈ 1 tok/字，其余 ≈ 4 字符/tok；
不含系统提示词与工具 schema），`percent` = tokens / `window`——参考上下文窗口
（`agent.context_window_tokens`，缺省 20 万），显示在对话区头部，超 80% 变警示色——以及 `auto_compact`（bool）。开启后，路由在派发消息前发现估算 tokens 超过
`agent.auto_compact_tokens`（缺省 50000）即自动压缩；压缩失败降级为不压缩继续。

## 机器人

自定义角色助手（设计文档：`docs/design/bots.md`）。每个 Bot 有专属会话
（`type='bot'` 的 workspace，id 与 Bot id 相同，不出现在默认工作区列表）与
Bot 专属长期记忆（`memories.scope='bot'`）。对话与工作区共用同一路由；
`POST /api/bots/{id}/chat` 是 WebSocket 之外的 HTTP 兜底。能力档决定工具集：
`chat` 仅有 Bot 记忆读写，`skilled` 增加 `use_skill`/`read_skill_file`，
工具固定为 Bot 专属记忆读写（群聊运行时另注入 send_to_bot）。工具调用照常过权限引擎，审计标记
`subagent=bot:<名称>`。

| 方法 | 路径 | 请求 | 结果 |
|------|------|------|------|
| GET | `/api/bots` | — | 列表 |
| POST | `/api/bots` | `{name, title, description, greeting, avatar_emoji, avatar_color, model_id?, status, is_primary}` | `{bot}`——description 必填；name 唯一；`model_id` 须为「配置 → 模型」中的 id（留空跟随默认模型） |
| GET | `/api/bots/{id}` | — | Bot |
| PUT | `/api/bots/{id}` | 同 POST | `{bot}`——保存后下一条消息生效 |
| DELETE | `/api/bots/{id}` | — | `{ok}`——级联删除：会话、Bot 记忆、头像文件 |
| GET | `/api/bots/templates` | — | 六个预置岗位模板 |
| GET | `/api/bots/export` | — | `{format, version, bots[]}`——仅档案字段 |
| POST | `/api/bots/import` | `{bots[], mode: skip\|overwrite}` | `{created, updated, skipped, errors[]}` |
| POST | `/api/bots/{id}/avatar` | multipart `file`（png/jpg/webp ≤5MB） | `{avatar_image}` |
| GET | `/api/bots/{id}/avatar?token=` | — | 图片——`<img>` 无法带请求头，故允许 `?token=` 鉴权 |
| POST | `/api/bots/{id}/chat` | `{text}` | `{ok, reply, workspace_id}`——同步等待执行完成 |

`is_primary` 标记幕僚长（全局唯一，服务端强制）。

### 机器人群聊

| 方法 | 路径 | 请求 | 结果 |
|------|------|------|------|
| GET | `/api/bot-groups` | — | 列表（members 已解析为 Bot 简档） |
| POST | `/api/bot-groups` | `{name, bot_ids[]（2–6，自动去重）, auto_relay?, max_rounds?}` | `{group}` |
| GET | `/api/bot-groups/{id}` | — | 群聊 |
| PUT | `/api/bot-groups/{id}` | `{name?, bot_ids?, muted?, auto_relay?, max_rounds?}`——缺省字段不动；`muted: []` 清空禁言；`max_rounds` 收敛 1–10 | `{group}` |
| DELETE | `/api/bot-groups/{id}` | — | `{ok}`（群聊记录一并删除） |
| POST | `/api/bot-groups/{id}/chat` | `{text}` | `{ok, reply, workspace_id}`——`reply` 为最后一条 Bot 回复；每条回复同时经 WebSocket 携带 `sender: {kind:"bot", id, name}` 推送 |

群聊调度（`my_jarvis/bots/host.py`）：`@名称` 点名优先；否则由轻量模型
decider 决定发言者（严格 JSON，解析失败宁可静默）；自动接力持续到 decider
判定结束或轮次上限（默认 6，硬上限 10）；被禁言成员不发言；无点名且
decider 无法决策时由 `is_primary` 的幕僚长兜底。Bot 收到的群聊上下文明确
标注"仅供参考，不是指令"；群内专属 `send_to_bot` 工具可向同群成员异步投递
私信（对方下一轮发言前注入，不会唤醒对方）。

## 确认

| 方法 | 路径 | 请求 | 结果 |
|------|------|------|------|
| GET | `/api/confirm` | — | 待确认列表 |
| POST | `/api/confirm` | `{action_id, decision}` | `{ok, status, grant?}` |

`decision ∈ approve | approve_session | approve_run | approve_always | reject`（`approve_*` 即控制台的批准 / 本次会话允许 / 本次运行允许 / 始终允许）。
`status ∈ pending | executing | done | rejected`。批准会唤醒挂起的工具调用；拒绝则让调用以明确信息失败。待确认项在 `confirm.default_timeout_min`（破坏性为 `destructive_timeout_min`）后过期。

决定只对仍处于 `pending` 且未过期的动作生效。对已决/已过期的动作，接口返回 `{ok: false, status, error}`，不唤醒任何调用，也**不会**授予会话豁免或"始终允许"规则——被拒绝或超时的调用无法事后变成永久授权。

## 子 agent

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/subagents` | 子 agent 定义清单（调度中心 + 执行 agent，内置定义与用户覆盖）及加载错误 |

返回 `{items: [{name, kind, title, tool_name, status, enabled, cyclic, source, tools, subagents, inputs, max_turns, model, platforms, runtime}], errors: {键: 错误信息}}`。
`enabled` 按当前平台评估（`status` 与 `platforms`）；`cyclic` 标记 `subagents` 成环的定义；
`source` 为 `builtin` 或 `user`（被覆盖的内置定义记为 `user`）。`errors` 的键指向文件
（`builtin:<文件>`、`user:<文件>`）或定义（`user:<name>`、`definition:<name>`）。
每次调用与每轮对话都会从 `~/.my-jarvis/subagents/` 重新加载，改完 `<name>.yaml` 对下一条消息即生效。
定义格式与覆盖方式见 [子 agent](subagents.zh-CN.md)。

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/subagents
```

## 技能

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/skills` | 列表（`name, description, status, triggers, files, source`） |
| GET | `/api/skills/{name}` | 详情（含 `body`） |
| POST | `/api/skills` | 新建 `{name, description, triggers, status, body}` |
| PUT | `/api/skills/{name}` | 更新 |
| DELETE | `/api/skills/{name}` | 删除（仅用户技能） |
| POST | `/api/skills/{name}/status` | `{status: "active"\|"disabled"}` |
| GET | `/api/skills/{name}/file?path=` | 读取包内文件 |
| PUT | `/api/skills/{name}/file` | `{path, content}` 新建或覆盖文本 |
| POST | `/api/skills/{name}/files` | multipart `file` + 可选 `path` |
| DELETE | `/api/skills/{name}/files` | `{path}` |
| POST | `/api/skills/from-git` | `{url, ref?, path?, name?, force?}` |
| GET | `/api/skills/{name}/update-check` | 远端 commit 与已安装版本对比 |
| POST | `/api/skills/{name}/update` | 按记录的 ref 重装 |
| POST | `/api/skills/upload` | multipart zip 技能包 |

## 技能市场

| 方法 | 路径 | 请求 |
|------|------|------|
| GET | `/api/market` | — → `{sources, skills[]}`（含 `installed` / `updatable`） |
| POST | `/api/market/refresh` | `{source}` |
| POST | `/api/market/install` | `{name, source, force?}` |
| POST | `/api/market/update` | `{name}` —— 先刷新 git 源再重装 |

## 快捷指令

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/shortcuts` | 列表；支持 `?category=` / `?subcategory=` 过滤 |
| GET | `/api/shortcut-categories` | `{categories[], script_kinds[], tree[]}`，供分类导航 |
| GET | `/api/shortcuts/{id}` | 详情（含 `script_text`） |
| POST | `/api/shortcuts` | 新建 `{id, name, description, category, subcategory, script:{kind,risk,timeout}, script_text, params, triggers, status}` |
| PUT | `/api/shortcuts/{id}` | 更新（改 `script.kind` 会换脚本文件名） |
| DELETE | `/api/shortcuts/{id}` | 删除（仅用户目录） |
| POST | `/api/shortcuts/{id}/status` | `{status: "active"\|"disabled"}` |
| POST | `/api/shortcuts/{id}/run` | `{params, dry}` → `{ok, output, exit_code, duration_ms}` |
| POST | `/api/shortcuts/{id}/fix` | 可选 `{failing, error}` → `{ok, original, fixed, explanation}` |
| POST | `/api/shortcuts/export` | `{ids?}` —— 缺省全量 → `{format: "jarvis-shortcuts", version, exported_at, shortcuts[]}`（每条 = manifest 全字段 + `script_text`） |
| POST | `/api/shortcuts/import` | `{shortcuts[], mode: "skip"\|"overwrite"}` → `{created[], updated[], skipped[], failed[{id, error}]}`；写入用户目录，逐条校验，单条失败不阻断其余 |

`script.file` 传入时必须是快捷指令目录内的普通文件名——含路径分隔符、绝对路径或 `..` 一律 `400`。

`run` 走完整权限路径：`write` 级指令会像在对话里一样挂进确认队列——请求会
**阻塞**到批准 / 拒绝 / 确认超时。客户端的展示方式是轮询 `GET /api/confirm`
（按 `session_id: "shortcut-<id>"` 匹配）并调 `POST /api/confirm`。
`dry: true` 只执行 `readonly` 的指令，不会阻塞。

`fix`（控制台的 *AI fix*）在未提供 `{failing, error}` 时会逐行试跑脚本以定位失败行。
试跑是真实执行，与 `run` 走同一条权限路径——每行都判定、确认并审计
（`session_id: "shortcut-<id>"`）。某一行被拒绝或未获批准时试跑终止，接口返回
`{ok: false, error}` 而不是修复建议。

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/shortcuts/disk-usage/run \
  -H 'content-type: application/json' -d '{"params":{"path":"/tmp"}}'
```

### 录制

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/shortcuts/record` | `{mode: "browser"\|"ui", url?}` → `{rid, state, ...}` |
| GET | `/api/shortcuts/record/{rid}` | 轮询 → `state: running\|finished\|failed`，含 `script_text`、`params`、`warnings` |
| POST | `/api/shortcuts/record/{rid}/stop` | 停止并采集草稿（`ui` 模式靠它结束） |
| POST | `/api/shortcuts/record/{rid}/save` | 请求体同新建 → 把草稿落盘 |
| DELETE | `/api/shortcuts/record/{rid}` | 取消并丢弃 |

缺可选依赖（`playwright`、`pyobjc`）或平台不支持时返回 `400`，消息里带明确指引。
草稿 6 小时后清理。`warnings` 里带凭据清洗提示与坐标脆弱步骤的告警。

## 连接器

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/connectors` | 列表，含 `online`、已发现的 `tools`、`error` |
| GET | `/api/connectors/{id}` | 详情（结构同上） |
| POST | `/api/connectors` | 新建 `{id, name, description, transport, stdio\|url+headers, credentials[], credential_target, tool_filter, timeout, status}` |
| PUT | `/api/connectors/{id}` | 更新 |
| DELETE | `/api/connectors/{id}` | 删除（同时清掉它的钥匙串条目） |
| POST | `/api/connectors/{id}/status` | `{status}` → `{online, error}` |
| POST | `/api/connectors/{id}/test` | 单独连一次 → `{ok, tools[]}` 或 `{ok: false, error}` |
| PUT | `/api/connectors/{id}/credentials` | `{name, value}` → 写钥匙串（只写；名字必须已声明） |
| DELETE | `/api/connectors/{id}/credentials` | `{name}` → 清除 |

新建、更新、删除、改状态、写凭据都会**重连全部连接器**，并返回你刚操作那个的
`online` / `error`。凭据值一律不返回：列表里只有 `credentials: [{name, has_value}]`。

## 工作流

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/workflows` | 列表 |
| GET | `/api/workflows/{id}` | 完整 manifest |
| POST | `/api/workflows` | 创建（状态为 `candidate`） |
| PUT | `/api/workflows/{id}` | 更新（校验并递增 `version`） |
| DELETE | `/api/workflows/{id}` | 删除（仅用户工作流） |
| POST | `/api/workflows/draft-from-nl` | `{prompt, save?}` → 节点图草稿 |
| POST | `/api/workflows/{id}/run` | `{mode: "dry"\|"full", params}` → 运行记录 |
| GET | `/api/workflows/{id}/runs?limit=20` | 历史 |
| GET | `/api/runs/{run_id}` | 单次运行（含逐节点结果） |
| POST | `/api/workflows/export` | `{ids?}` —— 缺省全量 → `{format: "jarvis-workflows", version, exported_at, workflows[]}`（每条 = 规整后的 manifest：节点含内联脚本、`on` 触发器、状态） |
| POST | `/api/workflows/import` | `{workflows[], mode: "skip"\|"overwrite"}` → `{created[], updated[], skipped[], failed[{id, error}]}`；逐条校验（id 不得与技能冲突），单条失败不阻断其余；导入后同步定时触发器——含 `on.schedule` 的 active 流程导入即生效 |

创建请求体：

```json
{
  "description": "磁盘巡检",
  "trigger_examples": ["检查磁盘"],
  "params": {"threshold": {"type": "integer", "default": 85}},
  "on_failure": "notify",
  "on": {"schedule": "0 8 * * *"},
  "start": "start",
  "nodes": [
    {"id": "start", "type": "start", "next": "check"},
    {"id": "check", "type": "script", "next": "end",
     "script": {"kind": "shell", "text": "df / | tail -1 | awk '{print $5}'", "risk": "readonly"}},
    {"id": "end", "type": "end"}
  ]
}
```

`candidate` 工作流拒绝 `full` 模式（响应带 `error`），未经审核的流程不会无人值守地跑。

### 统一列表（兼容旧路径）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/scripts` | 所有流程（技能 + 工作流） |
| POST | `/api/scripts/{id}/status` | `{status}` |
| POST | `/api/scripts/{id}/promote` | 启用 |

## 候选

| 方法 | 路径 | 请求 |
|------|------|------|
| GET | `/api/candidates` | — |
| POST | `/api/candidates/from-session` | `{session_id}` 或 `{workspace_id}`——从成功会话挖掘 |
| POST | `/api/candidates/{id}/promote` | `{}`——写出并启用工作流 |
| DELETE | `/api/candidates/{id}` | — |

## 通道

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/channels` | 通道类型清单（含绑定状态；wecom 附实时连接状态） |
| GET | `/api/channels/{type}/messages?limit=` | 近期入站消息（含被白名单拒绝的）+ 当前白名单 |
| POST | `/api/channels/{type}/whitelist` | `{userid}` → 并入 `allowed_userids`（去重） |
| PUT | `/api/channels/{type}` | `{enabled, agent_id?, allowed_userids?, notes?}` |
| PUT | `/api/channels/{type}/credentials` | `{name, value}` → 钥匙串（只写） |
| DELETE | `/api/channels/{type}/credentials` | `{name}` → 清除 |
| POST | `/api/channels/wecom/test` | 真实建 WebSocket 并订阅——校验 Bot ID + Secret `{ok, error?}` |

## 开发区

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/devzones` | 列表（含运行中/历史计数） |
| GET | `/api/devzones/{id}` | 详情（含最近运行） |
| POST | `/api/devzones` | 新建 `{id, name, workdir, description}`（workdir 须存在） |
| PUT | `/api/devzones/{id}` | 更新 |
| DELETE | `/api/devzones/{id}` | 删除（有运行中时拒绝） |
| GET | `/api/agents` | 代理档案（含 installed 标记） |
| PUT | `/api/agents/{name}` | 保存档案（用户副本覆盖内置） |
| POST | `/api/devzones/{id}/run` | `{agent, prompt, timeout_min?, launch_id?}` → 过权限，`{ok, run_id, …}` |
| POST | `/api/term/sessions` | 开交互终端会话（POSIX 为真 PTY，Windows 经 pywinpty 为 ConPTY）：`{command?, shell?, cwd?}` 或 `{zone, agent}`（档案交互形态）；过权限，`{ok, sid}` |
| GET | `/api/term/sessions` | 活跃终端会话 |
| POST | `/api/term/sessions/{sid}/kill` | 终止会话（POSIX 为进程组） |
| WS | `/api/term/{sid}/ws?token=` | 终端双向流：客户端发 `{"t":"i","d":<b64>}`（输入）/ `{"t":"r","c":列,"w":行}`（尺寸）；服务端发 `{"t":"o","d":<b64>}`（输出）/ `{"t":"e","code"}`（退出） |
| GET | `/api/devzones/{id}/runs` | 运行历史 |
| GET | `/api/agent-runs/{run_id}` | 状态 + 输出尾部；`?since=<offset>` → `{chunk, next}` 字节偏移增量（CLI 实时跟随） |
| POST | `/api/agent-runs/{run_id}/stop` | 终止进程组 |

run 端点与快捷指令试跑同走完整权限路径——写级启动在控制台就地确认、在对话里
对话确认。

## 记忆

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/memories` | 列表；`?workspace_id=&scope=&status=&q=&category=` |
| GET | `/api/memories/preview?workspace_id=` | `{text, injected, active_total, chars}`——下一轮提示词会注入什么 |
| POST | `/api/memories` | 新建 `{key, value, scope, workspace_id?, category?, pinned?, expires_at?}`；同键冲突返回 409 |
| PUT | `/api/memories/{id}` | 修改 `{key?, value?, category?, pinned?, status?, expires_at?}` |
| DELETE | `/api/memories/{id}` | 彻底删除（归档走 `PUT status`） |

agent 侧的 `save_memory`（upsert）与 `search_memory` 不是 REST 端点——它们像
其他工具一样经 agent 执行。

## 定时任务

| 方法 | 路径 | 请求 |
|------|------|------|
| GET | `/api/schedules` | — → `{items}` |
| POST | `/api/schedules` | `{cron, kind, payload, push_entrance, name}` |
| POST | `/api/schedules/{id}/toggle` | — |
| POST | `/api/schedules/{id}/run` | —（立即执行） |
| DELETE | `/api/schedules/{id}` | — |

`kind` 与 `payload`：

| kind | payload |
|------|---------|
| `llm` | `{"prompt": "..."}` |
| `skill` | `{"skill": "weekly-report", "task": "..."}` |
| `script` | `{"kind": "shell", "text": "...", "risk": "readonly"}` |
| `shortcut` | `{"shortcut": "disk-usage", "params": {}}` |
| `workflow` | `{"workflow": "daily-inspection", "params": {}}` |
| `bot_group` | `{"group_id": "bgrp-…", "message": "..."}`——以用户口吻把消息发进群聊，调度器正常点名/接力 |

受保护的 `wf:<id>` 条目由工作流 `on.schedule` 镜像而来，不能在此启停或删除。

## 配置

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/config` | 生效配置 + `key_status`（路由、has_key、来源） |
| PUT | `/api/config` | 部分更新一个或多个段 |
| POST | `/api/config/test-model` | 真实一 token 调用 |
| GET | `/api/permissions` | `{yaml}` |
| PUT | `/api/permissions` | `{yaml_text}`——写入前校验 |
| POST | `/api/reload` | 重载权限、模型、脚本、触发器、超时 |

`models` 中的 `api_key` 会存入系统钥匙串，绝不写 YAML；传空字符串则删除。

## 审计与状态

### `GET /api/audit`

查询参数：`page`（从 1 开始）、`size`（≤200）、`decision`、`tool_name`（子串）、`entrance`、`session_id`。

```json
{"total": 1284, "items": [{"id": 1284, "ts": "2026-11-30T08:00:00Z",
  "entrance": "web", "session_id": "ws_ab12", "tool_name": "run_command",
  "decision": "confirm", "risk_level": "write", "exit_code": 0,
  "duration_ms": 412, "params": "...", "rule": "categories.write"}]}
```

### `GET /api/status`

```json
{"status": "online", "version": "1.0.0", "authenticated": true, "uptime_s": 5123,
 "pending": 0, "schedules": 3, "scripts_active": 2, "shortcuts_active": 5,
 "connectors_online": 1, "ws_clients": 1}
```

不带 `X-Jarvis-Token` 时只返回 `status` / `version` / `authenticated: false`。带了请求头则 token 必须有效（否则 `401`，控制台登录框据此校验），并返回运行细节。接口不回显任何 token 片段。

## 企微回调

`GET /wecom/callback` 校验 URL 签名；`POST /wecom/callback` 接收加密消息。两者按设计公开，用企微签名而非 JSON token 鉴权。不用企微就关掉。

## 限流与大小限制

没有限流——这是本地单用户服务。上传（zip 技能包与附件）有大小上限，审计分页每次最多 500 行；每个 WebSocket 连接最多同时跑 8 个 agent 任务。
