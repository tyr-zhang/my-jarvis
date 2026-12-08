# 笔记本

NotebookLM 式的资料工作台：把**资料来源**收进笔记本，**与来源对话**，然后
一键生成**PPT（.pptx）**、**HTML 幻灯片**与**思维导图**。

## 布局

笔记本页沿用 NotebookLM 的形状：**对话窗口**是主区；旁边的工具条放着
**资料来源**与**生成物**两个可切换面板。「添加来源」弹窗提供三种入口：
**链接**（服务端抓取网页正文——仅公网 http/https，本机/内网地址拒绝，
单页 ≤2MB）、**上传文件**（.md/.txt，≤2MB）、**粘贴文本**（≤20 万字符，
每个笔记本 ≤50 条）。

## 与来源对话

对话窗口只基于笔记本的资料回答——提示词要求模型如实引用资料覆盖的内容、
资料没有的就说"资料中没有"，不编造。会话按笔记本存储
（`<data>/notebooks/<id>/chat.json`，最近 200 条），最近几轮进模型上下文；
一键清空。

## 概念

- **笔记本** — 命名的容器（`<data>/notebooks/<id>/`），装着自己的来源、
  会话与生成物。
- **来源** — 一段文本：粘贴、上传或从 URL 抓取。来源原样落盘，生成时整包
  喂给模型（单篇截断 1.2 万字符，总量 6 万上限）。
- **生成物** — 登记在笔记本 manifest 里的生成文件：`deck-*.pptx`、
  `deck-*.html`（单文件幻灯片：方向键/点击翻页，浏览器直接打开可离线放映）、
  `mindmap-*.html`（可折叠思维树，数据内嵌文件）。

## 生成

在**生成物** TAB 输入可选要求（受众、页数、重点——如"面向管理层，10 页以内，
突出结论"），点三个按钮之一。生成是**直连模型**——不走 Orchestrator 对话，
所以只花几十秒，也不会碰你的工具与权限。提示词要求模型只用资料、不编造，
资料没覆盖的如实留白；输出是严格 JSON，服务端先校验（页数/节点上限）再落盘。

- **PPT** → python-pptx 生成真正的 .pptx（标题页 + 内容页 + 演讲备注）。
- **HTML 幻灯片** → 单文件 HTML（不引用任何外部资源）。
- **思维导图** → 可折叠树；控制台里按结构即时渲染，下载的文件可离线查看。

## 管理

控制台可新建/改名/删除笔记本，增删查看来源；生成物可预览（HTML 幻灯片与
思维导图内嵌预览，PPTX 走下载）与下载。
REST：`GET/POST/DELETE /api/notebooks`、`GET/PUT /api/notebooks/{id}`、
`POST /api/notebooks/{id}/sources[|/upload|/link]`、`GET/DELETE
/api/notebooks/{id}/sources/{sid}`、`GET/POST/DELETE /api/notebooks/{id}/chat`、
`POST /api/notebooks/{id}/generate`、
`GET /api/notebooks/{id}/artifacts/{aid}[/download]`。
