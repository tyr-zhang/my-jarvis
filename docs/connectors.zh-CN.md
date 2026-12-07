# 连接器

[English](connectors.md) · **简体中文**

连接器是**在 my-jarvis 里注册的一个 MCP server**——通往外部系统的管道。凭据、登录态、
传输方式都住在这一层。它暴露哪些工具由对方 server 决定，不由 my-jarvis 决定：
my-jarvis 是 MCP **客户端**。

连上之后，对方的工具在 agent 眼里和其他工具一样——只是每次调用都先过权限引擎，
并留下审计。按默认配置，这意味着**每次连接器调用都要确认**。

它和[快捷指令](shortcuts.zh-CN.md)配成两层：连接器回答"接到哪个外部系统"，
快捷指令回答"我要办什么"。

![连接器页](images/connectors.png)

## 结构

```
~/.my-jarvis/connectors/local-docs.yaml
```

```yaml
id: local-docs
kind: connector
name: 本地文档
description: 读 ~/Documents 下的文件
transport: stdio              # stdio | sse | http
stdio:
  command: npx
  args: ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/Documents"]
  cwd: ""
  env: {}                     # 只放非敏感值
credentials: [API_TOKEN]       # 只存名字——值在钥匙串里
credential_target: env         # env | header
tool_filter:
  allow: []                    # 留空 = 对方暴露的全部工具
  block: []
timeout: 10
status: active                 # active | disabled
```

### 传输方式

- **stdio** —— my-jarvis 以子进程方式拉起 server。多数 MCP server 都是这种形态
  （`npx`、`uvx`、本地可执行文件）。
- **sse** / **http** —— 远程端点。填 `url`，非敏感值可放 `headers`。

### 凭据

YAML 里只有凭据**名字**。值进系统钥匙串（服务名 `my-jarvis`，键
`connector/<id>/<NAME>`）——不落配置文件、不入数据库、API 也不返回。控制台的凭据
对话框是只写的：可以覆盖或清除，不能回读。列表只报 `has_value`，别的什么都不报。

连接时才解引用，按 `credential_target` 注入子进程环境变量（`env`）或请求头
（`header`）。

**子进程不继承网关的环境。** 它拿到的是 MCP SDK 的安全默认集（`PATH`、`HOME` 等）
加上连接器自己声明的 `env`，加上它的凭据——所以你的模型 API key 不会被交给第三方
server。

## 权限

MCP 工具调用按 `network` 类别判定，而随包的 `permissions.yaml` 把它设为 `confirm`。
这就是默认：**凡是出本机的调用，统一确认**。

这是策略而非硬编码，所以等你信得过某个工具之后可以单独放宽。规则按 server 与 tool
匹配，两侧都支持通配，缺省的一侧表示"全部"：

```yaml
rules:
  # 放行一个只读的高频查询
  - match: { type: mcp, server: "jira", tool: "search_*" }
    policy: allow
  # 删除类一概不许，哪怕你当场批准
  - match: { type: mcp, server: "jira", tool: "delete_*" }
    policy: deny
```

实现上，my-jarvis 给连接器暴露的每一个工具都挂了 tool-input guardrail
（Agents SDK 会把 `tool_input_guardrails` 逐工具套上），这个 guardrail 就是调用通往
权限引擎、确认队列与审计日志的唯一咽喉。被拒的调用会给模型一条明确的失败说明，
而不是让整轮崩掉。

审计行的工具名形如 `mcp:<连接器>/<工具>`；参数入库前会截断。

## 管理

控制台 → **连接器**：新建、编辑、**测试连接**（单独连一次并列出发现的工具，
不影响在线实例）、维护凭据、启停、删除，以及"重连全部"。

```bash
jarvis connectors list          # 含在线状态与已发现的工具
jarvis connectors test local-docs
```

想先试一个不需要凭据的：

```yaml
transport: stdio
stdio:
  command: npx
  args: ["-y", "@modelcontextprotocol/server-filesystem", "/tmp/demo"]
```

`npx` 类 server 首次启动要下载包，可能超过默认的 10 秒——如果首次连接失败而之后
"测试连接"又成功，把该连接器的 `timeout` 调大。

### 热重载 = 重连

保存连接器、改凭据、或 `POST /api/reload`，都会断开并重连**全部**连接器。
stdio 连接器会因此重启子进程，正在进行的调用会失败。建议在任务间隙重载。

连不上的连接器不阻塞启动：它会以离线状态连同原因列出来，其余照常工作。

## 在别处用连接器

**在对话里。** 在线连接器的工具自动提供给调度中心（执行 agent 看不到这些工具）。提示词要求 agent 调用前先说明
要取什么、要改什么——因为这些是本机之外的副作用。

**作为工作流节点。** 加一个 `connector` 节点，选连接器与工具，调用参数以 JSON 给出
（值可引用 `{{params.x}}` 或 `{{steps.<节点id>.output}}`）。工具的文本输出成为该
节点的输出。

有一处**刻意的不对称**要说明：工作流内的裸 `script` 节点不逐个判定——工作流在入口
已经确认过一次。但 connector 节点**会**逐个判定，因为对外的网络副作用不该被"对整条
流程的一次性批准"代偿。

演练（dry）模式整体跳过 connector 节点。

## 已知边界

- 连接器只接 MCP server。前面没有 MCP server 的纯 HTTP 接口，更适合写进
  [快捷指令](shortcuts.zh-CN.md)脚本里调。
- 重载会重启 stdio 子进程（见上）。
- MCP server 的 prompts 与 resources 暂未接入——目前只用 tools。
