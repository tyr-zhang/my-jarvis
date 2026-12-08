# 笔记本

NotebookLM 式的资料工作台：把**资料来源**收进笔记本，然后一键基于来源生成
**PPT（.pptx）**、**HTML 幻灯片**与**思维导图**。

## 概念

- **笔记本** — 命名的容器（`<data>/notebooks/<id>/`），装着自己的来源与生成物。
- **来源** — 一段文本：直接粘贴（≤20 万字符）或上传文本文件（.md/.txt，≤2MB）。
  来源原样落盘，生成时整包喂给模型（单篇截断 1.2 万字符，总量 6 万上限）。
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

笔记本入口在导航里「工作区」旁。控制台可新建/改名/删除笔记本，增删查看
来源；生成物可预览（HTML 幻灯片与思维导图内嵌预览，PPTX 走下载）与下载。
REST：`GET/POST/DELETE /api/notebooks`、`GET/PUT /api/notebooks/{id}`、
`POST /api/notebooks/{id}/sources[|/upload]`、`GET/DELETE
/api/notebooks/{id}/sources/{sid}`、`POST /api/notebooks/{id}/generate`、
`GET /api/notebooks/{id}/artifacts/{aid}[/download]`。
