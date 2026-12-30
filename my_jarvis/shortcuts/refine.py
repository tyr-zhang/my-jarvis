"""录制草稿的 LLM 后处理：整理脚本 + 生成说明 + 提炼参数 + 自动 ID + 验证。

在录制保存前调用：LLM 拿到原始脚本 → 返回整理结果 → 服务端验证 → 预填表单。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger("jarvis.shortcuts.refine")

_SYSTEM = """你是脚本整理器。分析用户录制的自动化脚本，返回整理后的 JSON。只输出 JSON，不要任何解释、不要 markdown 代码块。

JSON 结构：
{
  "id": "短横线小写英文 slug（如 check-disk-usage）",
  "name": "中文简短名字（如：查看磁盘占用）",
  "description": "Step By Step 操作说明，每步一行，按用户的实际操作过程逐步描述（如：\\n1. 打开 {{params.url}} 报表页\\n2. 在「开始日期」输入 {{params.start}}\\n3. 点击「导出」按钮，等待文件下载"),
  "script_text": "清理后的脚本（去掉冗余等待/调试代码/无意义行，保持参数占位符不变）",
  "params": {"参数名": {"type": "string", "description": "这个参数做什么用", "default": "合理默认值", "required": true, "secret": false}},
  "category": "办公|文件|系统|网页|开发|其他",
  "subcategory": "简短子分类（如：巡检|报表|清理）"
}

规则：
- {{params.xxx}} 占位符保持原样（已由录制器清洗产生）
- `_vault_secret(...)` 是可执行取密调用，不是字符串：所有调用及其 `def _vault_secret` helper 必须原样保留，不得在两侧加引号
- 敏感参数必须保留原有 `secret: true`、`required` 与类型，不得删除参数、填写密码默认值或写入任何明文凭据
- 不要发明参数——只整理已有占位符和取密调用
- description 必须是 Step By Step 格式（编号列表），写成用户的操作序列：打开哪个 url、点击哪个按钮/菜单、输入什么内容——类似 playwright-cli 一步步的操作指令
- description 只写有业务含义的操作；打开浏览器/新建标签页、等待页面加载、清理上下文/重置状态、关闭浏览器这类机械步骤一律省略
- script_text 只做清理（删无用行），不改逻辑
- id 用英文小写+连字符，从 name 的含义推导"""


async def refine_draft(script_text: str, mode: str) -> dict:
    """录制草稿 → LLM 整理结果。"""
    from my_jarvis.agent.core import _client_for, _resolve_route

    name, base_url, api_key, _, _env = _resolve_route("light")
    client = _client_for(base_url, api_key)

    prompt = f"""录制的脚本（{"浏览器" if mode == "browser" else "桌面"}录制）：

```
{script_text[:8000]}
```

请整理。"""
    resp = await client.chat.completions.create(
        model=name,
        temperature=0.1,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": prompt},
        ],
    )
    raw = (resp.choices[0].message.content or "").strip()
    raw = re.sub(r"^```[\w]*\n?|\n?```$", "", raw)
    try:
        return json.loads(raw)
    except Exception:
        return {"error": f"LLM 返回的不是合法 JSON: {raw[:200]}"}


async def fix_script(
    script_text: str, failing_line: str, error_output: str, kind: str
) -> dict:
    """调试失败的脚本 → LLM 修复建议。LLM/网络异常返回结构化 error（不冒泡 500）。"""
    from my_jarvis.agent.core import _client_for, _resolve_route

    try:
        name, base_url, api_key, _, _env = _resolve_route("light")
        if not api_key:
            return {
                "error": "未找到 API key（环境变量与钥匙串均无），无法调用 LLM 修复"
            }
        client = _client_for(base_url, api_key)
    except Exception as e:
        return {"error": f"模型路由不可用：{str(e)[:200]}"}

    prompt = f"""这是一个 {kind} 自动化脚本，执行时某一步失败了。

完整脚本：
```
{script_text[:6000]}
```

失败的行：
```
{failing_line}
```

错误输出：
```
{error_output[:2000]}
```

请分析失败原因并返回修复后的完整脚本。只输出 JSON：
{{"explanation": "失败原因的中文解释（一两句话，普通人能懂）", "fixed_script": "修复后的完整脚本"}}"""
    try:
        resp = await client.chat.completions.create(
            model=name, temperature=0.1, messages=[{"role": "user", "content": prompt}]
        )
    except Exception as e:
        return {"error": f"LLM 调用失败：{str(e)[:200]}"}
    raw = (resp.choices[0].message.content or "").strip()
    raw = re.sub(r"^```[\w]*\n?|\n?```$", "", raw)
    try:
        return json.loads(raw)
    except Exception:
        return {"error": f"LLM 返回的不是合法 JSON: {raw[:200]}"}


# ── 交互式修复会话：失败现场（截图 vision）+ 多轮人工纠正 ──


def _failure_scene(run_id: str) -> dict:
    """读取失败现场：截图 base64 + failure.json 摘要。无现场 → 空字典。"""
    import base64

    from my_jarvis.gateway.paths import DATA_DIR

    d = DATA_DIR / "shortcut_failures" / run_id
    out: dict = {}
    f = d / "failure.json"
    if f.is_file():
        try:
            out["info"] = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    png = d / "failure.png"
    if png.is_file():
        out["screenshot_b64"] = base64.b64encode(png.read_bytes()).decode("ascii")
    return out


def _fix_chat_path(run_id: str) -> Path:
    from my_jarvis.gateway.paths import DATA_DIR

    d = DATA_DIR / "shortcut_failures" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "fix-chat.json"


def _load_fix_chat(run_id: str) -> list[dict]:
    p = _fix_chat_path(run_id)
    if not p.is_file():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("messages", [])
    except Exception:
        return []


def _load_fix_doc(run_id: str) -> dict:
    """完整会话文档（messages / proposal / validation）。无文件 → 空。"""
    p = _fix_chat_path(run_id)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_fix_chat(run_id: str, messages: list[dict], proposal: dict) -> None:
    doc = _load_fix_doc(run_id)
    doc["messages"] = messages
    doc["proposal"] = proposal
    _fix_chat_path(run_id).write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _save_validation(run_id: str, validation: dict) -> None:
    """自动验证汇总落盘（验证轮次状态供 GET 文档与前端展示）。"""
    doc = _load_fix_doc(run_id)
    doc["validation"] = validation
    _fix_chat_path(run_id).write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _parse_fix_json(raw: str) -> dict:
    raw = re.sub(r"^```[\w]*\n?|\n?```$", "", raw.strip())
    try:
        return json.loads(raw)
    except Exception:
        return {"error": f"LLM 返回的不是合法 JSON: {raw[:200]}"}


async def _fix_llm_call(messages: list[dict]) -> str:
    """修复会话的 LLM 调用（异步；messages 支持 vision content parts）。

    LLM/路由异常统一转 RuntimeError（端点转结构化 error，不冒泡 500）。
    """
    from my_jarvis.agent.core import _client_for, _resolve_route

    try:
        name, base_url, api_key, _, _env = _resolve_route("light")
        if not api_key:
            raise RuntimeError("未找到 API key（环境变量与钥匙串均无）")
        client = _client_for(base_url, api_key)
        resp = await client.chat.completions.create(
            model=name, temperature=0.1, messages=messages
        )
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"LLM 调用失败：{str(e)[:200]}")
    content = (resp.choices[0].message.content or "").strip()
    return re.sub(r"^```[\w]*\n?|\n?```$", "", content)


def _fix_scene_messages(script_text: str, script_kind: str, run_id: str) -> list[dict]:
    """失败现场 → 修复会话的首条 user 消息（含截图 vision parts）。"""
    scene = _failure_scene(run_id)
    info = scene.get("info") or {}
    text = f"""这是一个 {script_kind} 快捷指令脚本，网页自动化执行失败。

当前脚本：
```
{script_text[:6000]}
```

失败信息：
{(info.get("error") or "(未知)")[:500]}
失败时的页面 URL：{info.get("url") or "(未知)"}

页面上可见的可交互元素（截断）：
{json.dumps(info.get("elements", []), ensure_ascii=False)[:3000]}

请结合截图修复脚本。只输出 JSON：
{{"explanation": "失败原因与修复思路（中文，一两句话）", "fixed_script": "修复后的完整脚本"}}

规则：
- 若脚本包含 my-jarvis 注入的失败捕获辅助（_jarvis_dump_failure 及
  with sync_playwright 处的 try/except 包装），修复后的脚本必须原样保留；
- 下拉控件（select2 / antd Select）先点开下拉框、等选项可见，再点选项；
  选项点不到就先截图诊断是哪个下拉没展开；"""
    parts: list[dict] = [{"type": "text", "text": text}]
    if scene.get("screenshot_b64"):
        parts.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{scene['screenshot_b64']}"
                },
            }
        )
    return [{"role": "user", "content": parts}]


async def fix_chat_start(sc, run_id: str) -> dict:
    """开启交互式修复会话：失败现场（含截图）→ LLM 修复提案。会话持久化。"""
    messages = _fix_scene_messages(sc.script_text(), sc.script_kind, run_id)
    content = await _fix_llm_call(messages)
    proposal = _parse_fix_json(content)
    messages.append({"role": "assistant", "content": content})
    _save_fix_chat(run_id, messages, proposal)
    return {
        "proposal": proposal,
        "screenshot_b64": _failure_scene(run_id).get("screenshot_b64"),
    }


async def fix_chat_turn(sc, run_id: str, message: str) -> dict:
    """人工纠正：用户消息追加进会话 → LLM 重新出提案。"""
    messages = _load_fix_chat(run_id)
    if not messages:
        raise ValueError("修复会话不存在（从失败的运行进入）")
    messages.append({"role": "user", "content": message})
    content = await _fix_llm_call(messages)
    proposal = _parse_fix_json(content)
    messages.append({"role": "assistant", "content": content})
    _save_fix_chat(run_id, messages, proposal)
    return {"proposal": proposal}


async def fix_chat_round(sc, run_id: str, scene: dict, output: str,
                         round_no: int) -> dict:
    """自动验证失败：新现场（截图/错误/输出）反馈进会话 → LLM 重新出提案。"""
    messages = _load_fix_chat(run_id)
    if not messages:
        raise ValueError("修复会话不存在（从失败的运行进入）")
    info = scene.get("info") or {}
    text = f"""第 {round_no} 轮自动验证失败——上一版修复脚本跑完仍有错误。

执行输出（stdout+stderr 末段）：
```
{(output or "(无输出)")[:2500]}
```

失败信息：{(info.get("error") or "(未知)")[:500]}
失败时的页面 URL：{info.get("url") or "(未知)"}

失败时页面上可见的可交互元素（截断）：
{json.dumps(info.get("elements", []), ensure_ascii=False)[:2500]}
"""
    if scene.get("screenshot_b64"):
        text += "\n本轮失败时的页面截图见附图。"
    parts: list[dict] = [{"type": "text", "text": text}]
    if scene.get("screenshot_b64"):
        parts.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{scene['screenshot_b64']}"
                },
            }
        )
    messages.append({"role": "user", "content": parts})
    content = await _fix_llm_call(messages)
    proposal = _parse_fix_json(content)
    messages.append({"role": "assistant", "content": content})
    _save_fix_chat(run_id, messages, proposal)
    return {"proposal": proposal}
