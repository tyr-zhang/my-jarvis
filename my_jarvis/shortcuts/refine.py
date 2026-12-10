"""录制草稿的 LLM 后处理：整理脚本 + 生成说明 + 提炼参数 + 自动 ID + 验证。

在录制保存前调用：LLM 拿到原始脚本 → 返回整理结果 → 服务端验证 → 预填表单。
"""

from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("jarvis.shortcuts.refine")

_SYSTEM = """你是脚本整理器。分析用户录制的自动化脚本，返回整理后的 JSON。只输出 JSON，不要任何解释、不要 markdown 代码块。

JSON 结构：
{
  "id": "短横线小写英文 slug（如 check-disk-usage）",
  "name": "中文简短名字（如：查看磁盘占用）",
  "description": "Step By Step 操作说明，每步一行，从脚本行为推导（如：\\n1. 扫描指定目录\\n2. 按大小排序\\n3. 取前 10 项"),
  "script_text": "清理后的脚本（去掉冗余等待/调试代码/无意义行，保持参数占位符不变）",
  "params": {"参数名": {"type": "string", "description": "这个参数做什么用", "default": "合理默认值"}},
  "category": "办公|文件|系统|网页|开发|其他",
  "subcategory": "简短子分类（如：巡检|报表|清理）"
}

规则：
- {{params.xxx}} 占位符保持原样（已由录制器清洗产生）
- 不要发明参数——只整理已有占位符
- description 必须是 Step By Step 格式（编号列表）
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
