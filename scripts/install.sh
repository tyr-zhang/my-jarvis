#!/usr/bin/env bash
# my-jarvis 一键安装脚本（macOS / Linux）
#
# 安装：  curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
# 更新：  同一命令重跑
# 卸载：  curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/uninstall.sh | bash
# 服务：  bash scripts/install.sh --service（安装 launchd，仅 macOS）

set -euo pipefail

REPO="https://github.com/tyr-zhang/my-jarvis"
INSTALL_DIR="$HOME/.my-jarvis-src"
DRY_RUN="${1:-}"
GREEN='\033[0;32m'; BLUE='\033[0;34m'; RED='\033[0;31m'; NC='\033[0m'
say()  { echo -e "${BLUE}[jarvis]${NC} $1"; }
ok()   { echo -e "${GREEN}  ✓ $1${NC}"; }
err()  { echo -e "${RED}  ✘ $1${NC}"; exit 1; }

echo ""
say "安装 my-jarvis — 私人 AI 助手（本地优先）"
echo ""

# ── 前置检查 ──
[ "$DRY_RUN" = "--dry-run" ] && { say "干跑模式（不实际执行）"; exit 0; }

if ! command -v git >/dev/null 2>&1; then
  err "缺少 git。请先安装：xcode-select --install"
fi

PYTHON=""
for c in python3.12 python3.13 python3 python3.11; do
  if command -v $c >/dev/null 2>&1; then
    ver=$($c --version 2>&1 | awk '{print $2}')
    major=${ver%%.*}; minor=${ver#*.}; minor=${minor%%.*}
    if [ "$major" -ge 3 ] && [ "$minor" -ge 12 ]; then PYTHON=$c; break; fi
  fi
done
[ -z "$PYTHON" ] && err "需要 Python 3.12+（当前未找到）。https://python.org 下载安装"
ok "Python: $($PYTHON --version)"

# ── 克隆 / 更新 ──
# 支持多次重复安装：fetch + reset --hard 强制对齐 origin（浅克隆下 git pull --ff-only 易失败），
# 仍失败则删除后重新克隆。.venv 在 .gitignore 内，更新不破坏已装依赖。
if [ -d "$INSTALL_DIR/.git" ]; then
  say "更新已有安装 ($INSTALL_DIR)"
  if (cd "$INSTALL_DIR" && git fetch origin --quiet && git reset --hard "origin/$(git rev-parse --abbrev-ref HEAD)" --quiet); then :; else
    say "更新失败，重新克隆"
    rm -rf "$INSTALL_DIR"
    git clone --depth 1 "$REPO" "$INSTALL_DIR" || err "克隆失败，检查网络"
  fi
else
  say "克隆仓库到 $INSTALL_DIR"
  git clone --depth 1 "$REPO" "$INSTALL_DIR" || err "克隆失败，检查网络"
fi
cd "$INSTALL_DIR"
ok "代码就绪"

# ── 环境安装 ──
if [ ! -d .venv ]; then
  say "创建虚拟环境 (.venv)"
  $PYTHON -m venv .venv || err "创建 venv 失败"
fi

if command -v uv >/dev/null 2>&1; then
  uv pip install -p .venv/bin/python -e . 2>/dev/null && ok "依赖安装完成 (uv)" || err "依赖安装失败"
else
  .venv/bin/pip install --quiet -e . 2>/dev/null && ok "依赖安装完成 (pip)" || err "依赖安装失败，试试: $PYTHON -m venv .venv && .venv/bin/pip install -e ."
fi

# ── 首次启动（生成 token / config）──
say "首次启动，生成配置与 Token…"
.venv/bin/python -m my_jarvis.gateway.app >/dev/null 2>&1 &
GW_PID=$!
sleep 4
TOKEN=$(.venv/bin/jarvis token)
kill $GW_PID 2>/dev/null || true
ok "Token: $TOKEN"

# ── agent-pwd：凭据代理与 jarvis 保险库 ──
# 主密码使用上面的 jarvis token，与密码管理自动解锁保持一致。
# 幂等：已有 agent-pwd 不重复安装；服务/保险库初始化失败不阻断 my-jarvis 安装。
say "配置 agent-pwd 与 jarvis 保险库…"
find_agent_pwd() {
  local p
  p="$(command -v agent-pwd 2>/dev/null || true)"
  case "$p" in
    /*) if [ -x "$p" ]; then echo "$p"; return 0; fi ;;
  esac
  for p in "$HOME/.local/bin/agent-pwd" "/usr/local/bin/agent-pwd" "/opt/homebrew/bin/agent-pwd"; do
    if [ -x "$p" ]; then echo "$p"; return 0; fi
  done
  return 1
}
AGENT_PWD_BIN="$(find_agent_pwd || true)"
if [ -z "$AGENT_PWD_BIN" ]; then
  # agent-pwd 的一键安装脚本已挪到其仓库 scripts/ 目录（旧路径 main/install.sh 已 404）。
  # 仅真的找不到二进制时才下载；已安装包存在时绝不重复执行，以免安装器报错。
  if ! curl -fsSL https://raw.githubusercontent.com/tyr-zhang/agent-password/main/scripts/install.sh | bash; then
    say "agent-pwd 安装脚本执行失败；继续检查本地是否已有 agent-pwd"
  fi
  AGENT_PWD_BIN="$(find_agent_pwd || true)"
fi
if [ -z "$AGENT_PWD_BIN" ]; then
  say "未找到 agent-pwd（密码管理暂不可用）；可稍后执行 agent-pwd 技能中的安装命令"
else
  "$AGENT_PWD_BIN" service install >/dev/null 2>&1 \
    || say "agent-pwd 服务安装未完成（可能已安装）；可稍后执行：agent-pwd service install"
  # 只有明确解析成功且 jarvis 未初始化时才执行 init；vault list 失败 / daemon 未就绪时
  # 绝不盲目 init（对已初始化或未支持的 CLI 会报错，导致整个安装脚本失败）。
  VAULT_JSON="$("$AGENT_PWD_BIN" vault list 2>/dev/null)" || VAULT_JSON=""
  VAULT_STATE="unknown"
  if [ -n "$VAULT_JSON" ]; then
    VAULT_STATE="$(printf '%s' "$VAULT_JSON" | "$PYTHON" -c 'import json,sys
try:
    d = json.loads(sys.stdin.read())
    v = d.get("vaults", []) if isinstance(d, dict) else d
    if not isinstance(v, list):
        print("unknown")
    else:
        print("initialized" if any(isinstance(x, dict) and x.get("name") == "jarvis" and x.get("initialized") for x in v) else "uninitialized")
except Exception:
    print("unknown")' 2>/dev/null || echo unknown)"
  fi
  case "$VAULT_STATE" in
    initialized)
      ok "agent-pwd 就绪，jarvis 保险库已初始化" ;;
    uninitialized)
      if "$AGENT_PWD_BIN" init --vault jarvis --password "$TOKEN" >/dev/null 2>&1; then
        ok "agent-pwd 就绪，jarvis 保险库已初始化（主密码与 jarvis token 一致）"
      else
        say "jarvis 保险库初始化未完成；可稍后执行：agent-pwd init --vault jarvis --password \"$TOKEN\""
      fi
      ;;
    *)
      say "无法读取 agent-pwd 保险库状态（daemon 可能未启动）；可稍后执行：agent-pwd service install && agent-pwd init --vault jarvis" ;;
  esac
fi

# ── 可选：安装系统服务 ──
if [ "${1:-}" = "--service" ]; then
  if [[ "$OSTYPE" == "darwin"* ]]; then
    .venv/bin/jarvis install && ok "launchd 服务已安装（开机自启）"
  else
    say "Linux：请手动设置 systemd unit"
  fi
fi

echo ""
say "════════════════════════════════════════════"
say "安装完成！"
echo ""
echo "  Token:   $TOKEN"
echo ""
echo "  下一步："
echo "  1. 启动：  $INSTALL_DIR/.venv/bin/python -m my_jarvis.gateway.app"
echo "  2. 打开:   http://127.0.0.1:8080/jarvis"
echo ""
echo "  Token 也可用命令查看:  $INSTALL_DIR/.venv/bin/jarvis token"
echo ""
echo "  常用命令:"
echo "    jarvis              进入 REPL"
echo "    jarvis status       查看网关状态"
echo "    jarvis shortcuts list    快捷指令"
echo "    jarvis schedule add <cron> <kind> <target>"
echo ""
echo "  配置文件在 ~/.my-jarvis/config/jarvis.yaml"
echo "  默认只监听本机。确需局域网访问时把 server.host 改为 0.0.0.0，"
echo "  并放在 TLS + 鉴权代理之后（API 是明文 HTTP + 单一 token）"
echo ""
echo "════════════════════════════════════════════"
echo ""
