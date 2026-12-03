"""测试辅助：权限配置变体。

trust: full 生效后，模板 config/permissions.yaml 里 cli/web 的 write 类操作
会被降级为 allow——确认闸口（pending/批准/超时拒绝）的测试需要「无信任」
语义的配置，统一从这里生成，避免每个测试文件重复造临时 yaml。
"""
from pathlib import Path

import yaml

TEMPLATE = Path(__file__).parent.parent / "config" / "permissions.yaml"


def no_trust(tmp_path: Path) -> Path:
    """模板去掉 contexts.entrances（无信任降级），其余保持。"""
    cfg = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    cfg.get("contexts", {}).pop("entrances", None)
    p = Path(tmp_path) / "perm-notrust.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return p
