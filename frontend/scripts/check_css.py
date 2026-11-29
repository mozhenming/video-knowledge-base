#!/usr/bin/env python3
"""CSS 反模式静态检查。有违例则退出码 1。

检查项（对应 skill 的动效/颜色纪律，把「肉眼抽查」变「零漏检」）：
  1. transition: all —— 禁止（应显式列属性）
  2. 组件样式内硬编码色值（hex / rgb / hsl）—— 颜色必须走 CSS 变量
  3. 滥用 !important —— 仅允许出现在「降级/覆盖库样式」且带注释说明
  4. inline 长说明 —— Vue/HTML 模板里超过 40 字的连续中文提示文本
     （长说明应收进 tooltip/展开；40 字阈值可 --max-explain 调）

用法（只对项目产品前端源码目录跑）：
    python scripts/check_css.py src/
    python scripts/check_css.py . --max-explain 30

边界声明（与 check_emoji 同）：
  - 只跑**产品前端源码**（组件/页面/样式）；
  - 禁止对 skill 自身目录、样张库/演示 HTML、docs 跑——样张库里的
    色板展示色值（.sw-*{background:#hex}）与 reduced-motion 降级的
    !important 属合法豁免场景，跑了必误报。

阈值说明：色值检查跳过变量定义段（--xxx: #hex 属合法 token 定义）；
inline 说明按中文字数计（中英混排不被拉丁词打断），默认 40 字。

2026-11-18 创建（frontend-governance skill 资产，零依赖）。
"""

import re
import sys
import pathlib

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CHECK_SUFFIXES = {".css", ".scss", ".less", ".vue", ".html"}
SKIP_DIRS = {
    "node_modules", "dist", "build", ".git", ".cache",
    "coverage", "__pycache__", ".venv", "venv", "vendor",
}

RE_TRANSITION_ALL = re.compile(r"transition(?:-property)?\s*:\s*[^;]*\ball\b", re.I)
RE_IMPORTANT = re.compile(r"!important", re.I)
RE_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
RE_RGB = re.compile(r"\b(?:rgba?|hsla?)\s*\(", re.I)
# 变量定义段（--xxx: 值）合法持有色值，检查前整段剥离
RE_VAR_SEG = re.compile(r"--[\w-]+\s*:\s*[^;}]+")
RE_TEXT_NODE = re.compile(r">([^<>]+)<")


def cjk_len(s: str) -> int:
    return sum(1 for ch in s if "一" <= ch <= "鿿")


def extract_style_regions(path: pathlib.Path, text: str):
    """从 .vue/.html 提取 <style> 区；CSS 文件全区就是样式区。"""
    if path.suffix.lower() in {".css", ".scss", ".less"}:
        return [(1, text)]
    regions = []
    for m in re.finditer(r"<style[^>]*>(.*?)</style>", text, re.S | re.I):
        start_line = text[: m.start(1)].count("\n") + 1
        regions.append((start_line, m.group(1)))
    return regions


def extract_template_regions(path: pathlib.Path, text: str):
    """从 .vue/.html 提取 <template> 区（查 inline 说明用）。"""
    if path.suffix.lower() not in {".vue", ".html"}:
        return []
    regions = []
    for m in re.finditer(r"<template[^>]*>(.*?)</template>", text, re.S | re.I):
        start_line = text[: m.start(1)].count("\n") + 1
        regions.append((start_line, m.group(1)))
    return regions


def line_of(base_line: int, region_text: str, offset: int) -> int:
    return base_line + region_text[:offset].count("\n")


def scan(root: pathlib.Path, max_explain: int):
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

        # 样式区检查（先剥离变量定义段，token 持有色值是合法的）
        for base, region in extract_style_regions(path, text):
            for i, line in enumerate(region.splitlines()):
                ln = base + i
                code = RE_VAR_SEG.sub("", line)
                if RE_TRANSITION_ALL.search(code):
                    hits.append((str(path), ln, "transition:all", line.strip()[:90]))
                if RE_IMPORTANT.search(code):
                    hits.append((str(path), ln, "!important", line.strip()[:90]))
                if RE_HEX.search(code):
                    hits.append((str(path), ln, "硬编码hex", line.strip()[:90]))
                elif RE_RGB.search(code):
                    hits.append((str(path), ln, "硬编码rgb/hsl", line.strip()[:90]))

        # 模板区文本节点：inline 长说明（中英混排按中文字数计，收进 tooltip/展开）
        for base, region in extract_template_regions(path, text):
            for m in RE_TEXT_NODE.finditer(region):
                node = m.group(1).strip()
                if not node or node.count("&") != node.count("&amp;"):
                    pass  # 实体不特判，按字面计
                if cjk_len(node) >= max_explain:
                    before = region[: m.start()]
                    if before.count("<!--") > before.count("-->"):
                        continue
                    hits.append((str(path), line_of(base, region, m.start()),
                                 f"inline长说明({cjk_len(node)}字中文)", node[:60]))
    return hits


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    max_explain = 40
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--max-explain" and i + 1 < len(argv):
            try:
                max_explain = int(argv[i + 1])
            except ValueError:
                pass
        elif a.startswith("--max-explain="):
            try:
                max_explain = int(a.split("=", 1)[1])
            except ValueError:
                pass
    root = pathlib.Path(args[0] if args else "src")
    if not root.exists():
        print(f"路径不存在：{root}")
        return 2

    hits = scan(root, max_explain)
    if not hits:
        print(f"通过：{root} 无 CSS 反模式违例")
        return 0

    print(f"发现 {len(hits)} 处违例：\n")
    for path, ln, kind, snippet in hits:
        print(f"{path}:{ln}: [{kind}] {snippet}")
    print("\n处理规则：transition 需显式列属性；颜色走 CSS 变量；"
          "!important 仅限带注释的库覆盖；长说明收进 tooltip/展开。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
