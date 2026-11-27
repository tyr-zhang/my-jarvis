"""use_skill 工具：agent 按需加载技能（SKILL.md 方法论）正文。"""
from __future__ import annotations

from agents import function_tool

from my_jarvis.skills.registry import load_skills, read_skill_file


@function_tool
async def use_skill(name: str) -> str:
    """加载一个技能的方法论文档（SKILL.md），按其指引执行后续操作。

    相关任务应先调用本工具获取做法（步骤/注意事项/参数约定），再用常规工具执行；
    指引中引用的 bundle 文件可用 run_command 的 cat 读取。

    name: 技能名（见系统提示词的可用技能清单）
    """
    s = next((x for x in load_skills() if x.name == name), None)
    if s is None:
        avail = "、".join(x.name for x in load_skills()) or "（无）"
        return f"技能 {name} 不存在。可用技能: {avail}"
    if not s.is_active():
        return f"技能 {name} 已禁用。"
    header = f"# 技能《{s.name}》\n{s.description}\n"
    files = (f"\n[附件（可用 cat 读取）]: {', '.join(s.files)}" if s.files else "")
    return header + s.body[:8000] + files


@function_tool
async def read_skill_file(name: str, path: str) -> str:
    """读取技能 bundle 内的附件文件（脚本/参考资料）。只读，须在技能目录内。

    name: 技能名
    path: 附件相对路径（见 use_skill 返回的附件清单）
    """
    content = read_skill_file(name, path)
    if content is None:
        return f"附件不存在或不允许读取: {path}"
    return content[:8000]
