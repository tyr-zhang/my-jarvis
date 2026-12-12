# 快速上手

从干净的代码检出到跑起来的助手大约五分钟；随后依次体验一次对话、一个技能、
一个工作流。安装路径与选项详见[安装](install.zh-CN.md)。

## 环境要求

| 要求 | 说明 |
|------|------|
| Python 3.12+ | `python3 --version` |
| git | 安装脚本需要克隆仓库 |
| macOS 11+ 或 Windows 10+ | 两平台均支持桌面 UI 自动化（macOS 走 JXA/辅助功能，Windows 走 UIA） |
| 模型端点 | 官方 OpenAI，或任意 OpenAI 兼容网关（`OPENAI_BASE_URL`） |
| 可选：`agent-browser` CLI | 仅网页自动化需要 |
| 可选：辅助功能授权 | 仅 macOS 桌面 UI 自动化需要（Windows 无需授权） |

## 1. 安装

一行命令（macOS / Linux；Windows 用 `install.ps1`——见
[安装](install.zh-CN.md#一键安装)）：

```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```

或从源码：

```bash
git clone https://github.com/tyr-zhang/my-jarvis
cd my-jarvis
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
```

安装脚本结束时打印控制台地址与本地 API token。接下来配置它要调用的模型。

## 2. 配置模型

API key **绝不**写入配置文件。二选一：

```bash
# a) 环境变量（最简单）
export OPENAI_API_KEY=sk-...

# b) 系统钥匙串（长期运行推荐）
#    控制台：配置 → 模型 → API Key；或命令：
python -c "import keyring; keyring.set_password('my-jarvis','openai_api_key','sk-...')"
```

使用中转网关或私有部署时，设置 `OPENAI_BASE_URL`，或编辑
`~/.my-jarvis/config/jarvis.yaml`。验证路由：

```bash
jarvis config                     # 显示生效路由与 key 来源
curl -s -X POST http://127.0.0.1:8080/jarvis/api/config/test-model \
  -H "X-Jarvis-Token: $(jarvis token)"     # 真实往返，max_tokens=1
```

## 3. 启动网关

```bash
.venv/bin/python -m my_jarvis.gateway.app
```

首次启动会创建 `~/.my-jarvis/`（配置模板、权限 `0600` 的 token 文件、空数据库）。
网关默认只监听 `127.0.0.1:8080`；局域网访问需显式改 `server.host`，且应放在
TLS + 鉴权代理之后。

## 4. 打开控制台

<http://127.0.0.1:8080/jarvis>，粘贴 `jarvis token` 输出的 token。十一个页面：
**工作区 · 开发区 · 技能 · 快捷指令 · 连接器 · 通道 · 工作流 · 定时任务 · 记忆 ·
审计 · 配置**。

更习惯终端：

```bash
jarvis                        # 交互 REPL（y/n 确认）
jarvis "列出 ~/Downloads 里最大的 5 个文件"
```

写操作会触发确认：REPL 里回 `y`/`n`，控制台点按钮，企微/WhatsApp 里回消息。

## 5. 第一个技能

技能是 agent 按需加载的方法论文档。

1. 控制台 → **技能** → *新建技能*。
2. 填 `name`（如 `weekly-report`）、一句话 `description`（说明**何时**使用）、
   以及 markdown 正文（步骤、注意事项、约定）。
3. 在工作区里说"写本周周报"——agent 在提示词里看到该技能，调用 `use_skill`
   后照文档执行。

也可以从 Git 仓库安装（**技能 → 从 Git 仓库创建**）、上传 zip 技能包，或浏览
内置技能市场。

## 6. 第一个工作流

工作流是流程：跑什么、什么顺序、哪里必须人工确认。

1. 控制台 → **工作流** → *新建流程*。
2. 画布中点击 **+ 脚本** 添加节点，然后从开始节点右侧圆点拉线到它——连线即
   建立。在右侧属性面板填脚本内容（如
   `df -h | awk 'NR==2{gsub("%","",$5); print $5}'`），风险级保持 `readonly`。
3. 再加一个 **人工** 节点，写上确认说明，让流程走向结束。
4. 先 **运行 → 演练**：只读节点执行，其余跳过。
5. **保存**，然后在工作区说"跑一下磁盘检查"——按描述命中工作流，带确认闸门执行。

不想画图？**新建流程 → 自然语言创建**，一句话描述即可生成草稿节点图，直接
打开画布调整。

## 7. 常驻运行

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

常见现象与处理汇总在 [FAQ](faq.zh-CN.md)——token 报错、端口冲突、凭据缺失、
权限授权，以及如实的当前限制清单。

<div class="grid cards" markdown>

- :material-lightbulb: **[核心概念](concepts.zh-CN.md)**
  工作区 / 技能 / 工作流背后的模型。
- :material-sitemap: **[工作流](workflows.zh-CN.md)**
  节点逐个参考、条件语义。
- :material-cog: **[配置](configuration.zh-CN.md)**
  全部配置项。
- :material-chat: **[通道](channels.zh-CN.md)**
  从企微或 WhatsApp 跟 jarvis 说话。

</div>
