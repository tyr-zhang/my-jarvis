#!/usr/bin/env bash
# my-jarvis 完全卸载脚本（macOS / Linux）
#
# 卸载： curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/uninstall.sh | bash

set -uo pipefail
INSTALL_DIR="$HOME/.my-jarvis-src"
DATA_DIR="$HOME/.my-jarvis"
say() { echo "[jarvis] $1"; }
ok()  { echo "  ✓ $1"; }

echo ""
say "卸载 my-jarvis"
echo ""

# 1. launchd 服务（macOS）
if [[ -d "$INSTALL_DIR/.venv" ]]; then
  say "卸载 launchd 服务（如有）…"
  "$INSTALL_DIR/.venv/bin/jarvis" uninstall 2>/dev/null || true
fi

# 2. 停止 Gateway 进程
say "停止运行中的 Gateway 进程…"
pkill -f "my_jarvis.gateway.app" 2>/dev/null && ok "已终止" || true

# 3. 安装源（含 venv）
if [[ -d "$INSTALL_DIR" ]]; then
  say "删除安装目录 $INSTALL_DIR"
  rm -rf "$INSTALL_DIR" && ok "安装目录已删除"
fi

# 4. 用户数据（配置/Token/数据库/技能/工作流…）—— 需确认
if [[ -d "$DATA_DIR" ]]; then
  ans=""
  if [[ -t 0 ]]; then
    read -p "删除所有用户数据 $DATA_DIR（配置/Token/数据库/技能/工作流）？此操作不可恢复 (y/N) " ans
  fi
  if [[ "$ans" =~ ^[yY] ]]; then
    rm -rf "$DATA_DIR" && ok "用户数据已删除"
  else
    say "保留用户数据；如需彻底删除：rm -rf $DATA_DIR"
  fi
fi

echo ""
say "卸载完成。"
echo ""
