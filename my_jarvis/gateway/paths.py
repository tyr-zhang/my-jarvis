"""路径与数据目录。"""

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("JARVIS_HOME", "~/.my-jarvis")).expanduser()
CONFIG_DIR = DATA_DIR / "config"
DB_PATH = DATA_DIR / "jarvis.db"
LOG_DIR = DATA_DIR / "logs"
WORKSPACE_DIR = DATA_DIR / "workspace"
SCRIPTS_DIR = DATA_DIR / "scripts"  # legacy（v1.1 SOP/单脚本）
SKILLS_DIR = DATA_DIR / "skills"  # v2 技能
WORKFLOWS_DIR = DATA_DIR / "workflows"  # v2 工作流
SHORTCUTS_DIR = DATA_DIR / "shortcuts"  # v4 快捷指令（脚本本体 + manifest）
CONNECTORS_DIR = DATA_DIR / "connectors"  # v4 连接器（MCP server 注册）
RECORDINGS_DIR = DATA_DIR / "recordings"  # v4 录制草稿（未落盘的脚本）
DEVZONES_DIR = DATA_DIR / "devzones"  # v4 开发区（代码目录 + 代理运行日志）
AGENTS_DIR = DATA_DIR / "agents"  # v4 编码代理档案（用户覆盖版）
SUBAGENTS_DIR = (
    DATA_DIR / "subagents"
)  # 多 Agent 编排：子 agent 定义（用户新增/覆盖版）
NOTEBOOKS_DIR = DATA_DIR / "notebooks"  # 笔记本：资料来源 + 生成的 PPT/HTML/思维导图
CHANNELS_DIR = DATA_DIR / "channels"  # v4 通道（IM 平台绑定）
TOKEN_PATH = DATA_DIR / "token"


def ensure_dirs() -> None:
    for p in (
        DATA_DIR,
        CONFIG_DIR,
        LOG_DIR,
        WORKSPACE_DIR,
        SCRIPTS_DIR,
        SKILLS_DIR,
        WORKFLOWS_DIR,
        SHORTCUTS_DIR,
        CONNECTORS_DIR,
        RECORDINGS_DIR,
        DEVZONES_DIR,
        AGENTS_DIR,
        SUBAGENTS_DIR,
        NOTEBOOKS_DIR,
        CHANNELS_DIR,
    ):
        p.mkdir(parents=True, exist_ok=True)
