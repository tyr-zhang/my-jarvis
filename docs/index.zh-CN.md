# 我的贾维斯（my-jarvis）文档

[English](index.md) · **简体中文**

| 文档 | 内容 |
|------|------|
| [快速上手](getting-started.zh-CN.md) | 安装、首次运行、第一次对话、第一个工作流、常见问题 |
| [架构](architecture.zh-CN.md) | 分层、数据流、信任边界、执行链路 |
| [核心概念](concepts.zh-CN.md) | 工作区、技能、快捷指令、连接器、工作流、定时任务、候选 |
| [工作流](workflows.zh-CN.md) | 节点参考、变量、条件、失败策略、示例 |
| [技能](skills.zh-CN.md) | `SKILL.md` 格式、技能包、Git 安装、市场、文件编辑 |
| [快捷指令](shortcuts.zh-CN.md) | 存好的脚本、两级分类、参数、录制网页与桌面操作 |
| [连接器](connectors.zh-CN.md) | MCP server、传输方式、钥匙串凭据、按工具的权限 |
| [开发区](devzones.zh-CN.md) | 代码目录、编码代理档案（CodeBuddy/Claude/Codex…）、带完成推送的受管运行 |
| [通道](channels.zh-CN.md) | 消息平台绑定（首个企微——从微信跟 jarvis 说话），凭据入钥匙串、发送白名单 |
| [配置](configuration.zh-CN.md) | `jarvis.yaml`、`permissions.yaml`、环境变量、钥匙串 |
| [子 agent](subagents.zh-CN.md) | 调度中心 + 执行 agent 即工具；YAML 定义与用户覆盖 |
| [笔记本](notebooks.zh-CN.md) | NotebookLM 式来源管理 → PPT / HTML 幻灯片 / 思维导图 |
| [HTTP API](api.zh-CN.md) | 全部 REST 端点与 WebSocket 协议 |
| [安全模型](../SECURITY.md) | 威胁模型、安全保证、漏洞上报（英文） |
| [参与贡献](../CONTRIBUTING.md) | 设计不变量、开发环境、PR 流程（英文） |
| [更新日志](../CHANGELOG.md) | 发布历史与已知限制（英文） |

## 历史设计文档

以下为项目早期的中文设计文档，保留作背景参考，可能滞后于代码：

- [`design/detailed-design.md`](design/detailed-design.md) — 详细设计（附实现对照表）
- [`architecture/gateway.md`](architecture/gateway.md) — Gateway 架构与决策记录
- [`product/index.html`](product/index.html) — 产品介绍页（静态 HTML）
