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
# 幂等：已有 agent-pwd 不重复安装；服务/保险库初始化失败不阻断 my-jarvis 安装。
Say "配置 agent-pwd 与 jarvis 保险库…"
function Find-AgentPwd {
  $c = Get-Command agent-pwd -ErrorAction SilentlyContinue
  if ($c -and $c.Source -and (Test-Path $c.Source)) { return $c.Source }
  foreach ($p in @(
    "$env:LOCALAPPDATA\Programs\agent-pwd\agent-pwd.exe",
    "$env:USERPROFILE\.local\bin\agent-pwd.exe",
    "$env:USERPROFILE\.local\bin\agent-pwd"
  )) {
    if (Test-Path $p) { return $p }
  }
  return $null
}
$agentPwd = Find-AgentPwd
if (-not $agentPwd) {
  # agent-pwd 的一键安装脚本已挪到其仓库 scripts/ 目录（旧路径 main/install.ps1 已 404）。
  # 仅真的找不到二进制时才下载；已安装包存在时绝不重复执行，以免安装器报错。
  try {
    Invoke-RestMethod https://raw.githubusercontent.com/tyr-zhang/agent-password/main/scripts/install.ps1 | Invoke-Expression
  } catch {
    Say "agent-pwd 安装脚本执行失败（$($_.Exception.Message)）；继续检查本地是否已有 agent-pwd"
  }
  $agentPwd = Find-AgentPwd
}
if (-not $agentPwd) {
  Say "未找到 agent-pwd（密码管理暂不可用）；可稍后执行 agent-pwd 技能中的安装命令"
} else {
  # 原生命令失败在 PS 7.4+ 可能触发终止错误，临时放开以免服务已安装时中断整个安装。
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    & $agentPwd service install 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
      Say "agent-pwd 服务安装未完成（可能已安装）；可稍后执行：agent-pwd service install"
    }
    # 只有明确解析成功且 jarvis 未初始化时才执行 init；vault list 失败时不盲目 init。
    $vaultJson = ""
    $LASTEXITCODE = 0
    try { $vaultJson = & $agentPwd vault list 2>$null } catch {}
    $vaultState = "unknown"
    if ($LASTEXITCODE -eq 0 -and $vaultJson) {
      $vaultState = ($vaultJson | & .venv\Scripts\python.exe -c "import json,sys
try:
    d=json.load(sys.stdin)
    v=d.get('vaults',[]) if isinstance(d,dict) else d
    print('unknown' if not isinstance(v,list) else ('initialized' if any(isinstance(x,dict) and x.get('name')=='jarvis' and x.get('initialized') for x in v) else 'uninitialized'))
except Exception:
    print('unknown')")
    }
    if ($vaultState -eq "initialized") {
      Ok "agent-pwd 就绪，jarvis 保险库已初始化"
    } elseif ($vaultState -eq "uninitialized") {
      & $agentPwd init --vault jarvis --password $token 2>$null | Out-Null
      if ($LASTEXITCODE -eq 0) {
        Ok "agent-pwd 就绪，jarvis 保险库已初始化（主密码与 jarvis token 一致）"
      } else {
        Say "jarvis 保险库初始化未完成；可稍后执行：agent-pwd init --vault jarvis --password `"$token`""
      }
    } else {
      Say "无法读取 agent-pwd 保险库状态（daemon 可能未启动）；可稍后执行：agent-pwd service install && agent-pwd init --vault jarvis"
    }
  } finally {
    $ErrorActionPreference = $prevEap
  }
}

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
