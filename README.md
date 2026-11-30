# my jarvis

运行于 macOS / Windows 的私人 AI 助手：自然语言驱动网页操作、软件控制、命令执行，常用操作固化为可编排的流程。

> v3.0 —— 重构：**工作区**（临时会话 / 项目）· **技能**（Claude Code Skill 形态的方法论包，含市场与 Git 更新）· **工作流**（JBPM 风格节点流程）· **定时任务**（技能/脚本/流程/LLM）· **多 Tab 配置** · **4 套界面主题**

- 设计文档：`docs/design/detailed-design.md` · 产品页：`docs/product/index.html`

## 架构一图

```
CLI / Web 管理台 / 企微 ──→ Gateway (127.0.0.1:8787, token 鉴权)
   工作区(临时/项目) · MessageRouter · SQLiteSession(按工作区隔离记忆)
   PermissionEngine · ConfirmQueue · Scheduler(技能/脚本/流程/LLM) · AuditLog
        ──→ 主 Agent jarvis-core  ├ shell-agent ├ browser-agent └ ui-agent
        ──→ 技能（use_skill 按需加载方法论文档）
        ──→ 工作流（节点图执行：脚本/LLM/技能/人工/排他/并行）
SQLite (~/.my-jarvis/) · 滚动日志 · launchd KeepAlive
```

## 五大模块

| 模块 | 说明 |
|------|------|
| **工作区** | 多会话管理，区分**临时会话**（轻量、自动清理）与**项目**（工作目录/项目笔记/固定技能注入上下文）；对话记忆按工作区隔离 |
| **技能** | 只做管理：新建 / 从 Git 仓库创建（浅克隆、自动定位 SKILL.md、记录 commit 可检测更新）/ 上传 zip / 启停 / 删除；另有**技能市场**（builtin/git/local 多源） |
| **工作流** | JBPM 风格流程定义：节点 + 连线。节点类型：脚本 / LLM 推理 / 技能 / 人工任务 / 排他网关 / 并行网关；人工配置，运行入历史 |
| **定时任务** | cron 调度，执行技能 / 脚本 / 工作流 / LLM 推理；结果推送入口，状态与下次执行时间可视化 |
| **配置** | 多 Tab：模型 / 调度与确认 / 权限 YAML / 技能市场 / 界面主题（4 套风格） |

## 快速开始

```bash
# 依赖（Python 3.12+）
uv venv --python /opt/homebrew/bin/python3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"

# 启动 Gateway（首次启动自动初始化 ~/.my-jarvis/ 配置与 token）
export OPENAI_API_KEY=...        # 可选：也可稍后在 Web 配置页把 key 存入钥匙串
.venv/bin/python -m my_jarvis.gateway.app

# CLI 对话（另开终端）
.venv/bin/jarvis                # 交互 REPL（多轮记忆，y/n 确认）
.venv/bin/jarvis "看看下载目录"  # 单发（同步返回回复）
```

- Web 管理台：http://127.0.0.1:8787/web （token 用 `jarvis token` 查看）
  六个页面：**对话**（确认按钮、训练模式入口）· **技能**（SKILL.md markdown 编辑器）· **工作流**（编排/运行/运行历史）· **定时任务**（增删启停+下次执行时间）· **审计历史**（过滤/分页）· **配置**（模型路由/心跳/权限 yaml/热重载）
- 模型配置（Web「配置」页可视化编辑，或直接改 `~/.my-jarvis/config/jarvis.yaml`）：
  ```yaml
  models:
    base_url: "https://your-relay.example.com/v1"   # 留空则用官方端点或 OPENAI_BASE_URL
    api_key_env: OPENAI_API_KEY
    strong: { model: "hy4" }     # 跑 agent 的强模型
    light:  { model: "hy3" }     # 轻量模型（可单独覆盖 base_url，实现多网关路由）
  ```
  **API Key 三个来源**（依次回落）：`api_key_env` 指定的环境变量 → `OPENAI_API_KEY` 环境变量 → **系统钥匙串**（Web 配置页填入即存入 Keychain，不落任何文件）。配置页可一键**测试连接**（max_tokens=1 真实请求），保存后热重载即时生效。

## 技能 + 工作流体系（v2.1 核心——概念分野）

| | 技能 Skill | 工作流 Workflow |
|---|---|---|
| 本质 | **方法论文档**（Claude Code Skill 形态） | **可执行编排** |
| 形态 | `SKILL.md`（frontmatter: name/description/triggers/status + markdown 正文 + 可选附件） | `manifest.yaml` steps |
| 执行 | agent 对话中 `use_skill` 按需加载指引 → 用常规工具照做（**灵活适应情境**，权限引擎全程管控） | runner 顺序/并行/分支执行（**精确重放**，转正后免确认） |
| 适用 | 教做法：整理下载的正确姿势、写周报的步骤 | 固化流程：每日巡检、单条固化命令 |
| 管理 | 管理台技能页（markdown 编辑器 + **技能市场** + zip 上传 + 附件管理）/ `jarvis skills list` · `jarvis market list/install/refresh` | 管理台工作流页（编排/运行/历史）/ `jarvis workflows list` |

工作流步骤类型：`inline`（内联命令，单条固化命令=单步工作流）· `agent`（LLM，带权限上下文）· `confirm`（人工闸门）· `if`（条件分支）· `parallel`（并行）· `entry`（legacy 单文件）；数据流 `{{params.x}}`/`{{steps.y.output}}`；失败策略 abort/continue/notify；**每次运行入历史**；`on.schedule` 触发器内聚。
v2.0 的 exec 单动作与 v1.1 单脚本在加载期自动合成为单步 inline 工作流。

### 技能市场与技能包

技能是**完整方法论包**：`SKILL.md`（frontmatter + 正文）+ 附件（`scripts/` 可执行辅助脚本、`references/` 参考资料，正文可引用，agent 可 cat）。

- **市场源**（配置页/`jarvis.yaml skill_market.sources` 可管理）：`builtin`（随包示例）；`git`（技能仓库，浅克隆缓存到 `~/.my-jarvis/market/<name>/`，点「刷新」同步）；`local`（本地目录直读）。默认内置 anthropic-skills（官方技能仓库：docx/pdf/xlsx 等 21 个）与 superpowers 两个公共市场，可增删自定义
- **市场操作**：技能页「技能市场」面板浏览（含已装标记）→ 安装/更新（frontmatter 记录来源可溯源）/ 卸载；市场扫描支持 `skills/<name>/SKILL.md` 嵌套布局
- **自定义上传**：技能页「上传技能包 (zip)」——zip 根（或唯一顶层目录）须含 SKILL.md，附件随包入库；解包带安全校验（拒路径穿越/symlink/超限）
- **附件管理**：技能编辑器内上传/删除附件文件（防越界）

**三条训练路径：**

| 路径 | 做法 |
|------|------|
| 对话训练 | 对话页「训练新 SOP」→ 描述流程 → jarvis 逐步执行并自动调用 `propose_sop` 沉淀（转正为工作流） |
| 会话提炼 | 对话页「把本会话固化为 SOP」→ 从审计库提取执行成功的命令 → 多步候选 → 转正为工作流 |
| 手动编排 | 工作流页表单编排 → 演练（readonly 实跑、写类与 agent 跳过）→ 转正 → 免确认重放；技能页写 SKILL.md 方法论 |

**生命周期：** candidate（无执行权限）→ 演练 → 转正 active（注册为 function tool，agent 命中优先）→ 可禁用/升级版本/查看运行历史。v1.1 的 SOP/单脚本数据自动分类迁移（有 steps → 工作流；单命令 → 技能）。

## CLI 命令一览

```
jarvis                          # 交互 REPL（exit 退出）
jarvis "任务文本"                # 单发，同步返回回复
jarvis status                   # 运行状态（版本/待确认/SOP/定时任务）
jarvis token                    # 打印本地 API token
jarvis scripts list             # 技能+工作流统一列表
jarvis skills list              # 技能（SKILL.md 方法论）列表
jarvis workflows list           # 工作流列表
jarvis runs <workflow_id>       # 工作流运行历史
jarvis scripts promote <id>     # 启用/转正
jarvis scripts disable <id>     # 禁用
jarvis candidates list          # 候选（含步骤预览）
jarvis candidates promote <cid> # 候选转正
jarvis confirm list             # 待确认队列
jarvis confirm decide <id> approve|reject
jarvis schedule list
jarvis schedule add "0 8 * * *" "agent:今日简报"   # 定时跑提示词
jarvis schedule add "0 9 * * *" cleanup_downloads  # 定时跑技能/工作流
jarvis schedule rm|toggle <id>
jarvis install                  # launchd 常驻（开机自启 + 崩溃拉起）
jarvis uninstall
```

## 核心机制

### 权限引擎（`~/.my-jarvis/config/permissions.yaml`）

三层求值，先命中先停：`rules`（精确命令/路径/脚本规则）→ `categories`（readonly=allow / write=confirm / destructive=confirm且不可降级）→ `default=confirm`。
深夜时间窗自动收紧；未识别命令一律按写操作确认。**所有工具调用全量审计**（判定、命中规则、退出码、耗时；管理台可过滤查询）。

### 确认闭环

写/破坏性操作挂起等待批准（CLI 交互 y/n、管理台按钮、企微卡片），批准→执行→done，拒绝/超时→rejected，后台每分钟扫描过期。挂起的是工具调用快照，不阻塞其他会话。

### 多轮会话记忆

每个入口会话绑定 Agents SDK `SQLiteSession`（`~/.my-jarvis/agent_sessions.db`），跨轮上下文自动延续；长期偏好由 `save_memory` 工具写入 `memory.json` 并注入系统提示词。

### 定时任务与心跳

`jarvis schedule add` 或管理台增删（agent 提示词或 SOP 两种目标，显示下次执行时间）；`jarvis.yaml` 的 `heartbeat` 段开启每日简报类推送。

### macOS UI 自动化

- `run_applescript`：应用 AppleScript 字典（最高效）
- `ui_inspect` / `ui_click` / `ui_type`：System Events 元素树（需在 系统设置→隐私与安全性→辅助功能 为运行 Gateway 的终端授权）
- `take_screenshot`：截图留证
- Windows 侧 UIA 适配为后续计划，工具会如实提示

### 浏览器操作

依赖外部 CLI（`agent-browser` 探索、`playwright-cli` 固化重放），未安装时返回明确指引；`solidify_browser` 可将成功操作序列沉淀为候选 SOP。

## 企微接入（可选）

凭据写入 keyring，回调经 frp/cloudflared 隧道转发到 `/wecom/callback`：

```bash
python -c "import keyring; keyring.set_password('my-jarvis','my-jarvis/wecom/corp_id','<corpid>')"
# 同理写入 secret / callback_token / aes_key
```

## 部署与运维

- 常驻：`jarvis install`（launchd LaunchAgent，KeepAlive；Windows 用 NSSM，命令见输出）
- 日志：`~/.my-jarvis/logs/gateway.log`（按天滚动保留 14 天）+ `launchd.out.log`
- 数据：`~/.my-jarvis/`（jarvis.db 审计/队列/运行历史、agent_sessions.db 会话、memory.json、skills/ 与 workflows/ 用户目录、scripts/ legacy）
- 配置热重载：管理台配置页保存后即生效（权限/模型/SOP 注册表）；端口与心跳需重启
- 健康：`jarvis status`

## 测试

```bash
.venv/bin/python -m pytest tests/ -q          # 单元测试（无需 API key）
JARVIS_E2E=1 .venv/bin/python -m pytest tests/e2e/ -v   # 真实 LLM 回归（需 key）
```

## 目录

- `my_jarvis/gateway/` — Gateway（消息路由/权限引擎/确认队列/调度器/审计/会话/部署/日志）
- `my_jarvis/agent/` — 主 agent + shell/browser/ui 三底座子 agent
- `my_jarvis/tools/` — 统一执行底座（ExecSpec + exec_guarded 结果审计）+ UI/浏览器/shell/流程沉淀/记忆工具
- `my_jarvis/skills/` — 技能注册器（SKILL.md 解析/CRUD/提示词注入/use_skill 工具）
- `my_jarvis/workflow/` — 工作流注册器 + 执行器（编排/运行历史/触发器）
- `skills/` — 内置示例技能（organize-downloads 方法论）
- `my_jarvis/scripts/` — 兼容门面（技能+工作流统一加载，供 agent 工具注册）
- `my_jarvis/entrances/` — CLI / Web / 企微适配
- `my_jarvis/platform/` — PlatformAdapter（macOS/Windows 差异）
- `my_jarvis/webui/` — 多页管理台（哈希路由 SPA，无框架依赖）
- `scripts/` — 内置 SOP/脚本（cleanup_downloads）
