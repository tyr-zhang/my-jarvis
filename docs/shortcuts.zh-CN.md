# 快捷指令

[English](shortcuts.md) · **简体中文**

快捷指令就是**你存下来并起了名字的一个脚本**——那些想再跑一次的小事：看一眼磁盘、
往便签里追一句、查一个需要登录的网站。唤起方式随你：对话里说一句（"看看磁盘"）、
在控制台点一下、作为工作流节点、或挂个定时。

落在磁盘上的本体是脚本，my-jarvis 在外面套一层清单：名字、两级分类、带类型的参数，
以及权限引擎要读的风险等级。多步、带人工闸门的流程归[工作流](workflows.zh-CN.md)；
要让 agent 先读再做的方法论归[技能](skills.zh-CN.md)。

![快捷指令页](images/shortcuts.png)

## 结构

```
~/.my-jarvis/shortcuts/disk-usage/
├── manifest.yaml
└── script.sh            # .sh | .applescript | .js (JXA) | .py
```

```yaml
id: disk-usage
kind: shortcut
version: 1
name: 磁盘占用
description: 列出指定目录占用前十
category: 系统            # 六个预置一级分类之一
subcategory: 巡检         # 自由填写，由你自己定
script:
  kind: shell             # shell | applescript | jxa | python | playwright
  file: script.sh
  risk: readonly          # readonly | write | destructive | network
  timeout: 30
params:
  path:
    type: string
    default: ~/Downloads
    description: 目标目录
triggers:
  - 看看磁盘
status: active            # active | disabled
recorded_from: manual     # manual | browser | ui
```

### 分类

一级是固定的六项——`办公` `文件` `系统` `网页` `开发` `其他`；二级自由填写，
控制台把现有取值聚合成树。一级固定保证清单始终好逛，二级自由意味着你想新开一个
分组时不用先改代码。

### 参数

文本类（`shell`、`applescript`、`jxa`）在执行前把 `{{params.x}}` 插值进脚本正文。
文件类（`python`、`playwright`）经 `JARVIS_PARAMS` 环境变量以 JSON 传参：

```python
import json, os
PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")
```

文件类同样支持 `{{params.x}}` 占位符（录制清洗产出的就是这种）：执行前渲染、
写临时文件跑，跑完即删——含参数值的渲染结果不会改写指令目录里的脚本本体。

标了 `required: true` 且无默认值的参数未提供时拒绝执行；agent 收到的指引是回头问你，
而不是自己猜一个。

## 权限

每次执行都走与其他工具调用同一套三层引擎。清单里的 `risk` **就是**引擎判定的风险，
所以 `readonly` 的指令直接跑，`destructive` 的永远要确认。

想给某条指令开白名单，在 `~/.my-jarvis/config/permissions.yaml` 加一条规则
（id 支持通配）：

```yaml
rules:
  - match: { type: shortcut, id: "disk-*" }
    policy: allow
```

每次执行都在审计日志里留一条，工具名为 `run_shortcut`，含指令 id、判定、命中规则、
退出码与耗时。

## 把人工操作录成脚本

脚本不必手写。把那件事做一遍，录下来。

### 浏览器录制

经 `playwright codegen` 打开一个真实浏览器。照常登录、点击、查询——关掉窗口，
生成的 Python 就是草稿。

```bash
uv pip install -p .venv/bin/python -e ".[record]"
playwright install chromium
```

**录制时输入的凭据在保存前会被清洗。** codegen 会把你手输的内容原样写进脚本，
密码也不例外。my-jarvis 把填进疑似密码控件（选择器或标签含 `password`、`pwd`、
`密码` 等）的值改写成 `{{params.secretN}}` 占位符，并告诉你替换了哪几处。之后把它们
当参数填，或者交给[连接器](connectors.zh-CN.md)从系统钥匙串提供。**不要把密码写回
脚本**——快捷指令目录是磁盘上的明文。

### 录制后的 LLM 智能整理

草稿出来后，点「**✨ 智能整理**」——把录制的脚本发给 LLM，返回 Step By Step
操作说明、清理后的脚本（冗余等待与调试行已去掉）、提炼出的参数、建议的 id——
全部预填进表单，你审阅后保存。点击坐标按**窗口相对**记录（连同绝对坐标），
窗口挪了也能点对；退格纠正合并成净文本，不产生删除+重打的噪音。

### AI 修复

执行记录里的失败条目带「**🔧 AI 修复**」按钮，点开的是**交互式修复会话**：
失败现场（页面截图、URL、可交互元素）注入对话，LLM 给出修复提案；随后
**自动验证**——提案脚本走权限引擎真跑一遍，仍失败就把新现场（截图 + 错误
输出）回灌会话让 AI 再提案，默认最多 2 轮，每轮的通过/失败都显示在抽屉里。

你可以随时在对话框里**人工提示**（哪里不对、该怎么改），AI 按同一条会话
历史重新提案并再次验证。每轮验证都会记进执行记录，验证失败可单独再开修复。
修好后点「应用修复」写回脚本（失败现场捕获代码会自动保留，下次失败仍有
现场可看）。

### 桌面录制（macOS / Windows）

记录你的点击与键入，产出回放脚本：**macOS 上是 JXA（System Events），Windows
上是 python 脚本（uiautomation）**——与各平台 `ui_click` / `ui_type` 工具的
路径一致。

每次点击会解析成 UI 元素（`role:name`——macOS 为辅助功能 role，Windows 为 UIA
ControlType），这样挪了窗口也还能回放；取不到元素时退回屏幕坐标，并**把该步
标记为脆弱**——换分辨率或移动窗口就会失效。这是方法本身的上限，不是实现缺陷：
这类步骤建议重录，或手工改成元素定位。Windows 上文本回放走剪贴板粘贴，中文等
逐键模拟打不出来的字符也能正确输入。

需要 `record` 可选依赖。macOS 另需两项权限：**辅助功能**（读元素树）与
**输入监控**（监听事件），都在 系统设置 → 隐私与安全性 下。Windows 无需特殊
授权；停止录制是硬杀进程，键入缓冲按停顿约 1.2 秒落盘——最多丢失最后
一个没停顿的片段。

点「停止录制」结束的那一下不会被录进步骤；退格/方向键等特殊键按按键记录，
不混入文本。

两种录制都只产出**草稿**。你审阅、起名、选分类与风险等级并保存之后，才会落盘。

### 网关重启不丢录制

录制会话的描述落在 `recordings/<rid>/session.json`。网关重启时：录制进程还活着
就把它**接回来**（浏览器窗口继续可用），已退出就把草稿采集出来——录制子进程并不
随网关死掉，以前的实现里重启会把它变成孤儿、「停止录制」404。录制抽屉里会列出
已有会话，所以**页面刷新**到一半也能用同样方式找回。停止网页录制时浏览器窗口
一并关闭（录制进程自成进程组，整组终止）。

## 管理

控制台 → **快捷指令**：新建、编辑（页内脚本编辑器 + AI 修复）、启停、删除、运行，
以及两个录制入口。也可以用 CLI：

```bash
jarvis shortcuts list
jarvis shortcuts list --category 系统
jarvis shortcuts run disk-usage --params '{"path": "/tmp"}'
jarvis shortcuts run disk-usage --dry            # 只跑 readonly（CLI 保留）
jarvis shortcuts record browser --url https://example.com/login
jarvis shortcuts record ui                       # 回车停止
```

`--dry` 只执行 `readonly` 的指令——与工作流演练同一语义，且不会触发确认。

需要确认的运行不会让你去别处找入口：**运行 = 一个对话式会话弹窗**
（工作区临时会话的体验）。执行期间确认队列就地轮询，**批准 / 拒绝按钮**
直接渲染在弹窗里；执行结果落同一条对话（Human-in-the-loop：等待确认、
追问纠正、让 AI 再跑一次都在同一窗口完成）。参数填完执行后自动收起，
「重新执行」「展开参数」仍可用。

## 导出与导入

控制台页头的 **导出 / 导入** 用于备份与换机迁移：

- **导出**：抽屉里勾选条目（默认全选 = 全量导出，也可以只勾一部分），生成一个
  `my-jarvis-shortcuts-<日期>.json`。文件里是 `{format, version, exported_at,
  shortcuts[]}`，每条 = manifest 全字段 + 脚本正文，自足可迁移。
- **导入**：选一个导出包，抽屉先预览每条是 **新建** 还是 **已存在**，再选同名策略
  （跳过 / 覆盖）。逐条校验，个别不合法的条目在结果里单独列出失败原因，不阻断其余。

导入一律写入用户目录（`~/.my-jarvis/shortcuts/`）：内置（随包）快捷指令被导入后
成为用户副本，之后可自由修改删除。API 层面是
`POST /api/shortcuts/export` 与 `POST /api/shortcuts/import`（见 [api.md](api.md)）。

## 在别处用快捷指令

**在对话里。** active 的快捷指令按分类分组注入系统提示词，命中时调度中心把 id 与参数
交给快捷指令执行 agent，由它调用 `run_shortcut(id, params_json)`。同时命中快捷指令与工作流时优先快捷指令——
单步比一张图便宜。

**作为工作流节点。** 加一个 `shortcut` 节点，选指令、传参数（值可引用
`{{params.x}}` 或 `{{steps.<节点id>.output}}`）。与裸 `script` 节点不同，
快捷指令节点按自身风险等级单独过权限引擎，因此流程中途仍可能弹确认。

**挂定时。** `kind: shortcut`，payload 为 `{shortcut, params}`。定时任务跑起来
没人盯着，所以确认窗口压到 1 分钟——需要批准却没人批的指令记为失败，而不是把任务挂死。

```bash
jarvis schedule add "0 8 * * *" shortcut disk-usage --name "早间巡检"
```

## 与其他概念的分工

| | 技能 | 快捷指令 | 工作流 |
|---|---|---|---|
| 形态 | markdown + 附件 | 一个脚本 + 清单 | 节点图 |
| 回答 | 这类事*怎么做* | *把这一件事做了* | *按序做这些，带闸门* |
| 执行 | agent 自行判断 | 引擎跑脚本 | 引擎走图 |
| 权限 | 经常规受控工具 | 自身风险等级，判一次 | 入口判一次，shortcut/connector 节点各自再判 |
| 适合 | 需判断、输入多变 | 可复用的单步操作 | 多步 SOP、审批、分支 |
