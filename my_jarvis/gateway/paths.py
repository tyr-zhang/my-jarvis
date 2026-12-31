"""路径与数据目录。"""

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("JARVIS_HOME", "~/.my-jarvis")).expanduser()
CONFIG_DIR = DATA_DIR / "config"
DB_PATH = DATA_DIR / "jarvis.db"
LOG_DIR = DATA_DIR / "logs"
WORKSPACE_DIR = DATA_DIR / "workspace"
SCRIPTS_DIR = DATA_DIR / "scripts"
SKILLS_DIR = DATA_DIR / "skills"
WORKFLOWS_DIR = DATA_DIR / "workflows"
SHORTCUTS_DIR = DATA_DIR / "shortcuts"
CONNECTORS_DIR = DATA_DIR / "connectors"
RECORDINGS_DIR = DATA_DIR / "recordings"
DEVZONES_DIR = DATA_DIR / "devzones"
AGENTS_DIR = DATA_DIR / "agents"
SUBAGENTS_DIR = (
    DATA_DIR / "subagents"
)
NOTEBOOKS_DIR = DATA_DIR / "notebooks"
CHANNELS_DIR = DATA_DIR / "channels"
KNOWLEDGE_DIR = DATA_DIR / "knowledge"
KNOWLEDGE_REPOS_DIR = KNOWLEDGE_DIR / "repos"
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
        KNOWLEDGE_DIR,
        KNOWLEDGE_REPOS_DIR,
    ):
        p.mkdir(parents=True, exist_ok=True)
