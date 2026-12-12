# 发布记录

这里是精选亮点，不能替代
[完整更新日志](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md)
（遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 与
[Semantic Versioning](https://semver.org/)）。已知限制持续记录在
[FAQ](faq.zh-CN.md#限制如实说明)。

## 1.0.0 — 2026-11-30

首次公开发布。3.x 系列此前作为私有产品开发；1.0.0 是同一套代码，为公开
发布重新编号并重写了文档。包含：

- **工作区** — 多会话，临时或项目级，记忆隔离，项目上下文注入。
- **技能** — Claude Code `SKILL.md` 格式、非可执行的方法论文档与技能包附件；
  git 安装带提交跟踪、zip 上传、浏览器内编辑、技能市场。
- **工作流** — 节点图流程引擎，变量、条件、失败策略、演练，所见即所得画布
  与自然语言起草。
- **定时任务** — 对技能、脚本、工作流、LLM 提示词的 cron 调度。
- **确认队列与审计日志** — 基于风险的决策，破坏性操作不可降级；每次工具调用
  均入审计。
- **安全基线** — 默认仅绑定回环地址，REST 与 WebSocket 均带 token 鉴权，
  key 存系统钥匙串。
- **入口** — CLI（REPL 与单发）、本地 Web 控制台、企微回调。

## 未发布（开发中）

### 一波安全加固

- **组合命令按段分类**，并按宿主平台方言判定——`ls && sudo rm -rf x` 是
  `destructive` 而非 *readonly*；权限引擎的平台取自宿主操作系统。
- **没有绕过 `guard()` 的执行路径**——工作流脚本、定时脚本、控制台 *AI 修复*
  调试运行逐个判定并入审计；声明的风险等级只是下限。
- **`deny` 是最终决定**——"总是允许"规则与夜间窗口不再把显式 deny 转成可确认
  提示；学习到的 allow 规则限定到子命令粒度，且对破坏性命令永不学习。
- **确认至多生效一次**，且仅在待定未过期时有效。
- **默认绑定 `127.0.0.1`**（原为 `0.0.0.0`）。

### 功能批次

- **机器人与机器人群聊** — 自定义人设助手，两到六个机器人共用一个群聊会话，
  头像上传、导出导入、定时群发。
- **子 agent 编排** — 调度中心把执行委托给以工具形态运行的执行 agent；定义
  在 `~/.my-jarvis/subagents/` 的 YAML 中，支持用户覆盖。
- **笔记本** — NotebookLM 式来源工作台，支持来源对话，生成的产物（PPT、HTML、
  文档）可继续为会话。
- **开发区** — 把既有编码 CLI（CodeBuddy、Claude Code、Codex、opencode…）
  作为受管运行驱动，完成推送结果，内嵌真实 PTY 终端。
- **快捷指令** — 两级分类、类型化参数、网页与桌面操作录制、`prompt` 脚本类型。
- **通道** — 企微 AI 机器人长连接，外加 WhatsApp 桥接。
- **精选技能预装** — 首次启动从内置源预装十六个技能。

<div class="grid cards" markdown>

- :material-history: **[完整更新日志](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md)**
  包括修复在内的全部条目。
- :material-tag: **[GitHub Releases](https://github.com/tyr-zhang/my-jarvis/releases)**
  标签与归档。
- :material-help-circle: **[FAQ](faq.zh-CN.md)**
  已知限制，如实说明。

</div>
