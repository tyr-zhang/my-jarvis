# 我的贾维斯（my-jarvis）

[English](README.md) · **简体中文**

> 本地优先的个人 AI 助手：真正替你操作电脑——内置权限引擎、审计日志，以及可复用的 SOP 工作流。

![我的贾维斯工作区](docs/images/workspaces.png)

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="Platform" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey">
  <img alt="Tests" src="https://img.shields.io/badge/tests-393%20tests-brightgreen">
</p>

---

## 为什么是另一个助手？

聊天助手会告诉你"怎么清理下载目录"。我的贾维斯 **直接做**——然后告诉你它跑了什么命令、为什么被允许、以及如何把整个过程沉淀成一条可一键重放的工作流。

- **本地优先**：全部运行在 `127.0.0.1`，没有云端后端，文件不出本机。
- **真正能动手**：Orchestrator 把执行工作以工具形式委派给执行 agent（结果回传后由它合成答复），基于 [OpenAI Agents SDK](https://github.com/openai-agents-python)。Orchestrator 与执行 agent 都由 `subagents/` 下的 YAML 定义——新增或覆盖无需改代码。
- **有护栏**：三层权限引擎对**每一次**工具调用判定 `allow / confirm / deny`；破坏性操作永不可被降级。
- **可审计**：每次调用（参数、判定、命中规则、退出码、耗时）落 SQLite，控制台可查。
- **可组合**：技能教"怎么做"（方法论文档），工作流定"按什么顺序跑、在哪要人确认"（画布编排）。
- **会成长**：独立的 `knowledge_distill` 无工具提炼 Agent 将成功会话生成技能、快捷指令或工作流候选，审核发布前不会启用。

## 功能一览

| 模块 | 能力 |
|------|------|
| **工作区** | 多会话，区分*临时会话*与*项目*；项目把工作目录、项目笔记、固定技能注入 agent 上下文；记忆（对话历史与按工作区隔离的长期记忆）按工作区隔离；配置「会话沉淀」生成候选，工作区「沉淀」打开独立侧栏审核，支持校验、只读演练、来源追溯与人工发布，不占用聊天区域 |
| **技能** | Claude Code 风格 `SKILL.md` 方法论包（说明 + 脚本 + 参考资料）；新建 / **从 Git 仓库安装**（跟踪上游更新）/ 上传 zip / 在线编辑包内文件 / 启停 / 删除；内置 **技能市场**（git / local 多源）+ 9 个精选源，14 个精选技能（pptx / pdf / xlsx / docx / frontend-design / agent-browser / diagram-design / html-pptx-writer / pptx-writer / drawio-skill / fireworks-tech-graph / mermaid-skill / plantuml-skill / excalidraw）首次启动自动预装，市场页一键更新 |
| **快捷指令** | 存下来并起名的一个**脚本**，按「一级预置 + 二级自由」分类归档。带类型参数、自带风险等级。不想手写就**录制人工操作**：`playwright codegen` 录网页，或录你在 macOS / Windows 桌面上的点击与键入（坐标按窗口相对记录，挪窗口不失效；退格纠正不产生删除+重打噪音）。**LLM 智能整理**：录制后一键生成 Step By Step 操作说明、清理脚本、提炼参数、建议 id；编辑器内置 **AI 修复**，自动跑一遍拿到失败原因后一键重写。录制中输入的密码在落盘前就被替换成参数占位符 |
| **连接器** | 一个连接器 = 一个 **MCP Server**，外部系统的接入点，凭据存系统钥匙串（绝不落配置）。发现的工具自动提供给 agent，但**每次调用都过权限引擎**并留审计；stdio 子进程不继承网关环境 |
| **开发区** | 命名的代码目录，my-jarvis 在其中驱动你已有的编码 CLI（CodeBuddy / Claude Code / Codex / opencode / Cursor Agent）做**受管运行**：启动过权限引擎、输出落日志、完成摘要推送回对话。代理档案是可编辑的命令模板；运行可扛网关重启。区页还内嵌**网页终端**——真 PTY 会话（xterm.js over WebSocket；Windows 经 pywinpty 使用 ConPTY），可交互式跑代理（完整 TUI）或纯 shell；管道模式仅在 pywinpty 缺失时兜底。
| **通道** | 绑定消息平台——企业微信智能机器人（**长连接**：只需 Bot ID + Secret，无需公网回调，纯本地可用；企微里跟机器人聊天即是跟 jarvis 说话）与 WhatsApp（**Baileys 桥接**：扫码配对、无公网要求、回复串在你的消息下、带 live WA Web 版本取防 405 断连）。两条通道都过发送白名单；聊天里回「确认」即可批准挂起的操作（含需确认的快捷指令）。 |
| **工作流** | JBPM 风格流程定义，**画布式所见即所得编排**：拖拽节点、拉线连接、属性面板。节点类型：脚本 / LLM / 技能 / 快捷指令 / 连接器 / 人工审批 / 排他网关 / 并行网关；每次运行留下逐节点记录；支持**自然语言生成**流程草稿 |
| **定时任务** | cron 调度，可执行**技能 / 脚本 / 快捷指令 / 工作流 / LLM 推理**，结果推送到任意入口，回显上次状态 |
| **知识库** | 登记公开 https / git 协议 Git 仓库，自动浅克隆到本机并由 cron 每 6 小时同步；内置 `knowledge-repo-reading` 技能与 `codegraph_*` 只读工具查询文件树、符号、调用链与影响面，代码同步自动更新 `codegraph init -y` / `sync -q` 索引，本期不做语义/向量/LLM wiki 索引 |
| **机器人** | 内置 290 个人设模板：MIT 许可的 [agency-agents](https://github.com/msitarzewski/agency-agents) 18 个 division、284 个英文人设 + 原有 6 个中文预置岗位；按分组 chip 选择、搜索名称/描述/分组，一键创建可编辑机器人 |
| **控制台** | 十一页（工作区 / 开发区 / 技能 / 快捷指令 / 连接器 / 通道 / 工作流 / 定时 / 记忆 / 审计 / 配置），四套主题（含明暗） |
| **安全** | Token 鉴权的 API、规则级权限覆盖、确认队列（CLI / Web / 企微）、工作流演练模式、全量审计 |
| **运维** | 一条命令装成 launchd 常驻（`jarvis install`）、日志按天滚动、配置/权限/工作流热重载 |

<table>
<tr>
<td><img src="docs/images/workflow-canvas.png" alt="工作流画布"></td>
<td><img src="docs/images/skills.png" alt="技能与市场"></td>
</tr>
<tr>
<td><img src="docs/images/devzones.png" alt="开发区（内嵌终端）"></td>
<td><img src="docs/images/channels.png" alt="通道（企微 / WhatsApp）"></td>
</tr>
<tr>
<td align="center"><sub>工作流画布编辑器</sub></td>
<td align="center"><sub>技能与技能市场</sub></td>
</tr>
</table>

## 快速开始

**一键安装**（macOS / Linux）：

```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```

Windows（PowerShell）：

```powershell
irm https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.ps1 | iex
```

脚本克隆到 `~/.my-jarvis-src`、装依赖、生成 Token，并打印控制台地址与 Token；同时安装 `agent-pwd`，用该 Token 作为主密码初始化 `jarvis` 凭据保险库（已初始化的保险库不会重置）。
要求：**Python 3.12+**、git。

从源码安装：

```bash
git clone https://github.com/tyr-zhang/my-jarvis && cd my-jarvis
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
.venv/bin/python -m my_jarvis.gateway.app    # 首次运行创建 ~/.my-jarvis/
.venv/bin/jarvis                              # 交互 REPL
.venv/bin/jarvis "看看磁盘都被什么占满了"
```

打开控制台 <http://127.0.0.1:8080/jarvis>，登录页粘贴 `jarvis token` 输出的 token 即可。
网关默认只监听 `127.0.0.1`；API 是明文 HTTP + 单一 token，确需局域网访问时才把
`server.host` 改为 `0.0.0.0`，且前面要有 TLS 与鉴权代理。

后台常驻：

```bash
jarvis install    # macOS launchd：开机自启、崩溃拉起
jarvis status
```

## 架构

```
CLI / Web 控制台 / 企微 / WhatsApp
                  │
                  ▼
         Gateway（FastAPI · token 鉴权）
         工作区 · 会话 · 权限 · 确认
         调度器 · 通道推送 · 审计日志
                  │
                  ▼
         jarvis-core（OpenAI Agents SDK）
                  │ Agents-as-Tools
                  ├─ execute_skill      方法论／原子任务
                  ├─ execute_shortcuts  回放快捷指令
                  ├─ execute_workflow   执行工作流图
                  ├─ execute_task       通用任务执行
                  └─ execute_deck       演示产物流水线
                  │
        每个真实动作分别进行权限判定并留下审计
                  │
                  ▼
   SQLite 历史 · 文件注册表 · 系统钥匙串
```

可执行动作共享权限与审计约定，但多节点工作流会对**每个真实动作**分别判定并留下审计，而不是整个流程只批准一次、只记一行。调度中心始终掌控流程：执行 Agent 作为工具运行并把结果交回。

## 核心概念

| 概念 | 回答的问题 | 存放位置 |
|------|-----------|----------|
| **工作区** | 我在哪里干活？（临时会话 vs 项目） | `~/.my-jarvis/jarvis.db` |
| **技能** | 这类事该怎么做？（方法论） | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **工作流** | 跑什么、什么顺序、哪里要人确认？（流程） | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **定时任务** | 什么时候跑？ | `~/.my-jarvis/jarvis.db` |

完整模型见 [文档索引](https://tyr-zhang.github.io/my-jarvis/docs/)，运行契约、状态、失败恢复与设计取舍见 [设计文档](https://tyr-zhang.github.io/my-jarvis/design/index.html)。

## 安全

我的贾维斯会在你的机器上执行命令——请按此对待：

- 网关默认只监听 `127.0.0.1`，所有请求校验 token（token 文件权限 `0600`、数据目录 `0700`）；浏览器 WebSocket 握手要求同源。
- 权限引擎默认 `confirm`；`destructive` 类别**永远**需要确认，任何规则、时间窗口或自报风险等级都无法降级。复合命令（`ls; …`、管道、`bash -c "…"`）会拆段逐条判定，无害的首个命令不能把后面的危险命令带成"只读"。
- 所有可执行路径——agent 工具、工作流节点、快捷指令、定时任务、控制台动作——都走同一个权限判定点并各留一行审计。
- 模型 API key 只来自环境变量或系统钥匙串，不落 `jarvis.yaml` 或数据库。子进程环境和输出按各运行器的契约处理；编码 CLI 与终端可能使用用户自己的凭据，因此仍需关注输出和日志。明文 `http://` 只允许访问本机/内网地址。
- 工作流演练模式只执行"声明与内容都只读"的节点，可安全预演。

威胁模型与漏洞上报见 [SECURITY.md](SECURITY.md)。

## 参与贡献

欢迎 issue 与 PR，先读 [CONTRIBUTING.md](CONTRIBUTING.md)。

```bash
.venv/bin/python -m pytest tests/ -q                    # 单元测试，无需 API key
JARVIS_E2E=1 .venv/bin/python -m pytest tests/e2e/ -v   # 真实 LLM 回归
```

## 许可

[MIT](LICENSE)。
