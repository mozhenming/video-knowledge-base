# vendored 2026-11-17 from frontend-governance skill (D:/code work/skill/frontend-governance/scripts/check_emoji.py)
# 来源 skill 升级时手动同步本副本；本副本可按项目需要加白名单（如数学符号），不影响 skill 原件
#!/usr/bin/env python3
"""检查源码中是否残留 emoji。有命中则退出码 1。

用法（只能对项目 src/ 等前端目录跑，禁止对本 skill 自身目录跑——
emoji-map.md 本身就是 emoji 组成的，必然误报）：
    python scripts/check_emoji.py src/
    python scripts/check_emoji.py .            # 检查整个项目

2026-11-17 修复：补 2300-23FF / U+2139 / 1FA00-1FA6F 漏报区间；
stdout 切 UTF-8 兜底 Windows GBK 控制台。实测 11/11 全抓、零误报。
"""

import re
import sys
import pathlib

# Windows 控制台输出 emoji 时可能遇到 GBK 编码报错，兜底切 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EMOJI = re.compile(
    "["
    "\U0001F300-\U0001F5FF"   # 符号与象形
    "\U0001F600-\U0001F64F"   # 表情
    "\U0001F680-\U0001F6FF"   # 交通与地图
    "\U0001F700-\U0001F77F"
    "\U0001F900-\U0001F9FF"   # 补充符号
    "\U0001FA00-\U0001FAFF"   # 补充符号扩展（原版漏了 1FA00-1FA6F）
    "\U00002600-\U000027BF"   # 杂项符号与装饰符号
    "\U00002B00-\U00002BFF"   # 箭头与符号
    "\U00002300-\U000023FF"   # 新增：杂项技术符号（⌚⌛⏰⏱⏲⏳⏎⏏）
    "\U00002139"              # 新增：ℹ（裸写法）
    "\U00002934-\U00002935"   # 新增：⤴⤵（裸写法兜底）
    "\U0000FE00-\U0000FE0F"   # 变体选择符
    "\U0001F1E6-\U0001F1FF"   # 区域指示符（国旗）
    "]"
)

CHECK_SUFFIXES = {
    ".vue", ".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".less",
    ".html", ".md", ".json", ".yml", ".yaml",
}

SKIP_DIRS = {
    "node_modules", "dist", "build", ".git", ".cache",
    "coverage", "__pycache__", ".venv", "venv",
}


def scan(root: pathlib.Path):
    hits = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file() or path.suffix.lower() not in CHECK_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not EMOJI.search(text):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if EMOJI.search(line):
                hits.append((str(path), lineno, line.strip()[:100]))
    return hits


def main():
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "src")
    if not root.exists():
        print(f"路径不存在：{root}")
        return 2

    hits = scan(root)
    if not hits:
        print(f"通过：{root} 未发现 emoji")
        return 0

    print(f"发现 {len(hits)} 处 emoji，必须替换为 AppIcon 或直接删除：\n")
    for path, lineno, snippet in hits:
        print(f"{path}:{lineno}: {snippet}")
    print("\n处理规则：装饰型 emoji 直接删除；语义型按 references/emoji-map.md 替换。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
