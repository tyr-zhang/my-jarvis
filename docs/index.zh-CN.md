# my-jarvis 文档

一个本地优先的私人 AI 助手：不只回答——在你划定的边界内动手。一台网关跑在
你的机器上，四个入口（CLI、Web 控制台、企微、WhatsApp），每个动作都经过权限
引擎判定并写入审计日志。中间没有托管服务。

![my-jarvis 工作区控制台](images/workspaces.png)

## 从这里开始

<div class="grid cards" markdown>

- :material-rocket-launch: **[快速上手](getting-started.zh-CN.md)**
  从干净检出到第一个技能、第一个工作流，大约五分钟。
- :material-download: **[安装](install.zh-CN.md)**
  一键安装（macOS / Windows / Linux）、源码安装、模型密钥、服务化。
- :material-cog: **[配置](configuration.zh-CN.md)**
  `jarvis.yaml`、`permissions.yaml` 与环境变量的全部配置项。
- :material-help-circle: **[FAQ](faq.zh-CN.md)**
  常见现象，以及如实的边界说明。

</div>

## 核心概念

<div class="grid cards" markdown>

- :material-lightbulb: **[核心概念](concepts.zh-CN.md)**
  背后的模型：工作区、技能、快捷指令、连接器、通道、工作流、定时任务、候选。
- :material-architecture: **[架构](architecture.zh-CN.md)**
  分层、数据流、信任边界、执行链路。

</div>

## 能力

<div class="grid cards" markdown>

- :material-brain: **[技能](skills.zh-CN.md)**
  `SKILL.md` 方法论技能包、Git 安装、市场、浏览器内编辑。
- :material-socket: **[连接器](connectors.zh-CN.md)**
  一个连接器一个 MCP server，钥匙串凭据、按工具的权限。
- :material-keyboard: **[快捷指令](shortcuts.zh-CN.md)**
  带分类与类型化参数的存档脚本；录制网页与桌面操作。
- :material-sitemap: **[工作流](workflows.zh-CN.md)**
  节点参考、变量、条件、失败策略、示例。
- :material-account-tree: **[子 agent](subagents.zh-CN.md)**
  调度中心 + 执行 agent 即工具；YAML 定义与用户覆盖。
- :material-monitor: **[开发区](devzones.zh-CN.md)**
  把既有编码 CLI 作为受管运行驱动，完成推送 + 真实 PTY 终端。
- :material-chat: **[通道](channels.zh-CN.md)**
  企微与 WhatsApp 绑定——在聊天软件里跟 jarvis 说话。
- :material-notebook: **[笔记本](notebooks.zh-CN.md)**
  NotebookLM 式来源管理 → PPT / HTML 幻灯片 / 思维导图。

</div>

## 参考

<div class="grid cards" markdown>

- :material-api: **[HTTP API](api.zh-CN.md)**
  全部 REST 端点与 WebSocket 协议。
- :material-reload: **[发布记录](releases.zh-CN.md)**
  发布亮点与进行中的安全加固。

</div>

## 项目

- [安全模型](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md) —
  威胁模型、安全保证、漏洞上报（英文）
- [参与贡献](https://github.com/tyr-zhang/my-jarvis/blob/main/CONTRIBUTING.md) —
  设计不变量、开发环境、PR 流程（英文）
- [更新日志](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md) —
  完整发布历史（英文）
