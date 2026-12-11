# 配置

[English](configuration.md) · **简体中文**

所有可配置项都在两个 YAML 文件里：

| 文件 | 控制 |
|------|------|
| `~/.my-jarvis/config/jarvis.yaml` | 服务、模型、确认、心跳、企微、技能市场、会话、日志 |
| `~/.my-jarvis/config/permissions.yaml` | agent 可以不问就做什么 |

首次启动时从仓库 `config/` 的模板生成。`JARVIS_HOME` 可迁移整个数据目录。

控制台的**配置**页通过 API 编辑同样的文件。`server.port` 与 `heartbeat` 的改动需要重启网关；其余立即生效（`POST /api/reload` 可强制全量重载）。

## `jarvis.yaml`

```yaml
server:
  host: 127.0.0.1
  port: 8080

models:
  base_url: ""                 # 可选中转；空则用官方端点 / OPENAI_BASE_URL
  api_key_env: OPENAI_API_KEY
  model: "gpt-4.1"             # 所有用途共用一个模型

confirm:
  default_timeout_min: 10
  destructive_timeout_min: 30
  broadcast: false             # 确认请求是否广播到所有入口

heartbeat:
  enabled: false
  cron: "0 8 * * *"
  prompt: "今日简报：日期、桌面与下载目录现状、日志要点"
  entrance: web                # web | cli | wecom

wecom:
  enabled: false
  corp_id_ref: "my-jarvis/wecom/corp_id"
  secret_ref: "my-jarvis/wecom/secret"
  token_ref: "my-jarvis/wecom/callback_token"
  aes_key_ref: "my-jarvis/wecom/aes_key"
  agent_id: ""
  allowed_userids: []

skill_market:
  # 9 个精选 git 源（anthropic-skills / agent-browser / diagram-design / design / drawio-skill / fireworks-tech-graph / mermaid-skill / plantuml-skill / excalidraw）内置恒在；
  # 启动时自动预装 14 个精选技能到用户技能目录。
  seed_on_start: true
  sources: []          # 可选的额外源；与精选源同名的条目会被忽略

session:
  idle_timeout_min: 30
  retention_days: 30

log:
  dir: "~/.my-jarvis/logs"
```

### `server`

| 键 | 默认 | 说明 |
|----|------|------|
| `host` | `127.0.0.1` | 没有反向代理与 TLS 时不要对外暴露 |
| `port` | `8080` | CLI 可用 `JARVIS_PORT` 覆盖；需重启 |

### `models`

模型定义放在 `models.items` —— 每条是一个 OpenAI 兼容端点，五个字段：

```yaml
models:
  items:
    - id: deepseek-chat          # 缺省自动生成（provider-model）
      provider: deepseek         # 内置服务商 key（见下）
      base_url: "https://api.deepseek.com/v1"
      model: "deepseek-chat"
      is_default: true           # 恰有一个条目是当前生效模型
    - id: kimi
      provider: moonshot
      base_url: "https://api.moonshot.cn/v1"
      model: "moonshot-v1-8k"
      is_default: false
```

- **服务商（provider）** —— 内置主流厂商下拉（`GET /api/config/providers`）：
  OpenAI、DeepSeek、Moonshot Kimi、智谱 GLM、阿里通义 Qwen、字节豆包（方舟）、
  OpenRouter、硅基流动、Ollama（本地）、LM Studio（本地），以及通用
  OpenAI 兼容的**自定义**条目。选中自动填 `base_url`（可改——自建端点可用）。
- **API Key** —— 按模型存系统钥匙串（`model/<id>`），在控制台卡片里填；
  永不写进 `jarvis.yaml`。兼容回退：`api_key_env` 环境变量 →
  `OPENAI_API_KEY` 环境变量 → 钥匙串 `my-jarvis/openai_api_key`。
- **模型（model）** —— 填好 base_url 与 key 后，控制台点「获取模型列表」：
  网关代理 `GET {base_url}/models`，字段变成下拉选择（也保留手动输入）。
- **is_default** —— 恰有一个条目生效；控制台强制（点卡片设为默认）。
  agent 定义可用 `model_id: <id>` 指定模型（旧字段名 `gateway:` 仍兼容）；
  不指定就走默认模型。

**路由解析**：`is_default` 条目（或 agent 指定的）提供 model / `base_url` /
key；`OPENAI_BASE_URL` 是 base_url 的兜底。旧配置无需迁移即可工作——
`models.gateways` 条目与扁平 `models.model` / `base_url` 会在加载时合成
为模型条目（扁平配置变成一个 `default` 条目）。

**Key 永远不会写进 `jarvis.yaml`、数据库或日志。** 控制台只显示每个模型
*是否有 key* 与*来源*；`POST /api/config/test-model?id=<id>` 做一次真实
一 token 调用；`POST /api/config/list-models` 代理模型列表。

### `system`

```yaml
system:
  debug: false     # 开启后工作区对话输出每次工具调用的轨迹（判定 + 结果）
  devzones: true   # 开发区开关：关闭时控制台隐藏菜单，开发区 API 一并停用
  lang: zh-CN      # 界面与 agent 系统提示词语言：zh-CN | zh-TW | en
```

`lang` 同时驱动两处：控制台界面（约 650 条文案的 `t()` 字典；配置页「界面」
Tab 切换并同步写回服务端）和 agent **系统提示词**（调度中心与各执行
agent 的提示词均内置三种语言）。agent 每轮重新装配，切换后下一条消息即生效；
旧版双别名配置下，执行 agent 可在自己的定义里用 `model: light` 选用 `light` 模型
（见[子 agent](subagents.zh-CN.md)）。

`debug: true` 时，工作区对话里每次工具调用都会以弱化的样式输出轨迹（工具、
摘要、权限判定、执行结果），便于排查问题。修改即时生效，无需重启；也可在
配置页「系统」Tab 直接开关。

调试模式写两份日志（均在 `~/.my-jarvis/logs/`，20MB×3 滚动）：

- `ai-debug.log`（JSONL）：每次 OpenAI 请求/响应的完整报文、请求/响应字节数、
  消息与工具数、耗时，以及 `usage` 的 token 统计（`prompt_tokens` /
  `completion_tokens` / `total_tokens`——即上下文大小）。
- `ai-react.log`（人类可读的 **ReAct 推理轨迹**）：每轮 LLM 调用展开为
  `[system]` 上下文、`[user]` 用户、`[assistant] 💭 Thought` + `🔧 Action`、
  `[tool] 👁 Observation`，以及响应的 `💭 Thought` / `🔧 Action` / `💬 Final`；
  每段标注模型、消息数、上下文字符数与 token 用量。

关闭调试即停止记录；已创建的客户端按请求实时判定，无需重启。

**「调试」视图。** `debug: true` 时工作区页头出现「调试」按钮（关闭即隐藏，
即时生效），抽屉里按当前会话查看：**模型调用记录**——本会话每次模型调用的
请求/响应行（模型、归属 agent、会话、状态、耗时、token 用量）；**推理过程**
——ReAct 轨迹按轮渲染。每个工作区对话就是一个会话，每条记录都带会话归属。
数据来自 `ai-debug.log`。列表保持轻量（不带报文）；点
「详情」按记录 id 经 `GET /api/debug/detail?id=` 按需取完整报文——真实的
messages 与 tools 定义，逐条消息渲染，原始 JSON 收在折叠里。该接口同样要
token 且仅调试模式开放；日志轮转后旧记录取不到。

`devzones: false` 时控制台隐藏「开发区」菜单，开发区接口返回 404，agent
提示词里也不再注入开发区清单。已有开发区目录不受影响。

`POST /api/config/test-model` 会做一次真实的一 token 调用并返回耗时或错误——在怀疑 agent 之前先测它。

### `confirm`

| 键 | 默认 | 含义 |
|----|------|------|
| `default_timeout_min` | 10 | 待确认请求超时时间 |
| `destructive_timeout_min` | 30 | 破坏性操作的更长窗口 |
| `broadcast` | false | 广播到所有入口，而非仅发起方 |

超时的确认一律记为 `rejected`，不会静默放行。

### `agent`

| 键 | 缺省 | 含义 |
|-----|---------|---------|
| `auto_compact_tokens` | 50000 | 工作区自动压缩的估算 token 阈值：开了「自动压缩」开关的工作区，派发消息前若会话历史估算超过此值，先把全部历史换成一条 LLM 摘要再继续 |
| `context_window_tokens` | 200000 | 对话区头部「已用百分比」的参考上下文窗口——按所配模型的真实窗口设置 |

### `heartbeat`

内置的单条周期性 agent 任务。等价于创建 `kind: llm` 的定时任务，但写在配置里，保证全新安装也有示例。结果推送到 `entrance`。

### `wecom`

存引用而非密钥：`*_ref` 是钥匙串的服务/账户名。`allowed_userids` 为空表示不接受任何人，列出即允许这些用户与 agent 对话。回调端点会校验企微签名。

### `skill_market`

见[技能 → 市场](skills.zh-CN.md#技能市场)。源类型：`builtin`、`git`、`local`。

### `session`

空闲超过 `idle_timeout_min` 的临时工作区标记为不活跃；超过 `retention_days` 的记录被清理。项目工作区永不自动删除。

## `permissions.yaml`

```yaml
version: 1
default_policy: confirm          # allow | confirm | deny

categories:
  script:      {policy: allow}
  readonly:    {policy: allow}
  write:       {policy: confirm}
  destructive: {policy: confirm, always: true}
  network:     {policy: confirm}

rules:
  - match: {type: command, pattern: "git status|git log|git diff"}
    policy: allow
  - match: {type: path, pattern: "~/Downloads/**"}
    policy: allow
    action: move_organize
  - match: {type: script, id: "cleanup_downloads"}
    policy: allow
    # expires: "2026-12-31"
  - match: {type: shortcut, id: "disk-*"}                  # 快捷指令 id，支持通配
    policy: allow
  - match: {type: mcp, server: "jira", tool: "search_*"}   # 连接器工具
    policy: allow

contexts:
  entrances:
    cli:   {trust: full}
    web:   {trust: full}
    wecom: {trust: partial}
  schedules:
    - {range: "23:00-07:00", override: {default_policy: confirm}}
```

### 判定顺序

```
分类 ─► rules（先命中先赢）─► categories ─► default_policy
     ─► 时间窗覆盖 ─► always:true 保护 ─► 判定
```

1. **分类**调用：`readonly`、`write`、`destructive`、`network` 或 `script`（已注册的脚本/工作流入口）。
2. **规则**，按文件顺序。`match.type` 可取：

   | type | 匹配对象 | 形式 |
   |------|---------|------|
   | `command` | 命令文本 | 正则 |
   | `path` | 文件路径 | glob |
   | `script` | 工作流 id | 精确 |
   | `shortcut` | 快捷指令 id | glob |
   | `mcp` | 连接器工具 | `server` + `tool`，两侧支持通配，缺省一侧表示全部 |

   `policy` 为 `allow`/`confirm`/`deny`。可选 `action` 为授权打标签便于审计；
   `expires` 让授权过期。
3. 无规则命中时用 **categories**。
4. 分类缺失时用 **`default_policy`**。
5. **上下文覆盖**：定时时间窗可在夜间强制 `confirm`（默认 `23:00–07:00`）。
   `trust: full` 的入口（默认 cli、web）会把 **write 类、来自类别的** `confirm`
   降级为 `allow`——显式 `confirm` 规则、`network`（MCP）调用、夜间窗口与
   destructive 的 `always` 保护都不会被降级。
   夜间窗口不作用于实际风险为只读的工作流 `script` / `shortcut` 节点（声明 `readonly`
   且内容核验为只读），所以夜间触发的流程其只读步骤照常无人值守运行；写操作与
   destructive 步骤仍要确认。
6. 分类上的 **`always: true`**（destructive）表示任何规则、时间窗或上下文都不能把它降为 `allow`；仍可被 deny。

#### 命令是怎么分类的

命令从不只看第一个词。它先按 shell 操作符拆段（`;`、`|`、`&&`、`||`、换行、命令替换、
子 shell），每一段按平台方言（macOS 是 zsh，Windows 是 PowerShell）分类，取最高风险：

- `ls && sudo rm -rf /tmp/x` → `destructive`，不是 `readonly`。
- `echo ok > ~/.ssh/authorized_keys` → `write`（输出重定向是写操作）。
- `bash -c "… sudo tee …"`、`xargs …`、`powershell -Command "…"`、`cmd /c …`
  与 AppleScript 的 `do shell script "…"` 会被剥开，按里面的命令分类。
- 无法可靠拆分的命令（引号不闭合）按「未识别」= `write` 处理，绝不判成只读。
- 未识别的命令都是 `write`。解释器（`python -c …`、`node -e …`、`osascript`）因此算
  `write`——而 `trust: full` 的入口会自动放行 write。想对它们逐条确认，就去掉 `trust: full`。

`allow` 规则只按原样覆盖**单段**命令。复合命令的每一段都必须是只读或各自被 `allow`
规则覆盖，所以 `^ls` 放不过 `ls; python evil.py`。

`deny` 是终态：夜间窗口与 `destructive.always` 都不能把 `deny` 规则降成可批准的 `confirm`。

写入前会先用新内容构造一个权限引擎做校验；YAML 不合法、`policy` 拼写错误、`command`
正则写坏、类别策略非法都会被拒绝并保留旧文件。启动时遇到坏规则只告警并丢弃，
不让每次工具调用都抛异常。

### 确认的五种决定与 `permissions.auto.yaml`

确认请求有五种回答方式——聊天页（按钮，或直接回「本次允许」/「始终允许」）、
运行抽屉，或 `POST /api/confirm`：

| 决定 | 效果 |
|------|------|
| `approve` | 只放行这一次 |
| `approve_session` | 本会话内同指纹调用（命令首词 / 快捷指令 id / MCP server+tool）不再确认 |
| `approve_run` | 本次 agent 运行的后续调用全部放行 |
| `approve_always` | 追加一条 `allow` 规则到 `permissions.auto.yaml`（持久）。命令规则锚定在首个词上；子命令型工具（`git`、`brew`、`pip`、`docker`…）收窄到「工具 + 子命令」（`^git\s+status\b`），不会连 `git push`、`git clean` 一起放行。`destructive` 命令学不到放行规则。 |
| `reject` | 取消 |

会话/运行级豁免在内存里，网关重启即失效；`approve_run` 在那次 agent 运行结束时即撤销；
`approve_always` 写的是 `permissions.yaml` 旁边的 `permissions.auto.yaml`——你手写的
文件（和注释）永不被改写。主文件规则在前，所以主文件里的 `deny` 永远压过学到的规则。
撤销学习结果：直接删 auto 文件里对应行。以上豁免都不越过 destructive 的
`always: true`，也无法施加到已决或已过期的动作上。

### 写出安全的规则

- 用**具体且带锚点**的命令（`^git status`）而不是 `git .*`。
- `path` 规则只对携带 `path` 字段的工具调用生效——内置的 shell 工具不带，所以它约束不到
  `run_command`。shell 命令没有按路径放行的办法；让 destructive 保持 `confirm`。
- 例外放在宽规则**之前**——先命中先赢。
- 破坏性保持 `confirm` + `always: true`。工作流需要无人值守的破坏性操作时，用 `human` 节点把关，而不是放松策略。
- 临时授权用 `expires`。
- **连接器工具伸到本机之外。** 它们归 `network` 类别，随包配置为 `confirm`——这是刻意
  的默认值。要放宽就一个工具一个工具地加 `type: mcp` 规则；破坏性的（`delete_*`、
  `drop_*`）建议直接 `deny`，这样一次手滑的批准也造不成损失。

## 环境变量

| 变量 | 作用 |
|------|------|
| `JARVIS_HOME` | 数据目录（默认 `~/.my-jarvis`） |
| `JARVIS_PORT` | CLI 连接网关使用的端口 |
| `OPENAI_API_KEY` | API key（`api_key_env` 之后的兜底） |
| `OPENAI_BASE_URL` | 端点（`models.base_url` 之后的兜底） |
| `<api_key_env>` | 配置中指定的任意变量（如 `DEEPSEEK_KEY`） |
| `OPENAI_AGENTS_DISABLE_TRACING` | 网关导入时置为 `1` |

## 主题

四套主题——**night**（默认）、**paper**、**amber**、**forest**——在**配置 → 界面**中选择。选择存在浏览器里；顶栏没有切换入口。

![Paper 主题](images/theme-paper.png)

## 文件与权限

| 路径 | 模式 | 内容 |
|------|------|------|
| `~/.my-jarvis/token` | `0600` | 网关 API token |
| `~/.my-jarvis/config/jarvis.yaml` | 用户 | 配置（无密钥） |
| `~/.my-jarvis/config/permissions.yaml` | 用户 | 权限策略 |
| `~/.my-jarvis/jarvis.db` | 用户 | 工作区、审计、定时、运行、候选 |
| `~/.my-jarvis/skills/`、`workflows/`、`shortcuts/`、`connectors/` | 用户 | 定义文件 |
| `~/.my-jarvis/recordings/` | 用户 | 录制草稿（6 小时后清理） |
| `~/.my-jarvis/logs/` | 用户 | 轮转日志 |

token 鉴权所有 HTTP 请求（`X-Jarvis-Token`）与 WebSocket 握手（`?token=`）。删除该文件并重启即可轮换。

**密钥一律不落这些文件。** 模型 key 来自环境变量或钥匙串；连接器凭据存钥匙串的
`connector/<id>/<NAME>`（服务名 `my-jarvis`），经 API 只写不读。但快捷指令脚本**是**
磁盘上的明文——别把密码写进去，改成参数传入或交给连接器提供。

## CLI 辅助

```bash
jarvis status                 # 网关状态、token、模型路由
jarvis token                  # 打印 API token
jarvis config                 # 打印生效配置（路由、key 状态、心跳）
jarvis install | uninstall    # launchd 常驻（macOS）

jarvis shortcuts list [--category 系统]
jarvis shortcuts run <id> [--params '{"k":"v"}'] [--dry]
jarvis shortcuts record browser [--url URL] | record ui
jarvis connectors list        # 在线状态 + 已发现的工具
jarvis connectors test <id>   # 单独连一次并列出工具
```

## 重载

| 改动 | 操作 |
|------|------|
| 技能、工作流、快捷指令、定时、权限 | 通过控制台保存即生效 |
| 连接器、连接器凭据 | 通过控制台保存——**会重连全部连接器**（stdio 子进程重启） |
| `models`、`confirm` | 保存后 `POST /api/reload`（控制台会调用） |
| `server.port`、`heartbeat` | 重启网关（`jarvis restart` / 停止再启动服务） |
