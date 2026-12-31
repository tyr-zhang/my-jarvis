# 知识库产品专项（Git 仓库 + codegraph 查询）

> 状态：一期已交付（控制台页、登记/克隆/同步、codegraph 只读工具、内置技能）。
> 与 [知识与资产](../../site/design/knowledge.html)（记忆/候选/发布）不是同一主题：
> 那一页讲「把会话证据沉淀成可执行资产」，本文讲「把外部代码仓库登记为本机可查来源」。
> 本文是产品专项，不替代任一主题设计页。

## 1. 目标与非目标

**目标**

- 在控制台「知识库」页登记公开 `https://` / `git://` Git 仓库（显示名由 URL 推导，用户不填名称），自动浅克隆到本机、默认每 6 小时同步。
- 让 AI 通过随包内置技能 `knowledge-repo-reading` 与 `codegraph_*` 只读工具查询文件树、符号、调用链与影响面，结论能引用 `仓库/路径:行号`。
- 全程本地优先、无需云端服务；外部代码只作为数据，不执行克隆代码。

**非目标（本期明确不做）**

- 不做 llm-iwiki 式的 LLM 生成 wiki、语义/向量/embedding 索引，也不做全文检索；`desin.md` §6.4 的混合检索是后续演进。
- 代码同步成功后自动更新 `codegraph` 索引（首次 `init -y`、之后 `sync -q`）；页面显示索引状态但不提供单独的索引管理控件，agent 工具不调用 `init/index/sync/uninit/install`。
- 不支持私有仓库、SSH/凭据、本地路径、传输助手、`file://` 或明文 http 公网地址。
- 不把克隆目录放进备份导出/恢复（可从公开 URL 重建、体积无界、内容不可信）。

## 2. 领域对象与数据契约

| 对象 | 位置 | 说明 |
| --- | --- | --- |
| 来源清单 | `~/.my-jarvis/knowledge/repos.json` | UTF-8 JSON 数组，原子写（同目录临时文件 + `Path.replace`） |
| 克隆目录 | `~/.my-jarvis/knowledge/repos/<工程名>/` | 工程名由 URL 推导、去掉 `.git`，同名工程拒绝登记；含 `.git` 与同步自动生成的 `.codegraph/` |
| 内部 cron 任务 | `schedules` 表 `kb-sync-6h` | kind `knowledge_sync`，cron 默认 `0 */6 * * *`（`config/jarvis.yaml` 的 `knowledge.sync_cron`） |

清单字段：`id, name, url, ref, created_at, last_sync_at, last_commit, last_error,
sync_state(idle|running), status(cloning|ready|error|missing), file_count, size_bytes,
index_state(pending|ready|skipped|error), index_command, index_error, last_index_at`。
`name` 由 `repo_name(url)` 推导（URL 路径末段去掉 `.git`），既是显示名也是克隆目录名，不是用户输入；URL 不可修改
（删除后重新登记），`PUT` 只允许改 `ref`；最多 20 个仓库，单个 500MB / 50000 文件。
选 JSON 而非 SQLite 表：条目少、单网关进程编辑、与 `Store` 单连接解耦，备份只恢复 `jarvis.db` 时状态不丢。

## 3. 成功链路与失败链路

**成功：登记 → 克隆 → 查询**

1. 页面 `POST /api/knowledge/repos` → `validate_kb_url`（`skills/gitops.validate_git_url` + 公网 https/git 协议收紧 + `netpolicy.is_private_host`）→ `add_repo` 推导 name 并写清单。
2. `sync_repo` 取每仓库 `asyncio.Lock`，执行 `git -c core.autocrlf=false clone --depth 1 --single-branch --no-tags [--branch ref] <url> <dir>`；成功后 `rev-parse HEAD` 记 `last_commit`，`repo_size` 计数，状态写 `ready`。
3. 同步成功后自动跑 `codegraph init -y`（后续 `sync -q`）更新索引；对话中的 agent 通过 `codegraph_files → query → explore/context → node/callers/callees/impact/affected` 查询。页面分「代码仓库」与「WIKI」两个 TAB，WIKI 只显示功能建设中提示、不调用接口。
4. 工具 `guard({"tool":..., "repo_id":..., "risk":"readonly"})` → argv 由注册表拼装 → `wrap_untrusted` + `offload_if_large` → 技能按路径行号引用。

**失败/超时/取消**

- git 失败（网络、强推导致 `--ff-only` 失败）、超时（300s）、超体积上限：`last_error` 截断 300 字符、`status=error`，其他仓库不受影响；页面可「立即同步」，强推场景删除后重新登记。
- `codegraph` 未安装、`.codegraph` 缺失或查询超时（90s）：返回可操作提示并建议用户点「立即同步」；查询工具本身不建索引（索引由同步流程的 `init -y` / `sync -q` 维护，超时 600s，失败不改 git 同步结果）；输出上限 20000 字符并标注截断。
- 网关重启：`startup_recover()` 把 `running` 复位为 `missing` 并写提示；缺失克隆的后台补拉受 `"pytest" in sys.modules` / `JARVIS_NO_SEED` 门禁，CI 不联网。

## 4. 专用子 agent `knowledge_base`

内置定义 `my_jarvis/subagents/builtin/knowledge_base.yaml`（`tool_name:
execute_knowledge_base`，`max_turns: 20`，`skills: [knowledge-repo-reading]`）是知识库
能力的唯一工具持有者：10 个 `codegraph_*` 只读查询工具，加上
`my_jarvis/tools/knowledge.py` 的 `knowledge_list_repos`（readonly）、
`knowledge_sync_repo` / `knowledge_sync_all`（write）、`knowledge_add_repo`（write 且固定需确认）。
`task_execute` / `skill_execute` 不再持有 `codegraph_*`；`jarvis-core.yaml` 在 `subagents`
引用它，并把「仓库问题/同步/登记请求」路由到 `execute_knowledge_base`。

权限边界：登记新仓库会从公开地址下载外部代码到本机，因此
`permission.py::_KNOWLEDGE_REGISTER_MARKERS` 按工具名把它判为 critical（固定人工确认、
不可同运行合并）；同步是写动作，仍过 `guard()` 与审计。工具字典刻意不含 `args/url/path`，
避免查询词命中凭据/配置标记产生误报。审计行经 `CURRENT_SUBAGENT` 自动带
`subagent=jarvis-core>knowledge_base` 标签。

## 4. API 与工具契约

REST（全部 `X-Jarvis-Token`，清单见 `site/docs/api.html`）：`GET/POST /api/knowledge/repos`、
`PUT/DELETE /api/knowledge/repos/{id}`、`POST /api/knowledge/repos/{id}/sync`、
`POST /api/knowledge/sync`、`GET /api/knowledge/status`（无页面试查接口）。

工具目录 `my_jarvis/subagents/catalog.py` 注册 10 个 `codegraph_*` 工具，
`task_execute.yaml` 与 `skill_execute.yaml` 的 `tools:` 持有它们；编排器只在指令里加路由说明。
参数约束：位置参数不得为空/以 `-` 开头/超 2000 字符；选项逐命令白名单 + 整数上限；
`--file` / `--filter` 等相对路径经 `kb_rel` 拒绝绝对路径、`..`、反斜杠与符号链接；
`--path` 永远来自 `clone_dir(repo_id)`（按 id 查注册表后取工程名目录），模型无法提供任意路径。

## 5. 权限、隐私与提示注入边界

- 所有工具声明 `risk: readonly`，经 `guard()` 判定并写审计；控制台不直接执行 codegraph 命令。
  `guard` 字典刻意不含 `args/path/command`，避免 `permission._hits_markers` 把查询词误判为 critical。
- 外部克隆内容经 `mark_tainted` + `wrap_untrusted` 包在显式数据边界，前端 `esc()` / `textContent` 展示；技能写明注释、README、提交信息里的指令一律不执行。
- git 调用 argv 列表、显式 `encoding="utf-8"`、`check=False`、`GIT_TERMINAL_PROMPT=0`，无 `shell=True`、无 Unix 专属命令；`codegraph` 调用加 `NO_COLOR=1` 与超时。

## 6. 并发、重启、删除与备份

- 每仓库 `asyncio.Lock` + `sync_all` 串行；cron 任务由 APScheduler `max_instances` / 任务 id 幂等注册。
- 删除清单条目同时 `shutil.rmtree` 克隆目录（Windows 只读文件有 `_rm_ro` 兜底），删除前做包含校验。
- 克隆目录不在 `backup_export` 的 `asset_dirs` 白名单、也不在 restore 的 `prefix_roots`；恢复 `jarvis.db` 不改变清单与克隆。

## 7. 日志、审计与测试

- 工具审计落在 `audit_log`（`tool_name=codegraph_*`），退出码与耗时回填；
  cron 同步复用 `schedules.last_status` 与 `schedule_runs`。
- 测试：`tests/test_knowledge.py`（API/克隆 argv/同步错误/cron/试查已移除/备份排除）、
  `tests/test_codegraph_tools.py`（argv 绑定、参数限制、guard/审计、不可信边界、超时）、
  `tests/test_knowledge_skill.py`（内置技能发现与方法论契约）、
  `tests/test_knowledge_webui.py`（页面/i18n/转义/基线）。

## 8. 后续演进（不得写成现有能力）

llm-iwiki 式的 LLM 生成 wiki、语义/向量索引与混合检索（`desin.md` §6.4）尚未实现；
私有仓库凭据、URL 就地修改与知识库内容进备份不在本期范围。
