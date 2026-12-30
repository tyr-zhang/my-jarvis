"""一键安装脚本的 agent-pwd 幂等性：已有安装包/二进制时不得导致安装失败。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash unavailable")


def _block() -> str:
    src = (SCRIPTS / "install.sh").read_text(encoding="utf-8")
    return (
        "# ── agent-pwd"
        + src.split("# ── agent-pwd", 1)[1].split("# ── 可选：安装系统服务", 1)[0]
    )


def _run_block(
    tmp_path: Path, *, env: dict[str, str], stub_curl: str
) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    home = tmp_path / "home"
    bin_dir.mkdir(exist_ok=True)
    (home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    log = tmp_path / "calls.log"
    stub = (
        "set -euo pipefail\n"
        "GREEN=''; BLUE=''; RED=''; NC=''\n"
        'say() { echo "SAY: $1"; }\n'
        'ok() { echo "OK: $1"; }\n'
        'err() { echo "ERR: $1"; exit 1; }\n'
        f"PYTHON={sys.executable!r}\n"
        "TOKEN=testtoken123\n"
        "curl() { echo CURL_CALLED >> " + repr(str(log)) + "; " + stub_curl + "; }\n"
        "export PATH=" + repr(str(bin_dir)) + ":/usr/bin:/bin\n"
        "export HOME=" + repr(str(home)) + "\n"
    )
    full = stub + _block() + "\n"
    proc_env = os.environ.copy()
    proc_env.pop("AGENT_PWD_BIN", None)
    proc_env.update(env)
    proc_env["APWD_LOG"] = str(log)
    return subprocess.run(
        ["bash", "-c", full],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=proc_env,
        check=False,
    )


def _install_fake_agent_pwd(target: Path, log: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "#!/usr/bin/env bash\n"
        'echo "APWD: $*" >> "$APWD_LOG"\n'
        'case "$1 $2" in\n'
        '  "service install") exit "${SERVICE_RC:-0}" ;;\n'
        '  "vault list") [ "${VAULT_RC:-0}" -eq 0 ] || exit "${VAULT_RC}"; '
        'echo "$VAULT_JSON" ;;\n'
        '  "init --vault") exit "${INIT_RC:-0}" ;;\n'
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    target.chmod(0o755)


def test_install_sh_syntax():
    assert (
        subprocess.run(
            ["bash", "-n", str(SCRIPTS / "install.sh")],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def test_existing_agent_pwd_with_initialized_vault_skips_install_and_init(tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _install_fake_agent_pwd(bin_dir / "agent-pwd", log)
    r = _run_block(
        tmp_path,
        env={
            "SERVICE_RC": "1",
            "VAULT_JSON": '{"vaults":[{"name":"jarvis","initialized":true}]}',
        },
        stub_curl="return 1",
    )
    assert r.returncode == 0, r.stderr
    assert "jarvis 保险库已初始化" in r.stdout
    calls = log.read_text(encoding="utf-8")
    assert "CURL_CALLED" not in calls
    assert "APWD: init" not in calls
    assert "APWD: service install" in calls and "APWD: vault list" in calls


def test_existing_agent_pwd_with_unreachable_daemon_does_not_init_or_fail(tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _install_fake_agent_pwd(bin_dir / "agent-pwd", log)
    r = _run_block(tmp_path, env={"VAULT_RC": "20"}, stub_curl="return 1")
    assert r.returncode == 0, r.stderr
    assert "无法读取 agent-pwd 保险库状态" in r.stdout
    assert "ERR:" not in r.stdout
    assert "APWD: init" not in log.read_text(encoding="utf-8")


def test_existing_agent_pwd_uninitialized_vault_init_failure_is_nonfatal(tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _install_fake_agent_pwd(bin_dir / "agent-pwd", log)
    r = _run_block(
        tmp_path,
        env={"VAULT_JSON": '{"vaults":[]}', "INIT_RC": "1"},
        stub_curl="return 1",
    )
    assert r.returncode == 0, r.stderr
    assert "jarvis 保险库初始化未完成" in r.stdout
    assert "ERR:" not in r.stdout
    assert "APWD: init --vault jarvis --password testtoken123" in log.read_text(
        encoding="utf-8"
    )


def test_existing_agent_pwd_uninitialized_vault_init_succeeds(tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    _install_fake_agent_pwd(bin_dir / "agent-pwd", log)
    r = _run_block(
        tmp_path,
        env={"VAULT_JSON": '{"vaults":[]}', "INIT_RC": "0"},
        stub_curl="return 1",
    )
    assert r.returncode == 0, r.stderr
    assert "OK: agent-pwd 就绪" in r.stdout


def test_existing_agent_pwd_outside_path_is_detected_without_download(tmp_path):
    log = tmp_path / "calls.log"
    _install_fake_agent_pwd(tmp_path / "home" / ".local" / "bin" / "agent-pwd", log)
    r = _run_block(
        tmp_path,
        env={"VAULT_JSON": '{"vaults":[{"name":"jarvis","initialized":true}]}'},
        stub_curl="return 1",
    )
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8")
    assert "CURL_CALLED" not in calls
    assert "APWD: vault list" in calls


def test_missing_agent_pwd_installer_failure_does_not_abort_install(tmp_path):
    r = _run_block(tmp_path, env={}, stub_curl="return 1")
    assert r.returncode == 0, r.stderr
    assert "未找到 agent-pwd" in r.stdout
    assert "ERR:" not in r.stdout


def test_missing_agent_pwd_installer_success_provisions_binary(tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    stub = (
        "echo 'installed' >> " + repr(str(log)) + "\n"
        "cat > " + repr(str(bin_dir / "agent-pwd")) + " <<'EOF'\n"
        "#!/usr/bin/env bash\n"
        'echo "APWD: $*" >> "$APWD_LOG"\n'
        'echo \'{"vaults":[{"name":"jarvis","initialized":true}]}\'\n'
        "EOF\n"
        "chmod +x " + repr(str(bin_dir / "agent-pwd")) + "\n"
        "return 0"
    )
    r = _run_block(tmp_path, env={}, stub_curl=stub)
    assert r.returncode == 0, r.stderr
    assert "jarvis 保险库已初始化" in r.stdout
    assert "CURL_CALLED" in log.read_text(encoding="utf-8")


def test_install_ps1_checks_existing_package_before_remote_installer():
    ps1 = (SCRIPTS / "install.ps1").read_text(encoding="utf-8")
    block = ps1.split("# ── agent-pwd", 1)[1]
    assert "function Find-AgentPwd" in block
    assert block.index("function Find-AgentPwd") < block.index("Invoke-RestMethod")
    assert "$env:LOCALAPPDATA\\Programs\\agent-pwd\\agent-pwd.exe" in block
    assert '$ErrorActionPreference = "Continue"' in block
    assert 'Fail "无法读取 agent-pwd 保险库状态"' not in block
    assert 'Fail "jarvis 保险库初始化失败' not in block
