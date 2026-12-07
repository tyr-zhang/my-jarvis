"""use_skill 工具：agent 按需加载技能（SKILL.md 方法论）正文。"""
from __future__ import annotations

from agents import function_tool

# 注册器的实现函数必须换名引入：本模块同名定义的 read_skill_file 经 function_tool
# 包装后，模块名指向的是 FunctionTool 对象——工具实现里若再写 `read_skill_file(name, path)`，
# 调到的是它自己（TypeError），SDK 只给模型回一句通用错误文案。
from my_jarvis.skills.registry import load_skills
from my_jarvis.skills.registry import read_skill_file as _read_skill_file_impl


@function_tool
async def use_skill(name: str) -> str:
    """加载一个技能的方法论文档（SKILL.md），按其指引执行后续操作。

    相关任务应先调用本工具获取做法（步骤/注意事项/参数约定），再用常规工具执行；
    指引中引用的 bundle 文件可用 read_skill_file（或 run_command 的 cat）读取。

    name: 技能名（见系统提示词的可用技能清单）
    """
    s = next((x for x in load_skills() if x.name == name), None)
    if s is None:
        avail = "、".join(x.name for x in load_skills()) or "（无）"
        return f"技能 {name} 不存在。可用技能: {avail}"
    if not s.is_active():
        return f"技能 {name} 已禁用。"
    header = f"# 技能《{s.name}》\n{s.description}\n"
    files = (f"\n[附件（可用 read_skill_file 读取）]: {', '.join(s.files)}" if s.files else "")
    return header + s.body[:8000] + files


async def _read_skill_file_tool(name: str, path: str) -> str:
    """读取技能 bundle 内的附件文件（脚本/参考资料）。只读，须在技能目录内。

    name: 技能名
    path: 附件相对路径（见 use_skill 返回的附件清单）
    """
    content = _read_skill_file_impl(name, path)
    if content is None:
        return f"附件不存在或不允许读取: {path}"
    return content[:8000]


# function_tool 包装（agent 调用面，工具名保持 read_skill_file）；实现体供测试直调
read_skill_file = function_tool(_read_skill_file_tool, name_override="read_skill_file")
