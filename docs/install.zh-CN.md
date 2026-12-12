# 安装

一切都在你的机器上运行——网关、数据库、审计日志。中间没有任何托管服务，
也不需要注册账号。你只需要 git、Python 和一个模型端点。

## 系统要求

| 要求 | 说明 |
|------|------|
| macOS 11+ / Windows 10+ / Linux | 桌面 UI 自动化：macOS（JXA/辅助功能）、Windows（UIA）；Linux 上其余功能均可运行 |
| Python 3.12+ | 一键安装脚本要求 3.12+；项目本身支持 3.10–3.12 |
| git | 安装脚本需要克隆仓库 |
| 模型端点 | 官方 OpenAI，或任意 OpenAI 兼容网关（`OPENAI_BASE_URL`） |
| 可选：`agent-browser` CLI | 仅网页自动化需要 |

## 一键安装

/// tab | macOS / Linux
```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```
///

/// tab | Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.ps1 | iex
```
///

脚本会把仓库克隆到 `~/.my-jarvis-src`，创建虚拟环境，安装依赖，最后打印
控制台地址和本地 API token。

- **更新**：重跑同一命令。
- **卸载**：`curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/uninstall.sh | bash`（Windows 用 `uninstall.ps1`），或见[卸载](#卸载)。

!!! note "先干跑一遍"
    克隆后可用 `bash install.sh --dry-run` 预览脚本行为；脚本短小直白，
    也建议直接读一遍。

## 从源码安装

```bash
git clone https://github.com/tyr-zhang/my-jarvis
cd my-jarvis

uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
```

不用 `uv` 时普通 `pip` 等价：

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## 配置模型

API key **绝不**写入配置文件。二选一：

```bash
# a) 环境变量（最简单）
export OPENAI_API_KEY=sk-...

# b) 系统钥匙串（长期运行推荐）
#    控制台：配置 → 模型 → API Key；或命令：
python -c "import keyring; keyring.set_password('my-jarvis','openai_api_key','sk-...')"
```

使用中转网关或私有部署时，设置 `OPENAI_BASE_URL`，或编辑
`~/.my-jarvis/config/jarvis.yaml`：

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

## 启动

```bash
.venv/bin/python -m my_jarvis.gateway.app   # 前台启动网关
```

首次启动会创建 `~/.my-jarvis/`（配置模板、权限 `0600` 的 token 文件、空数据库）。
网关默认只监听 `127.0.0.1:8080`；改动 `server.host` 之前请先读
[安全模型](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)。

```bash
jarvis                  # 交互 REPL，或：
jarvis "列出 ~/Downloads 里最大的 5 个文件"
```

打开 <http://127.0.0.1:8080/jarvis>，粘贴 `jarvis token` 输出的 token。

## 常驻运行

```bash
jarvis install     # macOS：launchd 启动项（登录自启、崩溃拉起）
jarvis status
```

Windows 上 `jarvis install` 会打印与当前 Python 解释器对应的 NSSM 命令。

## 卸载

```bash
jarvis uninstall   # 移除服务
```

然后删除安装创建的两个目录：

```bash
rm -rf ~/.my-jarvis        # 数据：配置、技能、工作流、数据库
rm -rf ~/.my-jarvis-src    # 克隆的仓库
```

Windows：用 NSSM 移除服务（`jarvis install` 打印过命令），再删除
`%USERPROFILE%\.my-jarvis` 与 `%USERPROFILE%\.my-jarvis-src`。

## 排障

安装相关的问题汇总在 [FAQ](faq.zh-CN.md)。

<div class="grid cards" markdown>

- :material-rocket-launch: **[快速上手](getting-started.zh-CN.md)**
  第一次对话、第一个技能、第一个工作流。
- :material-cog: **[配置](configuration.zh-CN.md)**
  `jarvis.yaml` 与 `permissions.yaml` 的全部配置项。
- :material-shield-check: **[安全模型](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)**
  威胁模型与安全保证。
- :material-help-circle: **[FAQ](faq.zh-CN.md)**
  常见现象与处理。

</div>
