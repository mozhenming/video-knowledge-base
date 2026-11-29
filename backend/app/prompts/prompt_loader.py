# -*- coding: utf-8 -*-
"""
Prompt 模板加载器（「可修改 skill」机制）

职责：读取/保存/校验/恢复 backend/app/prompts/*.md 模板文件。
     模板 = YAML front matter（元信息+变量声明）+ 正文（任务说明/输出契约/few-shot）。
为什么外置：业内 PromptTemplate/Dify 提示词编排同思路——调教 AI 行为不改代码，
     设置页在线编辑保存即生效；「恢复默认」兜底防改坏。

模板文件格式：
    ---
    name: video_enrich
    description: 视频身份证 AI 增强（关键词/摘要/分类建议）
    version: 1
    vars: [title, desc, folder_paths]
    ---
    正文……（{{变量}} 占位符）
"""
from __future__ import annotations

import re
from pathlib import Path

from app.config import PROMPTS_DIR

# front matter 解析（简单 YAML 子集：name/description/version/vars）
_FRONT_MATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
# 变量占位符
_VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def _parse(content: str) -> dict:
    """解析模板文件：返回 {name, description, version, vars, body}。"""
    m = _FRONT_MATTER.match(content)
    if not m:
        return {"name": "", "description": "", "version": 1, "vars": [], "body": content}
    fm_text = m.group(1)
    body = content[m.end():]
    meta: dict = {"vars": []}
    for line in fm_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "vars":
            # 形如 [title, desc] 或 title, desc
            value = value.strip("[]")
            meta["vars"] = [v.strip() for v in value.split(",") if v.strip()]
        elif key == "version":
            try:
                meta["version"] = int(value)
            except ValueError:
                meta["version"] = 1
        else:
            meta[key] = value.strip("\"'")
    meta["body"] = body
    return meta


def _template_file(name: str) -> Path:
    """模板名 → 文件路径（防路径注入：仅允许字母数字下划线）。"""
    safe = re.sub(r"[^a-zA-Z0-9_]", "", name)
    return PROMPTS_DIR / f"{safe}.md"


def list_templates() -> list[dict]:
    """列出全部模板的元信息（不含正文）。"""
    result = []
    if not PROMPTS_DIR.exists():
        return result
    for f in sorted(PROMPTS_DIR.glob("*.md")):
        if f.name.endswith(".default.md"):
            continue
        meta = _parse(f.read_text(encoding="utf-8"))
        result.append(
            {
                "name": meta.get("name") or f.stem,
                "description": meta.get("description", ""),
                "version": meta.get("version", 1),
                "vars": meta.get("vars", []),
            }
        )
    return result


def get_template(name: str) -> dict | None:
    """读取模板（含 content 与 default_content 供前端对比编辑）。"""
    path = _template_file(name)
    if not path.exists():
        return None
    meta = _parse(path.read_text(encoding="utf-8"))
    default_path = PROMPTS_DIR / f"{path.stem}.default.md"
    return {
        "name": meta.get("name") or name,
        "description": meta.get("description", ""),
        "version": meta.get("version", 1),
        "vars": meta.get("vars", []),
        "content": meta.get("body", ""),
        "default_content": default_path.read_text(encoding="utf-8") if default_path.exists() else meta.get("body", ""),
        "modified": default_path.exists() and path.read_text(encoding="utf-8")
        != default_path.read_text(encoding="utf-8"),
    }


def render(name: str, **kwargs) -> str:
    """渲染模板：读取当前生效版本 → 变量插值（运行时唯一入口）。

    参数：name — 模板名；kwargs — 变量值
    返回：渲染后的完整 prompt 文本
    异常：FileNotFoundError — 模板不存在
    """
    path = _template_file(name)
    if not path.exists():
        raise FileNotFoundError(f"Prompt 模板不存在：{name}")
    meta = _parse(path.read_text(encoding="utf-8"))
    body = meta.get("body", "")
    # 替换 {{var}}；未提供的变量保留原样（便于排错）并告警
    def _sub(m: re.Match) -> str:
        key = m.group(1)
        return str(kwargs.get(key, m.group(0)))

    return _VAR_PATTERN.sub(_sub, body)


def validate_template(name: str, content: str) -> str | None:
    """校验模板：正文引用的 {{var}} 必须在 front matter vars 声明中（防改坏）。

    返回：错误信息；合法返回 None
    """
    meta = _parse(content)
    declared = set(meta.get("vars", []))
    # v12 bug#28：在线编辑器只含正文（无 front matter）——vars 声明沿用磁盘原模板，
    # 否则任何保存都会误报「正文引用了未声明的变量」；新变量仍会被正确拦截
    if not declared:
        existing = _template_file(name)
        if existing.exists():
            declared = set(_parse(existing.read_text(encoding="utf-8")).get("vars", []))
    used = set(_VAR_PATTERN.findall(meta.get("body", "")))
    unknown = used - declared
    if unknown:
        return f"正文引用了未声明的变量：{', '.join(sorted(unknown))}（请在 vars 中补充声明）"
    # v13 bug#31：不匹配变量语法的 {{...}} 引用（如 {{中文}}）不进 used、渲染时原样
    # 保留进 prompt——宽松扫一遍，宁可保存时报错也不让垃圾进模板
    for stray in re.findall(r"\{\{[^{}]*\}\}", meta.get("body", "")):
        if not _VAR_PATTERN.fullmatch(stray):
            return f"非法的变量引用 {stray}（变量名只能用英文字母/数字/下划线）"
    return None


def save_template(name: str, body: str) -> None:
    """保存模板正文（保留原 front matter 的 vars 声明）。

    首次自定义时自动备份默认内容到 {name}.default.md（恢复默认的数据源）。
    """
    path = _template_file(name)
    existing_meta = _parse(path.read_text(encoding="utf-8")) if path.exists() else {"vars": [], "name": name, "description": "", "version": 1}
    default_path = PROMPTS_DIR / f"{path.stem}.default.md"
    if path.exists() and not default_path.exists():
        default_path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    vars_line = ", ".join(existing_meta.get("vars", []))
    # v13 bug#31：version 是模板的设计版本号（用户在 front matter 声明），不是保存计数
    # ——曾每次保存自动 +1，压测几次原样保存后 3 → 9；改为保留磁盘 version 原值
    fm = (
        "---\n"
        f"name: {existing_meta.get('name') or name}\n"
        f"description: {existing_meta.get('description', '')}\n"
        f"version: {int(existing_meta.get('version', 1))}\n"
        f"vars: [{vars_line}]\n"
        "---\n\n"
    )
    path.write_text(fm + body, encoding="utf-8")


def reset_template(name: str) -> bool:
    """恢复默认：用 .default.md 覆盖当前模板。返回是否成功。"""
    path = _template_file(name)
    default_path = PROMPTS_DIR / f"{path.stem}.default.md"
    if not default_path.exists():
        return False
    path.write_text(default_path.read_text(encoding="utf-8"), encoding="utf-8")
    return True
