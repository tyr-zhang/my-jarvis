# 内置脚本库（随包）

本目录是 jarvis 的**内置脚本集**：随包发布、代码随包审阅、风险以 manifest/节点声明为准。
每个子目录 = 一个成员（`manifest.yaml` + `entry` 指向的脚本本体）。

**v2.2 起脚本独立注册，不再注册为工作流**：加载来源 = 用户配置目录
`~/.my-jarvis/scripts/`（同 id 覆盖内置）+ 本目录；工作流经 script 节点
`kind: builtin` 直接调用脚本文件；agent 经 `run_script` 工具直接执行。

## 两种用法

1. **作为 jarvis 的脚本**：agent 一句话命中（trigger_examples 粗匹配）即可执行；
   可在脚本库分组里 启用/禁用（禁用内置 = 拷贝用户配置目录副本再标记）。
2. **在其他工作流中使用**：script 节点声明 `kind: builtin`，`text` 填脚本相对路径
   （配置目录或内置库），`args` 为 argv 数组（支持 `{{params.x}}` /
   `{{steps.节点id.output}}` 插值）：

   ```json
   {"id": "check", "type": "script", "next": "end",
    "script": {"kind": "builtin", "text": "is_workday/is_workday.sh",
               "args": ["{{params.date}}"], "risk": "readonly"}}
   ```

   引擎负责：路径限定在库目录内（配置目录优先，防逃逸）、argv 逐个引号包裹、
   注入 `JARVIS_PYTHON`（venv 解释器）与 `JARVIS_HOME`（用户数据目录）环境变量。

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
| `is_workday/is_workday.sh` | 日期分类：工作日(0) / 休息日(1) / 调休上班(2)；参数错误(3) / 无法判定(4)。chinese-calendar，可按退出码在工作流 exclusive 网关分流 |
