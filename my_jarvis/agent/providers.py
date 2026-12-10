"""模型服务提供商注册表：控制台"添加模型"的下拉选项。

每个 provider 给出 OpenAI 兼容的默认 base_url（可覆盖）；模型列表从
`{base_url}/models` 拉取（GET /api/config/list-models 代理）。
"""

from __future__ import annotations

PROVIDERS: tuple[dict, ...] = (
    {"key": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1"},
    {"key": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1"},
    {
        "key": "moonshot",
        "label": "Moonshot Kimi",
        "base_url": "https://api.moonshot.cn/v1",
    },
    {
        "key": "zhipu",
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
    },
    {
        "key": "qwen",
        "label": "阿里通义 Qwen",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    },
    {
        "key": "doubao",
        "label": "字节豆包（方舟）",
        "base_url": "https://ark.cn-beijing.aliyuncs.com/api/v3",
    },
    {
        "key": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
    },
    {
        "key": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
    },
    {
        "key": "ollama",
        "label": "Ollama（本地）",
        "base_url": "http://127.0.0.1:11434/v1",
    },
    {
        "key": "lmstudio",
        "label": "LM Studio（本地）",
        "base_url": "http://127.0.0.1:1234/v1",
    },
    {"key": "custom", "label": "自定义（OpenAI 兼容）", "base_url": ""},
)


def get_provider(key: str) -> dict | None:
    """按 key 取 provider 定义；未知 key 视为 custom。"""
    for p in PROVIDERS:
        if p["key"] == key:
            return p
    return None


def provider_label(key: str) -> str:
    p = get_provider(key)
    return p["label"] if p else (key or "")
