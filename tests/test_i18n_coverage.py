"""WebUI 多语言覆盖守卫：每个 t("…") 键都要有非空 en / zh-TW 文案。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEBUI = ROOT / "my_jarvis" / "webui"

HARNESS = r"""
const fs=require("fs"), vm=require("vm");
const ctx={localStorage:{getItem:()=>"zh-CN"}, console:console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"), ctx);
const d=ctx.I18N_DICT, used=new Set(), missing=[];
for(const f of fs.readdirSync(process.argv[2]).filter(x=>x.endsWith(".js")&&x!=="i18n.js")){
  const s=fs.readFileSync(process.argv[2]+"/"+f,"utf8");
  for(const m of s.matchAll(/\bt\("([^"]+)"\)/g)){
    used.add(m[1]);
    for(const lang of ["en","zh-TW"])
      if(typeof d[lang][m[1]]!=="string"||!d[lang][m[1]]) missing.push(lang+":"+m[1]);
  }
}
const block=fs.readFileSync(process.argv[1],"utf8").split("var I18N_GAP_FIX = {",2)[1];
const bad=[];
for(const m of block.matchAll(/^  "((?:[^"\\]|\\.)*)": \[/gm)){
  const k=JSON.parse('"'+m[1]+'"');
  for(const lang of ["en","zh-TW"])
    if(typeof d[lang][k]!=="string"||!d[lang][k]) bad.push(lang+":"+k);
}
console.log(JSON.stringify({used:used.size, missing, bad}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_every_used_label_has_both_locales():
    r = subprocess.run(
        ["node", "-e", HARNESS, str(WEBUI / "i18n.js"), str(WEBUI)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["used"] > 1300
    assert out["missing"] == [], out["missing"][:10]
    assert out["bad"] == []


def test_gap_fix_block_is_bilingual_and_idempotent_source_exists():
    catalog = (WEBUI / "i18n.js").read_text(encoding="utf-8")
    assert "var I18N_GAP_FIX = {" in catalog
    assert "I18N_DICT.en[k] = I18N_GAP_FIX[k][1]" in catalog
    assert (ROOT / "scripts" / "i18n_gap_en.json").is_file()
    assert (ROOT / "scripts" / "fix_i18n_gaps.py").is_file()
