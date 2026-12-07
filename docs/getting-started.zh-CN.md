# 快速上手

[English](getting-started.md) · **简体中文**

从干净的代码检出到跑起来的助手大约五分钟；随后依次体验一次对话、一个技能、一个工作流。

## 1. 环境要求

| 要求 | 说明 |
|------|------|
| Python 3.12+ | `python3 --version` |
| macOS 11+ 或 Windows 10+ | 两平台均支持桌面 UI 自动化（macOS 走 JXA/辅助功能，Windows 走 UIA） |
| 模型端点 | 官方 OpenAI，或任意 OpenAI 兼容网关（`OPENAI_BASE_URL`） |
| 可选：`agent-browser` CLI | 仅网页自动化需要 |
| 可选：辅助功能授权 | 仅 macOS 桌面 UI 自动化需要（Windows 无需授权） |

## 2. 安装

```bash
git clone <this-repo> my-jarvis
cd my-jarvis

uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
```

不用 `uv` 时普通 `pip` 等价：

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## 3. 配置模型

API key **绝不**写入配置文件。二选一：

```bash
# a) 环境变量（最简单）
export OPENAI_API_KEY=sk-...

# b) 系统钥匙串（长期运行推荐）
#    控制台：配置 → 模型 → API Key；或命令：
python -c "import keyring; keyring.set_password('my-jarvis','openai_api_key','sk-...')"
```

使用中转网关或私有部署时，设置 `OPENAI_BASE_URL`，或编辑 `~/.my-jarvis/config/jarvis.yaml`：

```yaml
models:
  base_url: "https://your-relay.example.com/v1"
  api_key_env: OPENAI_API_KEY
  model: "gpt-4.1"              # 所有用途共用一个模型
```

验证路由：

```bash
jarvis config                     # 显示生效路由与 key 来源
curl -s -X POST http://127.0.0.1:8080/jarvis/api/config/test-model \
  -H "X-Jarvis-Token: $(jarvis token)"     # 真实往返，max_tokens=1
```

## 4. 启动网关

```bash
.venv/bin/python -m my_jarvis.gateway.app
```

首次启动会创建 `~/.my-jarvis/`（配置模板、权限 `0600` 的 token 文件、空数据库）。网关默认只监听 `127.0.0.1:8080`；局域网访问需显式改 `server.host`，且应放在 TLS + 鉴权代理之后（API 是明文 HTTP + 单一 token）。

## 5. 打开控制台

<http://127.0.0.1:8080/jarvis>，粘贴 `jarvis token` 输出的 token。六个页面：
**工作区 · 技能 · 工作流 · 定时任务 · 审计 · 配置**。

更习惯终端：

```bash
jarvis                        # 交互 REPL（y/n 确认）
jarvis "列出 ~/Downloads 里最大的 5 个文件"
```

写操作会触发确认：REPL 里回 `y`/`n`，控制台点按钮，企微里回卡片。

## 6. 第一个技能

技能是 agent 按需加载的方法论文档。

1. 控制台 → **技能** → *新建技能*。
2. 填 `name`（如 `weekly-report`）、一句话 `description`（说明**何时**使用）、以及 markdown 正文（步骤、注意事项、约定）。
3. 在工作区里说"写本周周报"——agent 在提示词里看到该技能，调用 `use_skill` 后照文档执行。

也可以从 Git 仓库安装（**技能 → 从 Git 仓库创建**）、上传 zip 技能包，或浏览内置技能市场。

## 7. 第一个工作流

工作流是流程：跑什么、什么顺序、哪里必须人工确认。

1. 控制台 → **工作流** → *新建流程*。
2. 画布中点击 **+ 脚本** 添加节点，然后从开始节点右侧圆点拉线到它——连线即建立。在右侧属性面板填脚本内容（如 `df -h | awk 'NR==2{gsub("%","",$5); print $5}'`），风险级保持 `readonly`。
3. 再加一个 **人工** 节点，写上确认说明，让流程走向结束。
4. 先 **运行 → 演练**：只读节点执行，其余跳过。
5. **保存**，然后在工作区说"跑一下磁盘检查"——按描述命中工作流，带确认闸门执行。

不想画图？**新建流程 → 自然语言创建**，一句话描述即可生成草稿节点图，直接打开画布调整。

## 8. 常驻运行

```bash
jarvis install     # macOS launchd：开机自启、崩溃拉起
jarvis status
jarvis uninstall   # 需要卸载时
```

Windows 上可用 NSSM 注册为服务——`jarvis install` 会打印对应命令。

## 数据在哪

```
~/.my-jarvis/
├── config/
│   ├── jarvis.yaml           # 设置（模型、确认、心跳、市场…）
│   └── permissions.yaml      # 权限规则
├── skills/<name>/SKILL.md    # 用户技能（+ 包内附件）
├── workflows/<id>/           # 用户工作流
├── scripts/                  # 旧版单文件脚本（自动适配）
├── market/<source>/          # git 市场克隆
├── jarvis.db                 # 审计、确认队列、工作区、运行记录
├── agent_sessions.db         # 按工作区隔离的对话记忆
├── screenshots/              # ui-agent 截图
├── logs/gateway.log          # 按天滚动（保留 14 天）
└── token                     # 本地 API token（0600）
```

## 常见问题

| 现象 | 原因 / 处理 |
|------|-------------|
| `401 invalid token` | 重启后 token 变了？重新 `jarvis token` 复制。控制台 token 存在 `localStorage`。 |
| 端口 8080 被占用 | `JARVIS_PORT=8888 jarvis status`；或改 `jarvis.yaml` 的 `server.port`（需重启）。 |
| 回复里出现 "Missing credentials" | 环境变量与钥匙串都没有 key。`jarvis config` 看 key 来源。 |
| `agent-browser CLI not installed` | 网页自动化依赖该 CLI；其余功能不受影响。 |
| `ui_click` 提示辅助功能授权 | 给运行网关的终端授予 *系统设置 → 隐私与安全性 → 辅助功能*。 |
| 工作流要确认但没人能点 | 定时/无人值守运行没有审批人；人工节点超时失败，按 `on_failure` 处置。 |
| 控制台界面旧 | 静态资源已带 `no-cache`；若仍异常，查网关日志。 |

## 已知限制

如实说明边界：

- **桌面 UI 自动化**支持 macOS（JXA/辅助功能）与 Windows（UIA，uiautomation）；
  Windows 上文本输入走剪贴板粘贴（会覆盖剪贴板）。
- **单用户、仅本地**。没有多用户鉴权，不要把 8080 暴露到公网。
- **网页自动化**依赖外部 `agent-browser` CLI。
- **企微**需要公网隧道（frp / cloudflared）与钥匙串凭据；卡片按钮未实现（仅文本）。
- **工作流**为无环图（暂不支持循环节点）；人工节点会阻塞该次运行，因此无人值守运行无法自我批准。

## 下一步

- [核心概念](concepts.zh-CN.md) — 工作区 / 技能 / 工作流背后的模型
- [工作流](workflows.zh-CN.md) — 节点逐个参考、条件语义
- [配置](configuration.zh-CN.md) — 全部配置项
