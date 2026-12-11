# 技能

[English](skills.md) · **简体中文**

技能是**agent 按需查阅的文档**——采用 Claude Code Skill 格式，不是插件，也不是脚本执行器。它教 agent 这类事在这里该怎么做：约定、步骤顺序、坑、该用哪些命令。凡是必须每次都一模一样执行的东西，都属于[工作流](workflows.zh-CN.md)。

![技能页](images/skills.png)

## 结构

```
~/.my-jarvis/skills/weekly-report/
├── SKILL.md              # 必需：frontmatter + markdown 正文
├── scripts/collect.sh    # 可选：正文引用的包内文件
├── references/template.md
└── assets/logo.png
```

### `SKILL.md`

```markdown
---
name: weekly-report
description: 写周报的方法论——用户要求写周报/日报时使用
triggers:
  - 写周报
  - 帮我写日报
---
# 写周报

1. 收集本周 git log 与笔记。
2. 结构：进展 / 风险 / 下周计划。
3. 客观、量化、不注水。

原始素材运行 scripts/collect.sh；格式参照 references/template.md。
```

| 字段 | 必需 | 含义 |
|------|------|------|
| `name` | 是 | slug，必须与目录名一致（3–64 位小写字母/数字/`-`） |
| `description` | 是 | 一句话告诉 agent *什么时候*用它 |
| `triggers` | 否 | 提示相关性的说法 |
| `status` | 否 | `active`（默认）/ `disabled` |
| `git_url`、`git_ref`、`git_path`、`git_commit` | 自动 | git 安装时写入 |
| `market_source` | 自动 | 来自哪个市场源 |
| `local_modified` | 自动 | 编辑过 git 安装包时置位 |

正文是 **markdown 指令**，大小由加载器限制。它永远不会被执行，只会被阅读。

## agent 如何使用技能

1. 启用的技能以 `name — description` 出现在系统提示词中（外加项目的固定技能）。
2. 任务匹配时 agent 调用 `use_skill("weekly-report")`，正文载入上下文。
3. 随后用常规工具（`run_command`、浏览器、UI 等）照做，每一次调用都过权限引擎并留审计。
4. 包内文件用 `read_skill_file("weekly-report", "scripts/collect.sh")` 读取。

因为正文只是指令，技能可以表达固定脚本表达不了的行为：比如"仓库有 `CHANGELOG.md` 就写进最前面，没有就新建一个"。

## 管理技能

控制台 → **技能**：

| 操作 | 效果 |
|------|------|
| **新建** | 表单填写 `SKILL.md`（名称、描述、触发说法、正文） |
| **编辑** | 修改 frontmatter 与正文，保存时校验 |
| **文件** | 浏览包内文件、读取/编辑文本、上传或删除附件 |
| **从 git 安装** | 整仓（或子目录）安装，记录 ref 与 commit |
| **上传 zip** | 技能包，安装到用户目录 |
| **市场** | 浏览源、安装、后续更新 |
| **启用 / 禁用** | `status: active` / `disabled` |
| **删除** | 仅用户技能；内置技能改禁用 |

### 从 git 安装与更新

```
POST /api/skills/from-git
{"url": "https://github.com/org/skill-repo", "ref": "main", "path": "skills/report"}
```

仓库克隆到暂存目录，定位 `SKILL.md`（指定路径、根目录或嵌套目录——取最浅者），整包复制到 `~/.my-jarvis/skills/<name>`，frontmatter 记录 `git_url`、`git_ref`、`git_path`、`git_commit`。

之后：

- `GET /api/skills/<name>/update-check` 用 `git ls-remote` 判断远端 ref 是否有新提交；
- `POST /api/skills/<name>/update` 按记录的 ref 重装并更新 `git_commit`。

若你本地改过文件（`local_modified: true`），更新仍会覆盖——请先备份，或以新名字 fork 出去。

### zip 技能包

```
POST /api/skills/upload        multipart file=@weekly-report.zip
```

压缩包可以根目录含 `SKILL.md`，也可以只有一个顶层目录。解包防路径穿越（拒绝绝对路径与 `..`），限制文件数与大小；frontmatter 会被解析出来，不会混进正文。

### 包内文件

```
GET    /api/skills/<name>/file?path=scripts/collect.sh
PUT    /api/skills/<name>/file   {"path": "...", "content": "..."}   # 新建或修改
POST   /api/skills/<name>/files  multipart file + path
DELETE /api/skills/<name>/files  {"path": "..."}
```

通过文件 API 编辑 `SKILL.md` 会重新校验 frontmatter。文本扩展名可在浏览器内编辑；二进制文件只能上传。

## 优先级与位置

| 位置 | 内容 | 可写 |
|------|------|------|
| `~/.my-jarvis/skills/` | 用户技能（新建、安装、上传、**预装**） | 是 |
| `<包>/skills/` | 为兼容保留的内置槽位——当前版本随包技能为空，精选技能改由市场提供 | 否（改为禁用） |

同名用户技能覆盖内置技能，agent 每个名字只看到一个条目。

## 技能市场

九个**内置精选源**无需配置即可用——`anthropic-skills`、`agent-browser`、`diagram-design`、`design`（github.com/tyr-zhang/skills 的 `skills/design` 子树）、`drawio-skill`、`fireworks-tech-graph`、`mermaid-skill` / `plantuml-skill` / `excalidraw`（后三者来自 github.com/Agents365-ai/365-skills，通过可选 `cache` 字段共享同一份克隆）——git 源支持可选 `path` 字段（只扫描仓库内子树）与 `cache` 字段（多源共享克隆）。网关启动时会把 15 个精选技能（`pptx`、`pdf`、`xlsx`、`docx`、`frontend-design`、`canvas-design`、`agent-browser`、`diagram-design`、`html-pptx-writer`、`pptx-writer`、`drawio-skill`、`fireworks-tech-graph`、`mermaid-skill`、`plantuml-skill`、`excalidraw`）自动安装到用户技能目录（`config/jarvis.yaml` 的 `seed_on_start: true`）：首次需联网，失败下次启动重试；你手动卸载过的技能不会被重新安装。

更多源在 `config/jarvis.yaml` 中配置：

```yaml
skill_market:
  seed_on_start: true
  sources:
    - {name: awesome-claude-skills, type: git, url: "https://github.com/ComposioHQ/awesome-claude-skills"}
    - {name: local-dir, type: local, path: "~/my-skills"}
```

与精选源同名的配置条目会被忽略。

| type | 行为 |
|------|------|
| `builtin` | 包内自带的 `skills/`（当前版本为空） |
| `git` | 浅克隆（depth 1）到 `~/.my-jarvis/market/<source>/`，按需刷新 |
| `local` | 你指定的任意目录 |

```
GET  /api/market                     # 源列表 + 扫描到的技能（含 installed / updatable 标记）
POST /api/market/refresh {"source": "anthropic-skills"}
POST /api/market/install {"name": "pdf", "source": "anthropic-skills"}
POST /api/market/update  {"name": "pdf"}   # 先刷新 git 源再重装
```

扫描是递归的，每层取最浅的 `SKILL.md`，因此 `skill/SKILL.md` 与 `skills/<name>/SKILL.md` 两种布局都可用。安装是**复制**整包（不是链接），后续刷新市场不会悄悄改变已安装技能——更新需显式执行。更新检测比对已安装副本与源副本的内容指纹（`market_source` 等溯源键不参与比对），有差异时 UI 显示「有更新」；源刷新失败会拒绝更新，绝不从过期缓存重装。

## 写好一个技能

- **一个技能一件事。** "写周报"优于"所有报告"。
- **把"何时用"写进 `description`。** agent 靠描述选择，写成关于用户意图的一句话，而不是功能清单。
- **先说该检查什么**、要避免什么、"完成"长什么样。
- **附件用相对路径引用**，并说明何时去读。
- **不要把密钥写进包内**——它就是磁盘上的明文。
- **有副作用且必须可重复的操作** → 做成工作流，技能里指向它。

## 与工作流的关系

| | 技能 | 工作流 |
|---|---|---|
| 形态 | markdown + 附件 | 节点图 |
| 执行者 | agent 的判断 | 引擎，确定顺序 |
| 副作用 | 经常规受控工具 | 带风险等级的类型化节点 |
| 定时 | `kind: skill`（agent 主导） | `on.schedule`（图） |
| 擅长 | 判断、输入多变 | 可重复、闸门、审计 |
