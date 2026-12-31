# 随包机器人人设目录

`personas.json` 由 [`agency-agents`](https://github.com/msitarzewski/agency-agents)
（MIT，见同目录 `LICENSE`）生成，包含 18 个 division、284 个人设；`source` 字段记录
上游仓库、commit 与生成时间。人设名称、标题、正文保持上游英文；界面分组与文案走 i18n。

重新生成（在仓库根目录，上游克隆放在任意临时目录）：

```bash
git clone --depth 1 https://github.com/msitarzewski/agency-agents /tmp/agency-agents
uv run python scripts/build_bot_personas.py /tmp/agency-agents
```

此目录位于 `my_jarvis/` 包内，会随 wheel 一起分发；不进 `~/.my-jarvis` 用户数据目录，
也不参与备份导出。现有 6 个中文预置岗位模板仍在 `my_jarvis/bots/profile.py::BOT_TEMPLATES`，
加载时合并为独立分组 `preset`。
