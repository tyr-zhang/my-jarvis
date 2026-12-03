# my-jarvis 完全卸载脚本（Windows PowerShell）
#
# 卸载： irm https://github.com/tyr-zhang/my-jarvis/raw/main/scripts/uninstall.ps1 | iex

$ErrorActionPreference = "Stop"
$InstallDir = "$env:USERPROFILE\.my-jarvis-src"
$DataDir = "$env:USERPROFILE\.my-jarvis"

function Say($msg) { Write-Host "[jarvis] $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "  OK $msg" -ForegroundColor Green }

Write-Host ""
Say "卸载 my-jarvis"
Write-Host ""

# 1. 停止运行中的 Gateway
Say "停止运行中的 Gateway 进程…"
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -match "my_jarvis.gateway.app" } |
  ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; Ok "已终止 PID $($_.ProcessId)" } catch {} }

# 2. 删除安装源（含 venv）
if (Test-Path $InstallDir) {
  Say "删除安装目录 $InstallDir"
  Remove-Item -Recurse -Force $InstallDir -ErrorAction SilentlyContinue
  if (-not (Test-Path $InstallDir)) { Ok "安装目录已删除" } else { Say "部分文件被占用未能删除，请手动删除 $InstallDir" }
} else { Say "安装目录不存在，跳过" }

# 3. 删除用户数据（配置/Token/数据库/技能/工作流…）—— 需确认
if (Test-Path $DataDir) {
  $confirm = $false
  try {
    $ans = Read-Host "删除所有用户数据 $DataDir（配置/Token/数据库/技能/工作流）？此操作不可恢复 (y/N)"
    $confirm = ($ans -match "^[yY]")
  } catch { $confirm = $false }
  if ($confirm) {
    Remove-Item -Recurse -Force $DataDir -ErrorAction SilentlyContinue
    if (-not (Test-Path $DataDir)) { Ok "用户数据已删除" } else { Say "部分文件未能删除，请手动删除 $DataDir" }
  } else {
    Say "保留用户数据；如需彻底删除：Remove-Item -Recurse -Force $DataDir"
  }
} else { Say "用户数据目录不存在，跳过" }

Write-Host ""
Say "卸载完成。"
Write-Host ""
