"""开箱即用场景模板包（Starter Packs）：降低自动化冷启动门槛。

所有内置模板脚本均采用跨平台 Python 标准库编写（pathlib / shutil / socket / subprocess 列表），
在 macOS / Windows / Linux 行为一致。
"""

from __future__ import annotations

from typing import Any

STARTER_PACKS: list[dict[str, Any]] = [
    {
        "id": "disk-cleanup-check",
        "name": "磁盘空间巡检",
        "category": "系统运维",
        "summary": "跨平台扫描当前磁盘剩余空间与用户目录（Desktop / Downloads）体积 Top 10。",
        "tags": ["快捷指令", "只读安全"],
        "shortcuts": [
            {
                "id": "starter-disk-check",
                "name": "磁盘空间与大文件巡检",
                "description": "统计系统盘可用空间，并列出下载/桌面目录体积前 10 的条目（只读，不删除任何文件）。",
                "category": "系统运维",
                "subcategory": "巡检",
                "script": {"kind": "python", "file": "run.py", "risk": "readonly", "timeout": 60},
                "params": {},
                "script_text": (
                    "from pathlib import Path\n"
                    "import shutil\n\n"
                    "home = Path.home()\n"
                    "usage = shutil.disk_usage(home)\n"
                    "gb = 1024 ** 3\n"
                    "print(f'磁盘总量: {usage.total / gb:.1f} GB | 已用: {usage.used / gb:.1f} GB | "
                    "可用: {usage.free / gb:.1f} GB')\n\n"
                    "def _size(p: Path) -> int:\n"
                    "    if p.is_file():\n"
                    "        try:\n"
                    "            return p.stat().st_size\n"
                    "        except OSError:\n"
                    "            return 0\n"
                    "    total = 0\n"
                    "    try:\n"
                    "        for child in p.rglob('*'):\n"
                    "            if child.is_file():\n"
                    "                try:\n"
                    "                    total += child.stat().st_size\n"
                    "                except OSError:\n"
                    "                    pass\n"
                    "    except OSError:\n"
                    "        pass\n"
                    "    return total\n\n"
                    "entries = []\n"
                    "for folder in (home / 'Downloads', home / 'Desktop'):\n"
                    "    if not folder.exists():\n"
                    "        continue\n"
                    "    for item in folder.iterdir():\n"
                    "        entries.append((_size(item), item))\n"
                    "entries.sort(key=lambda x: x[0], reverse=True)\n"
                    "print('\\nTop 10 占用条目（Downloads / Desktop）:')\n"
                    "for sz, path in entries[:10]:\n"
                    "    print(f'  {sz / (1024 ** 2):8.1f} MB  {path}')\n"
                ),
            }
        ],
        "schedules": [],
    },
    {
        "id": "downloads-organizer",
        "name": "下载目录分类预览",
        "category": "文件整理",
        "summary": "按文件扩展名汇总 ~/Downloads 目录现状，生成整理建议清单（只读预览）。",
        "tags": ["快捷指令", "文件效率"],
        "shortcuts": [
            {
                "id": "starter-downloads-summary",
                "name": "下载目录分类统计",
                "description": "按扩展名归类统计 ~/Downloads 中的文件数量与体积，便于进一步整理。",
                "category": "文件整理",
                "subcategory": "下载目录",
                "script": {"kind": "python", "file": "run.py", "risk": "readonly", "timeout": 60},
                "params": {},
                "script_text": (
                    "from collections import defaultdict\n"
                    "from pathlib import Path\n\n"
                    "dl = Path.home() / 'Downloads'\n"
                    "if not dl.exists():\n"
                    "    print('未找到 Downloads 目录')\n"
                    "    raise SystemExit(0)\n"
                    "stats = defaultdict(lambda: [0, 0])\n"
                    "for p in dl.iterdir():\n"
                    "    if p.is_file():\n"
                    "        ext = p.suffix.lower() or '(无后缀)'\n"
                    "        stats[ext][0] += 1\n"
                    "        try:\n"
                    "            stats[ext][1] += p.stat().st_size\n"
                    "        except OSError:\n"
                    "            pass\n"
                    "print(f'目录: {dl}，共 {sum(v[0] for v in stats.values())} 个文件')\n"
                    "for ext, (cnt, sz) in sorted(stats.items(), key=lambda kv: kv[1][1], reverse=True):\n"
                    "    print(f'  {ext:12s}  {cnt:4d} 个  {sz / (1024 ** 2):8.1f} MB')\n"
                ),
            }
        ],
        "schedules": [],
    },
    {
        "id": "git-weekly-report",
        "name": "Git 仓库周报素材",
        "category": "研发效率",
        "summary": "读取指定 Git 仓库近 7 天提交记录，汇总生成可直接润色的周报素材。",
        "tags": ["快捷指令", "研发"],
        "shortcuts": [
            {
                "id": "starter-git-weekly",
                "name": "提取近 7 天 Git 提交",
                "description": "从指定本地仓库提取近 7 天 git log，用于快速生成周报。",
                "category": "研发效率",
                "subcategory": "周报",
                "script": {"kind": "python", "file": "run.py", "risk": "readonly", "timeout": 60},
                "params": {
                    "repo_path": {
                        "type": "string",
                        "description": "Git 仓库本地路径（默认当前目录）",
                        "default": ".",
                    }
                },
                "script_text": (
                    "import json\n"
                    "import os\n"
                    "import subprocess\n"
                    "from pathlib import Path\n\n"
                    "params = json.loads(os.environ.get('JARVIS_PARAMS') or '{}')\n"
                    "repo = Path(params.get('repo_path') or '.').expanduser().resolve()\n"
                    "res = subprocess.run(\n"
                    "    ['git', '-C', str(repo), 'log', '--since=7 days ago', '--oneline', '-n', '50'],\n"
                    "    capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,\n"
                    ")\n"
                    "if res.returncode != 0:\n"
                    "    print(f'读取失败（{repo}）: {res.stderr.strip()}')\n"
                    "else:\n"
                    "    print(f'仓库 {repo.name} 近 7 天提交：\\n')\n"
                    "    print(res.stdout.strip() or '(近 7 天无提交)')\n"
                ),
            }
        ],
        "schedules": [],
    },
    {
        "id": "health-watchdog",
        "name": "本机服务端口巡检",
        "category": "系统运维",
        "summary": "快速探测本机常用端口（如 8080 / 3000 / 5432 / 6379）是否在线监听。",
        "tags": ["快捷指令", "只读安全"],
        "shortcuts": [
            {
                "id": "starter-port-check",
                "name": "本机端口存活检查",
                "description": "检查逗号分隔的本机端口列表是否处于监听状态。",
                "category": "系统运维",
                "subcategory": "网络",
                "script": {"kind": "python", "file": "run.py", "risk": "readonly", "timeout": 30},
                "params": {
                    "ports": {
                        "type": "string",
                        "description": "端口列表，逗号分隔",
                        "default": "8080,3000,5432,6379",
                    }
                },
                "script_text": (
                    "import json\n"
                    "import os\n"
                    "import socket\n\n"
                    "params = json.loads(os.environ.get('JARVIS_PARAMS') or '{}')\n"
                    "raw = str(params.get('ports') or '8080,3000,5432,6379')\n"
                    "for part in raw.split(','):\n"
                    "    part = part.strip()\n"
                    "    if not part.isdigit():\n"
                    "        continue\n"
                    "    port = int(part)\n"
                    "    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:\n"
                    "        s.settimeout(0.5)\n"
                    "        ok = s.connect_ex(('127.0.0.1', port)) == 0\n"
                    "    print(f'127.0.0.1:{port:<5d}  {\"✔ 在线\" if ok else \"· 未监听\"}')\n"
                ),
            }
        ],
        "schedules": [],
    },
    {
        "id": "daily-briefing",
        "name": "每日晨报（定时任务）",
        "category": "日常效率",
        "summary": "每个工作日 08:30 自动汇总今日日期、桌面/下载目录概况并给出 3 条行动建议。",
        "tags": ["定时任务", "LLM"],
        "shortcuts": [],
        "schedules": [
            {
                "id": "starter-daily-briefing",
                "name": "工作日每日晨报",
                "cron": "30 8 * * 1-5",
                "kind": "llm",
                "payload": {
                    "prompt": "请为我生成一份简洁的今日晨报：包含今天日期与星期、检查磁盘与下载目录概览，并给出 3 条今日优先事项建议。"
                },
                "push_entrance": "web",
            }
        ],
    },
]


def list_packs(installed_shortcut_ids: set[str], installed_schedule_ids: set[str]) -> list[dict[str, Any]]:
    out = []
    for p in STARTER_PACKS:
        sc_ids = [s["id"] for s in p.get("shortcuts", [])]
        sd_ids = [s["id"] for s in p.get("schedules", [])]
        installed = (
            all(i in installed_shortcut_ids for i in sc_ids)
            and all(i in installed_schedule_ids for i in sd_ids)
            and bool(sc_ids or sd_ids)
        )
        out.append({
            "id": p["id"],
            "name": p["name"],
            "category": p["category"],
            "summary": p["summary"],
            "tags": p["tags"],
            "shortcut_count": len(sc_ids),
            "schedule_count": len(sd_ids),
            "installed": installed,
        })
    return out


def get_pack(pack_id: str) -> dict[str, Any] | None:
    for p in STARTER_PACKS:
        if p["id"] == pack_id:
            return p
    return None
