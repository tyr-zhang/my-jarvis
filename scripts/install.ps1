# my-jarvis 一键安装脚本（Windows PowerShell）
#
# 安装： irm https://github.com/tyr-zhang/my-jarvis/raw/main/scripts/install.ps1 | iex
# 更新： 同一命令重跑
# 卸载： irm https://github.com/tyr-zhang/my-jarvis/raw/main/scripts/uninstall.ps1 | iex

$ErrorActionPreference = "Stop"
$Repo = "https://github.com/tyr-zhang/my-jarvis"
$InstallDir = "$env:USERPROFILE\.my-jarvis-src"

function Say($msg) { Write-Host "[jarvis] $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "  OK $msg" -ForegroundColor Green }
function Fail($msg) { Write-Host "  FAIL $msg" -ForegroundColor Red; exit 1 }

Write-Host ""
Say "安装 my-jarvis — 私人 AI 助手（本地优先）"
Write-Host ""

# ── 前置检查 ──
try { $ver = (python --version 2>&1 | Out-String).Trim() } catch { $ver = "" }
if ($ver -notmatch "Python (\d+)\.(\d+)") { Fail "缺少 Python 3.12+（未检测到 python）。https://python.org 下载安装" }
$major = [int]$Matches[1]; $minor = [int]$Matches[2]
if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 12)) { Fail "需要 Python 3.12+（当前 $ver）" }
$Python = "python"
Ok "Python: $ver"

# ── 克隆 / 更新 ──
# 支持多次重复安装：fetch + reset --hard 强制对齐 origin（浅克隆下 git pull --ff-only 易失败），
# 仍失败则删除后重新克隆。.venv 在 .gitignore 内，更新不破坏已装依赖。
if (Test-Path "$InstallDir\.git") {
  Say "更新已有安装 ($InstallDir)"
  Push-Location $InstallDir
  git fetch origin --quiet
  if ($LASTEXITCODE -eq 0) {
    git reset --hard "origin/$(git rev-parse --abbrev-ref HEAD)" --quiet
  }
  $updated = ($LASTEXITCODE -eq 0)
  Pop-Location
  if (-not $updated) {
    Say "更新失败，重新克隆"
    Remove-Item -Recurse -Force $InstallDir -ErrorAction SilentlyContinue
    git clone --depth 1 $Repo $InstallDir
    if ($LASTEXITCODE -ne 0) { Fail "克隆失败，检查网络" }
  }
} else {
  Say "克隆仓库到 $InstallDir"
  git clone --depth 1 $Repo $InstallDir
  if ($LASTEXITCODE -ne 0) { Fail "克隆失败，检查网络" }
}
Push-Location $InstallDir
Ok "代码就绪"

# ── 环境 ──
if (!(Test-Path .venv)) {
  Say "创建虚拟环境"
  & $Python -m venv .venv
}
Say "安装依赖（1-2 分钟）…"
& .venv\Scripts\pip.exe install --quiet -e .
if ($LASTEXITCODE -ne 0) { Fail "依赖安装失败（pip exit $LASTEXITCODE）。需 Python 3.12+，检查网络后重试" }
Ok "依赖安装完成"

# ── 首次启动 ──
Say "首次启动，生成配置与 Token…"
$proc = Start-Process -FilePath .venv\Scripts\python.exe -ArgumentList "-m","my_jarvis.gateway.app" -PassThru -WindowStyle Hidden -RedirectStandardOutput "$env:TEMP\jarvis-install.log" -RedirectStandardError "$env:TEMP\jarvis-install-err.log"
$token = ""
$deadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $deadline) {
  if ($proc.HasExited -and $proc.ExitCode -ne 0) {
    $err = Get-Content "$env:TEMP\jarvis-install-err.log" -ErrorAction SilentlyContinue | Select-Object -Last 15
    Fail "Gateway 启动失败（exit $($proc.ExitCode)）：`n$err"
  }
  $t = & .venv\Scripts\jarvis.exe token
  if ($t -and $t -match "^[0-9a-f]{32,}$") { $token = $t; break }
  Start-Sleep -Milliseconds 800
}
if (-not $token) { Fail "Token 生成超时，查看日志：$env:TEMP\jarvis-install-err.log" }
try { $proc.Kill() } catch {}
Ok "Token: $token"

# ── 局域网 IP ──
$LAN_IP = (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -ne "127.0.0.1" } | Select-Object -First 1).IPAddress

Write-Host ""
Say "========================================"
Say "安装完成！"
Write-Host ""
Write-Host "  Token:   $token"
Write-Host ""
Write-Host "  下一步："
Write-Host "  1. 启动:  $InstallDir\.venv\Scripts\python.exe -m my_jarvis.gateway.app"
Write-Host "  2. 打开:  http://127.0.0.1:8080/jarvis"
if ($LAN_IP) { Write-Host "  局域网:  http://${LAN_IP}:8080/jarvis" }
Write-Host ""
Write-Host "  Token 也可用命令查看:  $InstallDir\.venv\Scripts\jarvis.exe token"
Write-Host ""
Write-Host "  常用命令:"
Write-Host "    jarvis               进入 REPL"
Write-Host "    jarvis status        查看网关状态"
Write-Host "    jarvis shortcuts list     快捷指令"
Write-Host "    jarvis schedule add <cron> <kind> <target>"
Write-Host ""
Write-Host "  配置文件在 %USERPROFILE%\.my-jarvis\config\jarvis.yaml"
Write-Host "  局域网访问：将 server.host 改为 0.0.0.0"
Write-Host ""
Write-Host "========================================"
Write-Host ""
Pop-Location
