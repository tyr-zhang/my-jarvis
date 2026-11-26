# my jarvis

运行于 macOS / Windows 的私人 AI 助手：自然语言驱动网页操作、软件控制、命令执行，常用操作固化为免确认脚本。

> v1.0 —— 完整产品交付：多轮会话记忆 · 权限引擎与确认闭环 · 脚本飞轮（沉淀→审核→转正）· 定时任务与心跳 · Web 控制台 · launchd 常驻

- 设计文档：`docs/architecture/gateway.md`（决策清单）· `docs/design/detailed-design.md`（详细设计 + v1.0 实现对照）
- 产品页：`docs/product/index.html`

## 架构一图

```
CLI / Web 控制台 / 企微 ──→ Gateway (127.0.0.1:8787, token 鉴权)
   MessageRouter · SQLiteSession(多轮记忆) · PermissionEngine
   ConfirmQueue(闭环流转) · Scheduler(cron+心跳+过期扫描) · AuditLog
        ──→ 主 Agent jarvis-core (意图分发, 脚本命中优先)
              ├ shell-agent  (run_command / make_candidate)
              ├ browser-agent(browser_explore / solidify_browser)
              └ ui-agent     (run_applescript / ui_inspect / ui_click / ui_type / 截图)
        ──→ 固化脚本 function tools (免确认重放)
SQLite (~/.my-jarvis/) · 滚动日志 · launchd KeepAlive
```

## 快速开始

```bash
# 依赖（Python 3.12+）
uv venv --python /opt/homebrew/bin/python3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"

# 启动 Gateway（首次启动自动初始化 ~/.my-jarvis/ 配置与 token）
export OPENAI_API_KEY=...        # agent 对话必需；key 只从环境变量读取
.venv/bin/python -m my_jarvis.gateway.app

# CLI 对话（另开终端）
.venv/bin/jarvis                # 交互 REPL（多轮记忆，y/n 确认）
.venv/bin/jarvis "看看下载目录"  # 单发（同步返回回复）
```

- Web 控制台：http://127.0.0.1:8787/web （token 用 `jarvis token` 查看）
- 自定义模型网关（中转/代理/私有部署）：编辑 `~/.my-jarvis/config/jarvis.yaml`
  ```yaml
  models:
    base_url: "https://your-relay.example.com/v1"   # 留空则用官方端点或 OPENAI_BASE_URL
    api_key_env: OPENAI_API_KEY
    strong: { model: "hy4" }     # 跑 agent 的强模型
    light:  { model: "hy3" }     # 轻量模型（可单独覆盖 base_url，实现多网关路由）
  ```

## CLI 命令一览

```
jarvis                          # 交互 REPL（exit 退出）
jarvis "任务文本"                # 单发，同步返回回复
jarvis status                   # 运行状态（版本/待确认/脚本/定时任务）
jarvis token                    # 打印本地 API token
jarvis scripts list             # 固化脚本清单
jarvis scripts promote <id>     # 启用/转正脚本
jarvis scripts disable <id>     # 禁用脚本
jarvis candidates list          # 候选模板（含脚本内容预览）
jarvis candidates promote <cid> # 候选转正 → 成为免确认脚本
jarvis confirm list             # 待确认队列
jarvis confirm decide <id> approve|reject
jarvis schedule list
jarvis schedule add "0 8 * * *" "agent:今日简报"   # 定时跑提示词
jarvis schedule add "0 9 * * *" cleanup_downloads  # 定时跑脚本
jarvis schedule rm|toggle <id>
jarvis install                  # launchd 常驻（开机自启 + 崩溃拉起）
jarvis uninstall
```

## 核心机制

### 权限引擎（`~/.my-jarvis/config/permissions.yaml`）

三层求值，先命中先停：`rules`（精确命令/路径/脚本规则）→ `categories`（readonly=allow / write=confirm / destructive=confirm且不可降级）→ `default=confirm`。
深夜时间窗自动收紧；未识别命令一律按写操作确认。**所有工具调用全量审计**（SQLite，Web 台可查）。

### 确认闭环

写/破坏性操作挂起等待批准（CLI 交互 y/n、Web 台按钮、企微卡片），批准→执行→done，拒绝/超时→rejected，后台每分钟扫描过期。挂起的是工具调用快照，不阻塞其他会话。

### 脚本飞轮

```
任务成功 → make_candidate 沉淀候选（无执行权限）
  → Web 台 / jarvis candidates promote 审核
  → 转正为 active 脚本（manifest 声明权限范围，免确认重放）
  → 命中即优先（主 agent 提示词注入脚本清单）
```

内置示例：`cleanup_downloads`（整理下载目录，默认 dry_run 演练）。

### 多轮会话记忆

每个入口会话绑定 Agents SDK `SQLiteSession`（`~/.my-jarvis/agent_sessions.db`），跨轮上下文自动延续；长期偏好由 `save_memory` 工具写入 `memory.json` 并注入系统提示词。

### 定时任务与心跳

`jarvis schedule add` 随时增删（agent 提示词或脚本两种目标）；`jarvis.yaml` 的 `heartbeat` 段开启每日简报类推送（如每天 08:00 汇总）。

### macOS UI 自动化

- `run_applescript`：应用 AppleScript 字典（最高效）
- `ui_inspect` / `ui_click` / `ui_type`：System Events 元素树（需在 系统设置→隐私与安全性→辅助功能 为运行 Gateway 的终端授权）
- `take_screenshot`：截图留证
- Windows 侧 UIA 适配为后续计划，工具会如实提示

### 浏览器操作

依赖外部 CLI（`agent-browser` 探索、`playwright-cli` 固化重放），未安装时返回明确指引；`solidify_browser` 可将成功操作序列沉淀为候选脚本。

## 企微接入（可选）

凭据写入 keyring，回调经 frp/cloudflared 隧道转发到 `/wecom/callback`：

```bash
python -c "import keyring; keyring.set_password('my-jarvis','my-jarvis/wecom/corp_id','<corpid>')"
# 同理写入 secret / callback_token / aes_key
```

## 部署与运维

- 常驻：`jarvis install`（launchd LaunchAgent，KeepAlive；Windows 用 NSSM，命令见输出）
- 日志：`~/.my-jarvis/logs/gateway.log`（按天滚动保留 14 天）+ `launchd.out.log`
- 数据：`~/.my-jarvis/`（jarvis.db 审计/队列、agent_sessions.db 会话、memory.json、scripts/ 用户脚本）
- 健康：`jarvis status`

## 测试

```bash
.venv/bin/python -m pytest tests/ -q          # 单元测试（无需 API key）
JARVIS_E2E=1 .venv/bin/python -m pytest tests/e2e/ -v   # 真实 LLM 回归（需 key）
```

## 目录

- `my_jarvis/gateway/` — Gateway（消息路由/权限引擎/确认队列/调度器/审计/会话/部署/日志）
- `my_jarvis/agent/` — 主 agent + shell/browser/ui 三底座子 agent
- `my_jarvis/tools/` — 统一执行底座（ExecSpec）+ 权限 guard + UI/浏览器/shell/记忆工具
- `my_jarvis/scripts/` — 脚本注册器（manifest → function tool，用户目录优先）
- `my_jarvis/entrances/` — CLI / Web / 企微适配
- `my_jarvis/platform/` — PlatformAdapter（macOS/Windows 差异）
- `my_jarvis/webui/` — 内置 Web 控制台（单文件，无框架依赖）
- `scripts/` — 内置固化脚本（cleanup_downloads）
