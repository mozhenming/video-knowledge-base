"""
知识库索引层（借鉴 llmstxt.org 规范与 Quartz folder note）
——让 AI/Agent/人先读索引再读全文。

职责：
1. 每个分类目录一个 INDEX.md（目录清单：标题链接 + 一句话总结 + 平台/状态）；
2. 库根一个 llms.txt（llmstxt.org 四段式：H1 → blockquote → 说明段 → 分类链接清单），
   供 agent 从库根一路导航到分类索引再到单篇身份证。
与 library_export 的关系：export_video_md / export_all / remove_video_md 在文件层
     变动后调用本模块刷新索引；本模块只读 .md 镜像生成索引，不碰 SQLite 真源。
命名契约：INDEX_NAME 固定为 INDEX.md——它是索引不是身份证，所有扫描身份证的
     函数（refresh_index / rebuild_all_index / remove_video_md）都用 is_index_file 区分。
learning/ 契约：库根 learning/ 是学习区预留目录（非分类），索引扫描跳过、
     llms.txt 不列、refresh_index 拒绝对它生成索引。
链接契约：INDEX.md 每行链接用同目录文件名（相对路径）、llms.txt 用库根相对路径
     ——都是裸文件名不编码，agent 解析后直接拼目录即可读全文。
写失败策略：与 schedule_export 同口径——索引是镜像的镜像，写失败只记
     logger.warning 返回 None，绝不影响导出/删除主流程。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

INDEX_NAME = "INDEX.md"  # 分类索引文件名（固定契约，勿改——扫描函数靠它区分身份证）
LLMS_NAME = "llms.txt"  # 库根机器可读入口（注意：与 backend/mcp_server/llms.txt 是两个不同文件）
LEARNING_DIR = "learning"  # 学习区预留目录名（非分类，索引层跳过）
SUMMARY_MAX = 80  # 一句话总结上限（字），超长截断加省略号

# front-matter 边界（与 library_export._read_front_matter 同口径，一次读文件同时取正文）
_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)
# 正文「## AI 摘要」小节（旧文件无 summary 字段时的一句话总结兜底来源）
_AI_SECTION_RE = re.compile(r"^##[ \t]*AI 摘要[ \t]*$(.*?)(?=^##[ \t]|\Z)", re.M | re.S)
# 句末标点/换行（取首句用；中英文都算）
_SENTENCE_END = re.compile(r"[。！？!?；;\n]")
# YAML 占位文本（render_markdown 无素材时写入正文，不算摘要）
_PLACEHOLDER = "（暂无）"


# ---- 基础工具 ----


def is_index_file(path: Path | str) -> bool:
    """是否 INDEX.md 自身（身份证扫描必须排除它，否则索引把自己列成文档）。

    大小写不敏感比较——Windows 文件系统不分大小写，用户手写 index.md 也应识别。
    """
    return Path(path).name.lower() == INDEX_NAME.lower()


def first_sentence(text: str, max_len: int = SUMMARY_MAX) -> str:
    """取首句并压缩空白：按句末标点/换行断句，去尾部句读，超 max_len 截断加省略号。

    为什么取首句：front-matter summary 与 INDEX 条目都是「一句话总结」，
    多句长摘要塞进去会毁掉索引可读性；去掉尾部句读是为了行内拼接更顺
    （「…总结（douyin，included）」而不是「…总结。（douyin…」）。
    """
    s = (text or "").strip()
    if not s:
        return ""
    m = _SENTENCE_END.search(s)
    if m:
        s = s[: m.end()]
    s = re.sub(r"\s+", " ", s).strip().rstrip("。！？!?；;")
    if len(s) > max_len:
        s = s[:max_len].rstrip() + "…"
    return s


def _read_md(path: Path) -> tuple[dict, str]:
    """读 .md 一次同时取 (front-matter, 正文)；坏文件容错返回 ({}, "")。

    与 library_export._read_front_matter 同口径（正则 + yaml.safe_load），
    区别是顺带返回正文——INDEX 兜底要读「## AI 摘要」首句。
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("索引读取 Markdown 失败（跳过）：%s %s", path, exc)
        return {}, ""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        logger.debug("索引 front-matter 解析失败（跳过）：%s %s", path, exc)
        return {}, text[m.end():]
    return (fm if isinstance(fm, dict) else {}), text[m.end():]


# ---- INDEX.md 内容生成 ----


def _doc_title(fm: dict, body: str, path: Path) -> str:
    """文档标题：front-matter title → 正文一级标题 → 文件名主干。"""
    title = str(fm.get("title") or "").strip()
    if title:
        return title
    m = re.search(r"^#\s+(.+)$", body, re.M)
    if m:
        return m.group(1).strip()
    return path.stem


def _doc_summary(fm: dict, body: str, title: str) -> str:
    """一句话总结：front-matter summary → 正文 AI 摘要首句 → 标题（任务契约 1）。"""
    s = first_sentence(str(fm.get("summary") or ""))
    if s:
        return s
    m = _AI_SECTION_RE.search(body)
    if m:
        s = first_sentence(m.group(1))
        if s and s != _PLACEHOLDER:
            return s
    return title


def _iter_docs(cat_dir: Path) -> list[Path]:
    """分类目录下的身份证 .md 清单（一层，不含子分类）：排除 INDEX.md，按文件名稳定排序。"""
    try:
        docs = [p for p in cat_dir.glob("*.md") if not is_index_file(p)]
    except OSError as exc:
        logger.warning("扫描分类目录失败（按空处理）：%s %s", cat_dir, exc)
        return []
    return sorted(docs, key=lambda p: p.name)


def _render_index(category_rel: str, docs: list[Path]) -> str:
    """INDEX.md 全文（格式契约见模块 docstring / docs/开发文档.md）。

    每行链接用同目录文件名（相对路径）——agent 解析后直接拼目录即可读全文。
    """
    lines = [
        f"# {category_rel}",
        f"> 一句话：本目录共 {len(docs)} 篇视频身份证（知识库镜像）。",
        "",
    ]
    for p in docs:
        fm, body = _read_md(p)
        title = _doc_title(fm, body, p)
        summary = _doc_summary(fm, body, title)
        platform = str(fm.get("platform") or "").strip() or "—"
        kb_status = str(fm.get("kb_status") or "").strip() or "—"
        lines.append(f"- [{title}]({p.name}): {summary}（{platform}，{kb_status}）")
    return "\n".join(lines) + "\n"


# ---- 分类发现与 llms.txt ----


def _norm_category_rel(category_rel: str) -> str | None:
    """分类相对路径规范化：反斜杠转正斜杠、过滤 . 与 .. 防目录穿越。

    learning/ 是学习区不是分类——拒绝对它生成索引（返回 None）。
    """
    raw = (category_rel or "").replace("\\", "/")
    parts = [seg.strip() for seg in raw.split("/")]
    parts = [seg for seg in parts if seg and seg not in (".", "..")]
    if not parts:
        return None
    if parts[0].lower() == LEARNING_DIR.lower():
        return None
    return "/".join(parts)


def _scan_dirs(root: Path) -> dict[str, int]:
    """扫描库根下候选分类目录 → {分类相对路径: 身份证篇数}。

    含至少一篇身份证 .md 或已有 INDEX.md 的目录都算候选（后者可能是待刷新的
    空分类）；learning/ 树、隐藏目录（如 .obsidian）与库根本身跳过。
    """
    result: dict[str, int] = {}
    try:
        for p in root.rglob("*.md"):
            rel_parts = p.relative_to(root).parts
            if any(seg.startswith(".") for seg in rel_parts):
                continue
            if rel_parts[0].lower() == LEARNING_DIR.lower():
                continue
            if p.parent == root:
                continue  # 库根本身不是分类
            rel = p.parent.relative_to(root).as_posix()
            if is_index_file(p):
                result.setdefault(rel, 0)  # 只有旧 INDEX.md 的空分类也要刷新
            else:
                result[rel] = result.get(rel, 0) + 1
    except OSError as exc:
        logger.warning("索引全量扫描失败：%s %s", root, exc)
    return result


def _write_llms(root: Path, counts: dict[str, int]) -> Path | None:
    """库根 llms.txt（llmstxt.org 四段式）：H1 → blockquote → 说明段 → 分类链接清单。"""
    lines = [
        "# 视频知识库",
        "",
        "> 一句话：本地视频知识库的 Markdown 镜像入口——AI/Agent 请先读各分类的 INDEX.md 索引，再按需读全文。",
        "",
        "本目录是视频身份证的 Markdown 镜像层（Obsidian 兼容）：SQLite 数据库是唯一真源，"
        "这里的 .md 文件由系统自动同步导出，仅供阅读、检索与人工批注；"
        "每个分类目录下的 INDEX.md 是该分类的索引清单（标题 + 一句话总结 + 相对链接），"
        "单篇 .md 顶部 YAML front-matter（含 summary）供机器解析。"
        f"{LEARNING_DIR}/ 为学习区预留目录（非分类，不在本清单）。",
        "",
    ]
    for rel in sorted(counts):
        lines.append(f"- [{rel}]({rel}/{INDEX_NAME}): {counts[rel]} 篇")
    path = root / LLMS_NAME
    try:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("llms.txt 写入失败：%s %s", path, exc)
        return None
    return path


# ---- 公开入口 ----


def refresh_index(category_rel: str, out_dir: Path | str | None = None) -> Path | None:
    """生成/刷新某分类目录的 INDEX.md。

    category_rel：分类相对目录（如「未分类」「大模型/Agent 开发」，正斜杠分层）。
    返回 INDEX.md 路径；参数非法 / learning/ / 目录不存在 / 写失败返回 None
    （空分类照常生成「共 0 篇」——删除是文件层常态，索引保留分类占位）。
    写失败只记日志——索引是镜像的镜像，绝不抛出。
    """
    from app.services.library_export import export_root  # 函数内导入防循环

    rel = _norm_category_rel(category_rel)
    if rel is None:
        return None
    root = export_root(out_dir)
    cat_dir = root / rel
    if not cat_dir.is_dir():
        return None
    docs = _iter_docs(cat_dir)
    idx = cat_dir / INDEX_NAME
    try:
        idx.write_text(_render_index(rel, docs), encoding="utf-8")
    except OSError as exc:
        logger.warning("分类索引写入失败：%s %s", idx, exc)
        return None
    return idx


def refresh_llms_txt(out_dir: Path | str | None = None) -> Path | None:
    """只重建库根 llms.txt（按目录名扫描计数，不读文件内容——便宜可随手调）。

    供单条导出/删除钩子在变动后顺手对齐分类计数（llms.txt 只认目录名便宜，
    INDEX.md 才读 front-matter）；全量重建请用 rebuild_all_index。
    写失败只记日志返回 None。
    """
    from app.services.library_export import export_root  # 函数内导入防循环

    root = export_root(out_dir)
    return _write_llms(root, _scan_dirs(root))


def rebuild_all_index(out_dir: Path | str | None = None) -> dict:
    """全量重建索引层：每分类 INDEX.md + 库根 llms.txt。

    分类 = 库根下含至少一篇身份证 .md 或已有 INDEX.md 的目录
    （learning/ 树与隐藏目录跳过）；INDEX.md 自身不算身份证，不会被列成条目。
    返回：{"categories": 分类数, "docs": 身份证总数, "llms_txt": llms.txt 路径或 None, "dir": 库根}。
    单分类失败不拖累整体；整体写失败只记日志（计数尽量准确）。
    """
    from app.services.library_export import export_root  # 函数内导入防循环

    root = export_root(out_dir)
    scanned = _scan_dirs(root)
    for rel in sorted(scanned):
        refresh_index(rel, out_dir=root)
    # llms.txt 列出全部分类（含 0 篇）——与 INDEX.md 一一对应，agent 不会扑空
    llms = _write_llms(root, scanned)
    total = sum(scanned.values())
    logger.info("知识库索引重建完成：%s 个分类 / %s 篇 → %s", len(scanned), total, root)
    return {
        "categories": len(scanned),
        "docs": total,
        "llms_txt": str(llms) if llms else None,
        "dir": str(root),
    }
