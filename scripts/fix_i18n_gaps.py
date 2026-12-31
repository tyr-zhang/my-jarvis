"""补齐 webui 里 t("…") 的多语言缺口，生成 i18n.js 末尾的 I18N_GAP_FIX 块。

用法：uv run python scripts/fix_i18n_gaps.py

- 英文文案来自 scripts/i18n_gap_en.json（人工校对，key 是简中原文）。
- 繁中由现有字典的短语/字符对应推导，少量词用 TW_OVERRIDES 覆盖。
- 幂等：重复运行会先删掉旧的 I18N_GAP_FIX 块再重新生成。
"""

from __future__ import annotations

import collections
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBUI = ROOT / "my_jarvis" / "webui"
EN_PATH = ROOT / "scripts" / "i18n_gap_en.json"
BLOCK_START = "var I18N_GAP_FIX = {"
TW_OVERRIDES = {
    "冻": "凍",
    "将": "將",
    "击": "擊",
    "顶栏": "頂欄",
    "汇总": "匯總",
    "入口": "入口",
    "主题": "主題",
    "欢迎": "歡迎",
    "支持": "支援",
    "总览": "總覽",
    "跳转": "跳轉",
    "两步": "兩步",
    "电脑": "電腦",
    "智谱": "智譜",
    "通义": "通義",
    "筛选": "篩選",
    "调用": "呼叫",
    "剩余": "剩餘",
    "显示": "顯示",
    "记录": "記錄",
    "联网": "聯網",
    "默认": "預設",
    "设置": "設定",
    "配置": "設定",
    "继续": "繼續",
    "导入": "匯入",
    "导出": "匯出",
    "启动": "啟動",
    "关闭": "關閉",
    "删除": "刪除",
    "添加": "新增",
    "创建": "建立",
    "编辑": "編輯",
}


def runtime_dict() -> dict:
    """读取基础字典（排除自己生成的 GAP_FIX 块，保证重跑结果一致）。"""
    text = (WEBUI / "i18n.js").read_text(encoding="utf-8")
    if BLOCK_START in text:
        head, rest = text.split(BLOCK_START, 1)
        _, tail = rest.split("I18N_DICT.en[k] = I18N_GAP_FIX[k][1];\n});\n", 1)
        text = head + tail
    out = subprocess.run(
        [
            "node",
            "-e",
            (
                'const fs=require("fs"),vm=require("vm");'
                'const c={localStorage:{getItem:()=>"zh-CN"},console};'
                "vm.createContext(c);"
                'vm.runInContext(fs.readFileSync(0,"utf8"),c);'
                "console.log(JSON.stringify(c.I18N_DICT));"
            ),
        ],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def used_keys() -> set[str]:
    keys: set[str] = set()
    for p in sorted(WEBUI.glob("*.js")):
        if p.name == "i18n.js":
            continue
        keys.update(re.findall(r'\bt\("([^"]+)"\)', p.read_text(encoding="utf-8")))
    return keys


def converters(d: dict):
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for k, v in d["zh-TW"].items():
        if len(k) == len(v):
            for a, b in zip(k, v):
                if a != b and ord(a) > 0x2E80 and ord(b) > 0x2E80:
                    votes[a][b] += 1
    cmap = {
        a: c.most_common(1)[0][0]
        for a, c in votes.items()
        if c.most_common(1)[0][1] >= 10
    }
    phrases = sorted(
        (
            (k, v)
            for k, v in d["zh-TW"].items()
            if len(k) >= 2 and k != v and re.search(r"[一-鿿]", k)
        ),
        key=lambda x: -len(x[0]),
    )
    return phrases, cmap


def to_tw(text: str, phrases, cmap: dict) -> str:
    for phrase, override in sorted(TW_OVERRIDES.items(), key=lambda x: -len(x[0])):
        text = text.replace(phrase, override)
    for k, v in phrases:
        if k in text:
            text = text.replace(k, v)
    return "".join(cmap.get(c, c) for c in text)


def main() -> int:
    d = runtime_dict()
    en_map = json.loads(EN_PATH.read_text(encoding="utf-8"))
    phrases, cmap = converters(d)
    missing = sorted(
        k for k in used_keys() if not d["en"].get(k) or not d["zh-TW"].get(k)
    )
    entries = {}
    for k in missing:
        en = en_map.get(k)
        if not en:
            raise SystemExit(f"missing English translation for: {k!r}")
        entries[k] = [to_tw(k, phrases, cmap), en]
    block = (
        BLOCK_START
        + "\n"
        + "".join(
            f"  {json.dumps(k, ensure_ascii=False)}: "
            f"[{json.dumps(v[0], ensure_ascii=False)}, "
            f"{json.dumps(v[1], ensure_ascii=False)}],\n"
            for k, v in entries.items()
        )
        + "};\nObject.keys(I18N_GAP_FIX).forEach(function(k){\n"
        '  I18N_DICT["zh-TW"][k] = I18N_GAP_FIX[k][0];\n'
        "  I18N_DICT.en[k] = I18N_GAP_FIX[k][1];\n"
        "});\n"
    )
    path = WEBUI / "i18n.js"
    text = path.read_text(encoding="utf-8")
    if BLOCK_START in text:
        head, rest = text.split(BLOCK_START, 1)
        _, tail = rest.split("I18N_DICT.en[k] = I18N_GAP_FIX[k][1];\n});\n", 1)
        text = head + tail
    path.write_text(text.rstrip() + "\n\n" + block, encoding="utf-8")
    print(f"generated {len(entries)} gap translations in {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
