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
  port: 8787

models:
  base_url: ""                 # 可选中转；空则用官方端点 / OPENAI_BASE_URL
  api_key_env: OPENAI_API_KEY
  strong: {model: "gpt-4.1"}       # agent 与工作流 llm/skill 节点
  light:  {model: "gpt-4.1-mini"}  # 便宜的辅助调用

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
  sources:
    - {name: builtin, type: builtin}
    - {name: anthropic-skills, type: git, url: "https://github.com/anthropics/skills"}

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
| `port` | `8787` | CLI 可用 `JARVIS_PORT` 覆盖；需重启 |

### `models`

两个别名：

- **strong** —— 主 agent、handoff、工作流的 `llm` / `skill` 节点。
- **light** —— 轻量调用（参数填充、摘要）。

别名可写成字符串（`strong: gpt-4.1`）或映射。映射可为每个别名覆盖 `base_url` 与 `api_key_env`，借此混用不同提供方：

```yaml
models:
  strong: {model: "deepseek-chat", base_url: "https://api.deepseek.com/v1", api_key_env: DEEPSEEK_KEY}
  light:  {model: "gpt-4.1-mini"}
```

**路由解析。** `base_url`：别名 → `models.base_url` → `OPENAI_BASE_URL`。**Key**：`api_key_env`（别名优先，其次全局）→ `OPENAI_API_KEY` → 钥匙串条目 `my-jarvis/openai_api_key`。

**Key 永远不会写进 `jarvis.yaml`、数据库或日志。** 在控制台填写（存入系统钥匙串），或在网关进程的环境变量中导出。控制台只显示*是否有 key* 与*来源*。

`POST /api/config/test-model?alias=strong` 会做一次真实的一 token 调用并返回耗时或错误——在怀疑 agent 之前先测它。

### `confirm`

| 键 | 默认 | 含义 |
|----|------|------|
| `default_timeout_min` | 10 | 待确认请求超时时间 |
| `destructive_timeout_min` | 30 | 破坏性操作的更长窗口 |
| `broadcast` | false | 广播到所有入口，而非仅发起方 |

超时的确认一律记为 `rejected`，不会静默放行。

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
2. **规则**，按文件顺序。`match.type` 为 `command`（对命令文本做正则）、`path`（glob）或 `script`（精确 id）。`policy` 为 `allow`/`confirm`/`deny`。可选 `action` 为授权打标签便于审计；`expires` 让授权过期。
3. 无规则命中时用 **categories**。
4. 分类缺失时用 **`default_policy`**。
5. **上下文覆盖**：定时时间窗可在夜间强制 `confirm`（默认 `23:00–07:00`）。
6. 分类上的 **`always: true`**（destructive）表示任何规则、时间窗或上下文都不能把它降为 `allow`；仍可被 deny。

写入前会先用新内容构造一个权限引擎做校验；YAML 不合法会被拒绝并保留旧文件。

### 写出安全的规则

- 用**具体**命令（`git status|git log`）而不是 `git .*`。
- 放行**路径**，而不是动词：`~/Downloads/**` 而非 `rm`。
- 例外放在宽规则**之前**——先命中先赢。
- 破坏性保持 `confirm` + `always: true`。工作流需要无人值守的破坏性操作时，用 `human` 节点把关，而不是放松策略。
- 临时授权用 `expires`。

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
| `~/.my-jarvis/skills/`、`workflows/` | 用户 | 定义文件 |
| `~/.my-jarvis/logs/` | 用户 | 轮转日志 |

token 鉴权所有 HTTP 请求（`X-Jarvis-Token`）与 WebSocket 握手（`?token=`）。删除该文件并重启即可轮换。

## CLI 辅助

```bash
jarvis status                 # 网关状态、token、模型路由
jarvis token                  # 打印 API token
jarvis config                 # 打印生效配置（路由、key 状态、心跳）
jarvis install | uninstall    # launchd 常驻（macOS）
```

## 重载

| 改动 | 操作 |
|------|------|
| 技能、工作流、定时、权限 | 通过控制台保存即生效 |
| `models`、`confirm` | 保存后 `POST /api/reload`（控制台会调用） |
| `server.port`、`heartbeat` | 重启网关（`jarvis restart` / 停止再启动服务） |
