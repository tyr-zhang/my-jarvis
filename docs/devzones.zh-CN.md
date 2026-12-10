# 开发区

[English](devzones.md) · **简体中文**

一个开发区 = **一个命名的代码目录 + 在其中运行的编码代理历史**。my-jarvis 把你
已有的编码 CLI——CodeBuddy、Claude Code、Codex、opencode、Cursor Agent——当作
受管子进程来驱动：启动过权限引擎、输出落日志、完成后推送回来。

| | 回答的问题 | 存放位置 |
|---|---|---|
| **开发区** | 在哪个代码目录干活？ | `~/.my-jarvis/devzones/<id>/manifest.yaml` |
| **代理档案** | 用哪个 CLI、怎么调？ | `~/.my-jarvis/agents/<name>.yaml` |
| **代理运行** | 干得怎么样？ | `jarvis.db`（`agent_runs` 表）+ 每次运行的日志 |

开发区刻意保持轻量——就是一个命名目录。它**不是**工作区子类型：对话住在工作区，
开发区住代码。任何对话里点名某个区干活，都不需要切换什么。

## 代理档案

档案是可编辑的命令模板，以数组存储（直接 exec，不经 shell，没有注入面），
`{prompt}` 是唯一占位符：

```yaml
# ~/.my-jarvis/agents/codebuddy.yaml（或随包内置的同名模板）
name: codebuddy
description: 腾讯 CodeBuddy Code（-p 非交互输出）
command: ["codebuddy", "-p", "{prompt}", "--output-format", "text"]
detect: codebuddy          # which() 探测安装
timeout_min: 30
risk: write
```

随包内置 `codebuddy`、`cursor-agent`、`opencode`、`claude`、`codex` 五个模板
（按各 CLI 的真实参数核对过）。编辑保存的是用户目录副本，覆盖同名内置档案——
随包文件永不动。装了的 CLI 在控制台里自动点亮。

## 代理的两种跑法

区页是左右布局（左=区列表，仿工作区页）；选中区的右侧有两个 tab，代理
档案在页头「新建开发区」旁的按钮里（抽屉，仿工作区新建项目的做法）：

- **终端** —— 区目录里的交互 PTY 会话：点「启动代理」以 TUI 形态拉起
  （和在自己终端里跑一样——颜色、按键、窗口尺寸同步，xterm.js 渲染），
  或「Shell」起纯 shell。关掉页面只是断开，会话后台继续，可随时接回。
  **Windows** 经 pywinpty 使用 ConPTY 真终端（旧版本回落 winpty），同一套
  界面和 TUI 照常工作；仅当 pywinpty 不可用时才退化为管道。
- **任务** —— 一次性派发：代理的 `-p` 单发形态 + 任务描述，后台执行、
  完成推送，下方是全部运行历史。
- **目标（Goals）** —— 后台目标循环（对齐 Claude Code 的 ralph-loop）：
  只填**目标**和**轮数**（默认 5）；结束标志内置为 `DONE`。每轮把目标
  （+ 上一轮输出尾部）one-shot 派发给代理，轮结束后检查日志尾部是否出现结束
  标志——出现即**完成**，否则继续下一轮直到轮数用尽（**轮数用尽**）。
  claude 代理的目标以单条 `/ralph-loop:ralph-loop` 命令派发
  （`--completion-promise DONE --max-iterations <n>`，循环由插件在会话内驱动），
  插件缺失时自动安装。每轮启动
  都过权限引擎（确认面 `goal-<id>` 直接渲染在目标卡片上，「始终允许」学到的
  规则会让后续轮次免确认）；取消会停掉循环并进行中的一轮。每张目标卡带
  **输出**查看器：最新输出全文 + 各轮运行行（状态/exit/尾部预览，可点进
  完整日志），运行中自动轮询。目标存
  `<zone>/runs/goals.json`；网关重启会把运行中的目标标记中断。
从对话或 CLI：

```bash
jarvis zones list
jarvis zones run my-repo codebuddy "修复登录页在 Safari 下错位的问题，跑通测试"
jarvis zones attach <run_id>     # 附加到进行中的运行
jarvis zones log <run_id>
jarvis zones stop <run_id>
```

`zones run` **实时跟随代理输出**——靠运行端点的 `?since=` 字节偏移增量，
输出落地即打印，结束给一行状态/exit 汇总。`Ctrl+C` 会问你是否停止运行：
自己启动的（`run`）默认**停**，只是附加观看的（`attach`）默认**留**——
中断后随时可以再 attach 回来。

一次运行：

1. **过权限引擎**。任务和终端会话都过——而且**所有交互终端一律按写级判定**，
   与档案的 risk 标签无关：PTY 本身就是任意执行（里面的程序随时可以起 shell），
   readonly 对它没有意义。批准框就地在发起处弹出。
2. **永不阻塞**。任务启动即返回、完成推送摘要；终端会话在页面里实时流。
   都以独立进程组运行（停止时整组终止）。
3. **输出落文件**（`devzones/<区>/runs/<run_id>.log`）——stdout/stderr 直写磁盘，
   网关重启运行也不断。
4. **完成即推送**：状态、exit code、耗时与末 20 行输出，推回发起它的对话或控制台。

交互式代理会话和其他运行一样记入区的运行历史（状态、exit、日志文件）；
通用 shell 不落日志——PTY 会回显你敲的字符，日志等于把密码记下来。

对话侧 agent 有 `run_code_agent(zone, agent, task)`（立即返回、过闸门）和
`code_agent_status(run_id)`（只读）。系统提示词里列着你的开发区和**已安装**的
代理档案，模型会把编码任务路由过去："在支付服务里让 codebuddy 看看测试为什么挂"
直接可用。

## 环境策略：与连接器刻意相反

MCP 连接器的子进程拿**最小**环境——它们是任意的第三方 server，不能看到网关的
模型 key。编码代理**相反**：那是你自己的 CLI，用你 shell 里的自有凭据工作。
因此代理运行继承完整环境，与 `run_command` 同策略。权限引擎管住**启动**这一下；
代理进程内部做什么由它自己的治理负责（这些 CLI 有各自的权限体系）。

## 崩溃恢复

代理子进程日志直写文件、自成进程组，网关挂掉后仍活着。启动时对 `running` 状态
的运行按 pid 校验：还活着 → 重挂监控，进程退出时收尾记录（无推送——发起上下文
已丢）；死了 → 标记 `interrupted`。

## 本期没有的（roadmap）

- 工作流还没有代理运行节点（`devagent` 节点——"先跑测试，挂了让代理修，人工审
  diff"——是规划的下一步）。
- 没有 diff 审查界面：代理干活，diff 照常在你的编辑器里看。
