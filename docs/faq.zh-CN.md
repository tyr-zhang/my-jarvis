# FAQ

常见现象、原因与处理——以及一份如实的"暂时做不到"清单。安装与上手步骤见
[安装](install.zh-CN.md) 与 [快速上手](getting-started.zh-CN.md)。

## 安装与配置

### 控制台报 `401 invalid token`

token 重启后会变吗？重新执行 `jarvis token` 复制并粘贴。控制台把 token 存在
`localStorage`，旧标签页里是旧的。

### 端口 8080 被占用

在环境变量里设 `JARVIS_PORT=8888`，或改 `~/.my-jarvis/config/jarvis.yaml`
的 `server.port`（需重启）。见[配置](configuration.zh-CN.md)。

### 回复里出现 "Missing credentials"

环境变量与钥匙串里都没有 key。`jarvis config` 会显示生效路由和 key 来源。
设置 `OPENAI_API_KEY`，或把 key 存入系统钥匙串（控制台：*配置 → 模型 → API Key*）。

### `agent-browser CLI not installed`

网页自动化依赖外部 `agent-browser` CLI（需在 `PATH` 上）。其余功能不受影响。

### `ui_click` 提示辅助功能授权

给运行网关的终端（或服务）授予 *系统设置 → 隐私与安全性 → 辅助功能*。
桌面录制还需要 **输入监控** 权限。

## 运行

### 定时任务没有执行

按顺序检查：

1. 网关真的在跑吗？（`jarvis status`）定时任务只在网关存活时触发——用
   `jarvis install` 保持常驻。
2. 打开控制台 **审计** 页找运行记录。
3. 读 `~/.my-jarvis/logs/gateway.log`（按天滚动，保留 14 天）中对应时间段。

### 工作流要确认但没有人能点

定时/无人值守运行没有审批人：`human` 节点等待、超时，然后按 `on_failure`
策略处置。无人值守流程不要放人工节点——或者给它小超时 + `notify` 兜底。

### 控制台界面是旧的

静态资源已带 `no-cache`，正常不需要强刷。若持续异常，查网关日志。

## 限制，如实说明

### 热重载会断开所有连接器

配置热重载会重启**全部**连接器；stdio 子进程重启，进行中的调用失败。
请在没有长连接器调用进行时再重载。

### 工作流是无环图

暂不支持循环节点。`human` 节点等待时会阻塞该次运行，因此无人值守运行无法自我批准。

### 没有 worker 沙箱

浏览器与桌面 UI 自动化以进程内子进程方式运行。请把网关当作特权进程对待——
它在你的机器上是有意为之。

### MCP prompts 与 resources 未暴露

连接器目前只暴露 **工具**；MCP prompts 与 resources 不在界面中展示。

### Windows 文本输入走剪贴板

Windows 桌面 UI 自动化用剪贴板粘贴输入文本（会覆盖剪贴板）。macOS 直接走
JXA/辅助功能。

### 企微需要公网隧道且仅支持文本

企微通道需要隧道（frp / cloudflared）让平台回调到你，凭据入钥匙串。
卡片按钮未实现——交互以文本为主（包括对确认卡片回复 `确认`）。

### 单用户、仅本机

没有多用户鉴权。网关默认绑定 `127.0.0.1:8080` 是刻意的——改 `server.host`
时请放在 TLS + 鉴权代理之后。

<div class="grid cards" markdown>

- :material-book-open: **[快速上手](getting-started.zh-CN.md)**
  五分钟走完全流程。
- :material-cog: **[配置](configuration.zh-CN.md)**
  全部配置项一览。
- :material-shield-check: **[安全模型](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)**
  保证什么、不保证什么。
- :material-github: **[Issues](https://github.com/tyr-zhang/my-jarvis/issues)**
  仍未解决？带日志片段提 issue。

</div>
