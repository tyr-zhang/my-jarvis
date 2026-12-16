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

# ── agent-pwd：凭据代理与 jarvis 保险库 ──
# 主密码使用上面的 jarvis token，与密码管理自动解锁保持一致。
# 幂等：已有 agent-pwd 不重复安装；jarvis 已初始化时不重置主密码。
Say "配置 agent-pwd 与 jarvis 保险库…"
$agentPwd = $null
$cmd = Get-Command agent-pwd -ErrorAction SilentlyContinue
if ($cmd) { $agentPwd = $cmd.Source }
if (-not $agentPwd) {
  # agent-pwd 的一键安装脚本已挪到其仓库 scripts/ 目录（旧路径 main/install.ps1 已 404）。
  Invoke-RestMethod https://raw.githubusercontent.com/tyr-zhang/agent-password/main/scripts/install.ps1 | Invoke-Expression
  $cmd = Get-Command agent-pwd -ErrorAction SilentlyContinue
  if ($cmd) { $agentPwd = $cmd.Source }
}
if (-not $agentPwd -and (Test-Path "$env:LOCALAPPDATA\Programs\agent-pwd\agent-pwd.exe")) {
  $agentPwd = "$env:LOCALAPPDATA\Programs\agent-pwd\agent-pwd.exe"
}
if (-not $agentPwd) { Fail "未找到 agent-pwd 可执行文件；请检查安装脚本输出" }
& $agentPwd service install 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
  Say "agent-pwd 服务安装未完成；可稍后执行：agent-pwd service install"
}
$vaultList = & $agentPwd vault list 2>$null | & .venv\Scripts\python.exe -c "import json,sys; d=json.load(sys.stdin); print('1' if any(v.get('name') == 'jarvis' and v.get('initialized') for v in d.get('vaults', [])) else '0')"
if ($LASTEXITCODE -ne 0) { Fail "无法读取 agent-pwd 保险库状态" }
if ($vaultList.Trim() -ne "1") {
  & $agentPwd init --vault jarvis --password $token 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) { Fail "jarvis 保险库初始化失败；请检查 agent-pwd daemon 后重试" }
}
Ok "agent-pwd 就绪，jarvis 保险库已初始化（主密码与 jarvis token 一致）"

Write-Host ""
Say "========================================"
Say "安装完成！"
Write-Host ""
Write-Host "  Token:   $token"
Write-Host ""
Write-Host "  下一步："
Write-Host "  1. 启动:  $InstallDir\.venv\Scripts\python.exe -m my_jarvis.gateway.app"
Write-Host "  2. 打开:  http://127.0.0.1:8080/jarvis"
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
Write-Host "  默认只监听本机。确需局域网访问时把 server.host 改为 0.0.0.0，"
Write-Host "  并放在 TLS + 鉴权代理之后（API 是明文 HTTP + 单一 token）"
Write-Host ""
Write-Host "========================================"
Write-Host ""
Pop-Location
