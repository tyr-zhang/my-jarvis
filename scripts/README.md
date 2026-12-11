# 内置脚本库（随包）

本目录是 jarvis 的**内置脚本集**：随包发布、代码随包审阅、风险以 manifest/节点声明为准。
每个子目录 = 一个成员（`manifest.yaml` + `entry` 指向的脚本本体）。

## 两种用法

1. **作为 jarvis 的脚本**：带 `manifest.yaml`（`entry` 字段）的成员会像
   `cleanup_downloads` 一样注册为单动作脚本——出现在工作流清单里，
   可被 agent 唤起、可挂定时任务。
2. **在其他工作流中使用**：script 节点声明 `kind: builtin`，`text` 填库内相对路径，
   `args` 为 argv 数组（支持 `{{params.x}}` / `{{steps.节点id.output}}` 插值）：

   ```json
   {"id": "check", "type": "script", "next": "end",
    "script": {"kind": "builtin", "text": "is_workday/is_workday.sh",
               "args": ["{{params.date}}"], "risk": "readonly"}}
   ```

   引擎负责：路径限定在库目录内（防逃逸）、argv 逐个引号包裹、注入
   `JARVIS_PYTHON`（venv 解释器）与 `JARVIS_HOME`（用户数据目录）环境变量。

## 约定

- 脚本通过环境变量与 argv 接收输入，不把参数拼进源码：
  `.py` 走 `JARVIS_PARAMS` JSON；`.sh` 走 argv，也可读 `JARVIS_PARAMS`。
- 需要用户本地补充的数据放 `$JARVIS_HOME/etc/`（升级不丢），库内只放默认值。
- 风险等级：只读查询声明 `readonly`（演练/夜间窗口可自动放行）；有副作用的
  如实声明 `write`/`destructive`。
- 新成员 checklist：目录名即 id（`[a-z0-9][a-z0-9_-]*`）、`manifest.yaml`
  （id/version/description/params/permissions.category/timeout/entry）、
  脚本本体、`tests/` 内补执行用例（POSIX 专属脚本用 skipif win32）。

## 现有成员

| 路径 | 用途 |
| --- | --- |
| `is_workday/is_workday.sh` | 判断日期是否为工作日（法定节假日 + 调休，chinese-calendar） |
| `cleanup_downloads/run.py` | 整理下载目录（按类型归类，可指定保留天数） |
