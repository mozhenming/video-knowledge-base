"""
知识库文档浏览 API（R4.4：浏览器里读 Markdown 镜像）

职责：library/ 目录树 / 文档渲染（后端 Markdown→HTML）/ 全文搜索——
     用户没有 Obsidian，也要能在浏览器里阅读知识库文档层。
路径契约：{DATA_DIR}/library/{分类}/{slug}_{aweme后6位}.md（身份证镜像，
     front-matter 含 summary），每分类 INDEX.md、库根 llms.txt、
     learning/ 学习区（非分类，树中标注「学习区」置底展示）。
安全：全部路径经 folder_service.safe_library_path 校验（resolve 后必须在
     library 根内）且只允许 .md；穿越/不存在/非文档一律 404 中文提示。
渲染：Markdown→HTML 后端统一渲染（markdown 库 tables/fenced_code 扩展），
     前端只负责 v-html 展示；INDEX.md 无 front-matter 照常渲染。
共享：scan_library_docs / safe_doc_path / read_doc 同时供 mcp_server.tools
     文档工具复用（薄函数无业务分支，避免两套解析口径漂移）。
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from html import escape as escape_html
from html.parser import HTMLParser
from pathlib import Path

import markdown
from flask import Blueprint, request

from app.services import folder_service, library_export, library_index
from app.utils.result import fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("docs", __name__)

SEARCH_CAP = 50      # 搜索结果上限（防全库命中撑爆前端/上下文）
SNIPPET_PAD = 40     # 命中片段前后文长度（字）

# 正文边界（与 library_index._FM_RE 同口径：剥掉 YAML front-matter 取正文）
_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)
# 正文一级标题（front-matter 无 title 时的标题兜底）
_H1_RE = re.compile(r"^#\s+(.+)$", re.M)

# R4.4 XSS 清洗：第 3 轮复审后从「正则黑名单」升级为「白名单过滤器」
# （html.parser.HTMLParser + 标签/属性/协议三层白名单）——黑名单正则对抗
# 收敛慢（每轮挖出实体绕过/误伤），白名单法结构化免疫：
# 实体解码由 convert_charrefs 自动完成（命名/数字实体绕过直接失效），
# 非白名单标签/属性整体丢弃，协议只放行 http/https/相对/#。
_ALLOWED_TAGS = {
    "p", "br", "hr", "a", "img", "code", "pre", "blockquote",
    "strong", "em", "b", "i", "u", "s", "del", "ins",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "dl", "dt", "dd",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td",
    "span", "div", "details", "summary",
}
_ALLOWED_ATTRS = {
    # 修复（20261118）：放行 class/data-title——wikilink 双链（C7-4）渲染的
    # <a class="wikilink" data-title="…"> 此前被白名单剥掉标识 → 前端事件委托
    # 永远匹配不到=双链自引入即失效；两属性值经下方 escape_html(quote=True)
    # 统一重转义，无注入面
    "a": {"href", "title", "class", "data-title"},
    "img": {"src", "alt", "title", "width", "height"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}
# 协议白名单（放行 http/https/相对路径/锚点；其余一律置 #）
_SAFE_PROTOCOLS = ("http://", "https://", "//", "/", "#", "./", "../")

# 分号实体样式（&#58;/&colon; 等——浏览器属性值解码后可能变协议冒号）
_ENTITY_RES = re.compile(r"&(?:#[0-9a-fA-FxX]+|[a-zA-Z][a-zA-Z0-9]*);")


def _safe_url(url: str) -> str:
    """URL 协议白名单校验（实体已由 parser 解码，空白剥除后再判）。"""
    u = (url or "").strip()
    probe = re.sub(r"\s", "", u).lower()
    if probe.startswith(_SAFE_PROTOCOLS):
        return u
    # P2-1（第 4/5 轮复审）：裸相对路径放行（无协议无冒号即无执行面）；
    # & 防线细化为「分号实体样式」检测——保 &colon;/&#58; 实体冒号拦截，
    # 同时不误伤带 & 查询串的相对链接（search.md?q=a&b=c）
    if (":" not in probe and not _ENTITY_RES.search(u)
            and not probe.startswith("//") and not probe.startswith("/\\")):
        return u
    return "#"


class _Sanitizer(HTMLParser):
    """白名单 HTML 过滤器：只放行 _ALLOWED_TAGS/_ALLOWED_ATTRS，URL 过协议白名单。

    handle_starttag/startendtag 输出重建的干净标签；
    非白名单标签整体丢弃（内容文本保留——markdown 产物不丢信息）。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)  # 实体自动解码=实体绕过免疫
        self.out: list[str] = []
        self._skip = 0  # 可执行容器（script/style）深度——内容整体丢弃

    def _emit_tag(self, tag: str, attrs, closing: bool) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip = max(0, self._skip - 1) if closing else self._skip + 1
            return
        if t not in _ALLOWED_TAGS:
            return
        if closing:
            self.out.append(f"</{t}>")
            return
        parts = [t]
        allowed = _ALLOWED_ATTRS.get(t, set())
        for name, val in (attrs or []):
            n = name.lower()
            if n not in allowed:
                continue  # on* 等一切非白名单属性整体丢弃
            v = _safe_url(val) if n in ("href", "src") else (val or "")
            # P0-2（第 4 轮复审）：属性值必须 quote 转义——否则值内引号
            # 破坏输出结构、注入新属性（单引号/实体引号进路实测可逃逸）
            parts.append(f'{n}="{escape_html(v, quote=True)}"')
        self.out.append("<" + " ".join(parts) + ">")

    def handle_starttag(self, tag, attrs):
        self._emit_tag(tag, attrs, closing=False)

    def handle_startendtag(self, tag, attrs):
        self._emit_tag(tag, attrs, closing=False)

    def handle_endtag(self, tag):
        self._emit_tag(tag, None, closing=True)

    def handle_data(self, data):
        if self._skip:
            return  # script/style 内容整体丢弃
        # P0-1（第 4 轮复审）：convert_charrefs 把 &lt; 文本解码成真 < ——输出必须
        # 重转义，否则实体编码的标签在重建层「复活」成可执行 HTML
        self.out.append(escape_html(data))

    def handle_comment(self, data):
        return  # 注释丢弃

    def handle_decl(self, decl):
        return  # <!DOCTYPE> 等丢弃


# ---- 共享读取层（MCP 文档工具与本蓝图共用）----


def _jsonable(obj):
    """front-matter 值 → JSON 安全（yaml 可能解析出 date/datetime 等非 JSON 类型）。"""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def safe_doc_path(rel_path: str) -> Path:
    """library 相对路径 → 绝对路径（穿越防御 + 只允许 .md）。

    复用 folder_service.safe_library_path：resolve 后必须在 library 根内。
    非法（逃逸/非 .md/空路径）抛 ValueError，由调用方转中文报错。
    """
    rel = (rel_path or "").strip().replace("\\", "/")
    if not rel:
        raise ValueError("文档路径不能为空")
    target = folder_service.safe_library_path(rel)
    if target.suffix.lower() != ".md":
        raise ValueError("只支持 .md 文档")
    return target



# ---- 演示虚拟文档层（bug#2 修复 20261118）----
# 演示身份证只存数据库（P0-4：export_video_md 对 is_demo 直接跳过，smoke 钉
# 「演示模式不写磁盘」+ ModeSwitch 页面承诺）——安装形态文档页因此恒空态。
# 这里按需从 DB 合成「虚拟文档」补位：rel_path 与真实磁盘镜像同名同路径
# （{分类}/{slug}_{aweme后缀}.md），磁盘同名文件存在时磁盘优先；整个虚拟层
# 只读（doc_save 对虚拟路径 403）——「演示不写磁盘」红线不动，历史 bug#14
# （演示目录壳泄漏真实磁盘）不复燃。仅 want_include_demo（演示模式/显式
# include_demo=1）时可见，正式模式行为与此前完全一致。


def _virtual_demo_cards() -> list:
    """演示身份证清单（虚拟文档真源）：与 export_video_md 同口径过滤。"""
    from app.models import VideoCard
    from app.services import mode_service

    if not mode_service.want_include_demo():
        return []
    out = []
    for v in VideoCard.query.filter(VideoCard.deleted_at.is_(None)).all():
        if v.knowledge_state == "junk":  # junk 不导——与 export_video_md 同口径
            continue
        if not mode_service.is_demo_record(v):
            continue
        out.append(v)
    return out


def _virtual_doc_map() -> dict:
    """rel_path -> 演示身份证（精确查表命中才合成，防任意路径套读）。"""
    from app.services import library_export

    root = library_export.export_root()
    m: dict = {}
    for v in _virtual_demo_cards():
        try:
            rel = library_export.md_path_for(v).relative_to(root).as_posix()
        except (ValueError, OSError) as exc:
            logger.debug("演示卡路径越界跳过：%s", exc)
            continue
        m.setdefault(rel, v)
    return m


def _virtual_front_matter(v) -> dict:
    """虚拟文档 front-matter（与 render_markdown 的 YAML 键同构）。"""
    from app.services import library_export

    return {
        "title": v.title or "",
        "summary": library_export.summary_line(v),
        "platform": v.platform or "",
        "url": v.video_url or "",
        "author": v.author_nickname or "",
        "aweme_id": str(v.aweme_id or ""),
        "kb_status": v.kb_status or "",
        "knowledge_state": v.knowledge_state or "",
        "tags": library_export._merged_tags(v),
    }


def _virtual_demo_items(disk_paths: set) -> list[dict]:
    """虚拟文档清单（scan 形状）；disk_paths 里的 rel_path 让位磁盘真身。"""
    from app.services import library_export

    items: list[dict] = []
    for rel, v in _virtual_doc_map().items():
        if rel in disk_paths:
            continue  # 磁盘优先：真实镜像在盘上时虚拟层不抢位
        name = rel.rsplit("/", 1)[-1]
        category = rel.rsplit("/", 1)[0] if "/" in rel else ""
        try:
            size = len(library_export.render_markdown(v).encode("utf-8"))
        except Exception as exc:  # 渲染兜底零值——清单绝不因单条失败而缺项
            logger.debug("演示卡渲染失败回落 size=0：%s", exc)
            size = 0
        items.append({
            "rel_path": rel,
            "name": name,
            "category": category,
            "size": size,
            "mtime": v.collected_at.timestamp() if v.collected_at else 0.0,
            "is_index": False,
            "is_learning": False,
            "title": (v.title or "").strip(),
            "summary": library_export.summary_line(v),
            "platform": (v.platform or "").strip(),
            "kb_status": (v.kb_status or "").strip(),
            "aweme_id": str(v.aweme_id or "").strip(),
            "virtual": True,
        })
    return items


def _virtual_doc(rel_path: str) -> dict | None:
    """虚拟演示文档 -> read_doc 同形状；未命中/未启用演示返回 None。"""
    from app.services import library_export

    v = _virtual_doc_map().get((rel_path or "").replace("\\", "/"))
    if v is None:
        return None
    text = library_export.render_markdown(v)
    m = _FM_RE.match(text)
    body = text[m.end():] if m else text
    return {
        "rel_path": rel_path,
        "text": text,
        "front_matter": _virtual_front_matter(v),
        "body": body,
        "title": (v.title or "").strip(),
        "summary": library_export.summary_line(v),
    }


def scan_library_docs() -> list[dict]:
    """扫 library/ 全部 .md → 项目列表（学习区/INDEX 显式标注）。

    每项：{rel_path, name, category, size, mtime, is_index, is_learning,
          title, summary, platform, kb_status}（后四项取 front-matter，便于清单轻量展示）。
    隐藏目录（.obsidian 等）跳过；learning/ 树保留但 is_learning=True（前端置底）。
    """
    root = folder_service.library_root()
    items: list[dict] = []
    for p in sorted(root.rglob("*.md")):
        rel = p.relative_to(root)
        rel_parts = rel.parts
        if any(seg.startswith(".") for seg in rel_parts):
            continue
        try:
            stat = p.stat()
        except OSError as exc:
            logger.debug("文档状态读取失败（跳过）：%s %s", p, exc)
            continue
        fm = library_export._read_front_matter(p)
        category = rel.parent.as_posix() if rel.parent.as_posix() != "." else ""
        is_learning = rel_parts[0].lower() == library_index.LEARNING_DIR.lower()
        items.append({
            "rel_path": rel.as_posix(),
            "name": p.name,
            "category": category,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "is_index": library_index.is_index_file(p),
            "is_learning": is_learning,
            "title": str(fm.get("title") or "").strip(),
            "summary": str(fm.get("summary") or "").strip(),
            "platform": str(fm.get("platform") or "").strip(),
            "kb_status": str(fm.get("kb_status") or "").strip(),
            "aweme_id": str(fm.get("aweme_id") or "").strip(),  # v1.6.3：语义向量反查文档用
        })
    # bug#2：演示模式合并 DB 虚拟演示文档（不写磁盘；磁盘同名文件优先）
    items.extend(_virtual_demo_items({it["rel_path"] for it in items}))
    items.sort(key=lambda it: it["rel_path"].lower())
    return items


def read_doc(rel_path: str) -> dict:
    """读单篇文档 → {rel_path, text, front_matter, body, title, summary}。

    text=文件全文（含 front-matter 原文）；body=剥掉 front-matter 的正文。
    front-matter 用 library_export._read_front_matter 同口径解析。
    路径非法抛 ValueError；文件不存在抛 FileNotFoundError。
    """
    target = safe_doc_path(rel_path)
    if not target.is_file():
        doc = _virtual_doc(rel_path)  # 演示虚拟文档兜底（want_include_demo 关闭=纯磁盘）
        if doc is not None:
            return doc
        raise FileNotFoundError(f"文档不存在：{rel_path}")
    text = target.read_text(encoding="utf-8", errors="replace")
    front_matter = library_export._read_front_matter(target)
    m = _FM_RE.match(text)
    body = text[m.end():] if m else text
    title = str(front_matter.get("title") or "").strip()
    if not title:
        h1 = _H1_RE.search(body)
        title = h1.group(1).strip() if h1 else target.stem
    summary = str(front_matter.get("summary") or "").strip()
    root = folder_service.library_root()
    try:
        rel = target.relative_to(root).as_posix()
    except ValueError as exc:  # safe_doc_path 已保证在库根内，理论到不了
        raise ValueError("文档路径非法（不允许越出知识库目录）") from exc
    return {"rel_path": rel, "text": text, "front_matter": front_matter,
            "body": body, "title": title, "summary": summary}


def _sanitize_html(html: str) -> str:
    """R4.4 XSS 清洗（第 3 轮复审改为白名单过滤器，替代正则黑名单）。

    语义：只放行 _ALLOWED_TAGS 标签与 _ALLOWED_ATTRS 属性，URL 过协议白名单；
    非白名单标签整体丢弃（内部文本保留）；实体由 parser 自动解码（绕过免疫）；
    代码块/正文字面量原样保留（P1-3 误伤根治）。
    """
    if not html:
        return ""
    try:
        s = _Sanitizer()
        s.feed(html)
        s.close()
        return "".join(s.out)
    except Exception:
        # 解析异常兜底：剥掉全部标签只留文本（安全优先）
        return re.sub(r"<[^>]*>", "", html)


def render_html(body: str) -> str:
    """Markdown 正文 → HTML（tables/fenced_code 扩展，后端统一渲染口径）。

    R4.4 P1-7：渲染后过 _sanitize_html——前端 v-html 直出，脚本向量必须在后端剥。
    """
    html = markdown.markdown(body or "", extensions=["tables", "fenced_code"])
    # C7-4 双链站内渲染：[[标题]] → wikilink 锚点（前端事件委托跳转对应文档）
    import re as _re

    html = _re.sub(
        r"\[\[([^\[\]]{2,80})\]\]",
        lambda m: f'<a class="wikilink" data-title="{m.group(1)}" href="javascript:void(0)">{m.group(1)}</a>',
        html,
    )
    return _sanitize_html(html)


# ---- API 端点（全局鉴权覆盖 /api/*）----


@bp.get("/tree")
def doc_tree():
    """文档目录树（平铺清单，前端按 rel_path 组树）。

    返回 [{rel_path, name, category, size, mtime, is_index, is_learning, ...}]。
    """
    try:
        items = scan_library_docs()
    except OSError as exc:
        logger.warning("知识库文档扫描失败：%s", exc)
        return fail("知识库目录读取失败，请稍后重试", code=500)
    return ok(items)


@bp.get("/content")
def doc_content():
    """文档全文渲染：?path=库内相对路径 → {front_matter, html, raw_path}。

    路径穿越/非 .md 一律 404（不区分「非法」与「不存在」，防路径探查）。
    """
    rel = (request.args.get("path") or "").strip()
    if not rel:
        return fail("缺少文档路径参数", code=400)
    try:
        doc = read_doc(rel)
    except ValueError as exc:
        logger.warning("文档路径非法：%s %s", rel, exc)
        return fail("文档路径非法（不允许越出知识库目录）", code=404)
    except FileNotFoundError:
        return fail("文档不存在", code=404)
    except OSError as exc:
        logger.warning("文档读取失败：%s %s", rel, exc)
        return fail("文档读取失败，请稍后重试", code=500)
    return ok({
        "front_matter": _jsonable(doc["front_matter"]),
        "html": render_html(doc["body"]),
        "raw_path": doc["rel_path"],
        "raw": doc.get("raw_text") or doc.get("text") or doc["body"],  # C7-2 编辑需原文
    })


@bp.post("/import-notes")
def import_notes():
    """手写笔记入库（C7-3 决策 3 导入制）：md 解析→占位身份证+chunk(source_type=note)→向量+FTS。

    body: {"paths": ["库内相对路径.md", ...]}（缺省=扫 _笔记/ 目录全部 .md）
    幂等：同名笔记重复导入=覆盖旧 chunk（按 aweme_id note_<sha1(title)> 定位）。
    """
    import hashlib as _hash

    from app.extensions import db
    from app.models import KnowledgeChunk, VideoCard
    from app.services import llm_client, vector_store

    payload = request.get_json(silent=True) or {}
    paths = payload.get("paths")
    if not paths:
        # 缺省扫 _笔记/ 目录
        notes_dir = _md_root() / "_笔记"
        paths = [f"_笔记/{p.name}" for p in notes_dir.glob("*.md")] if notes_dir.is_dir() else []
    if not paths:
        return fail("无待导入笔记（_笔记/ 目录为空或未指定 paths）", code=400)

    imported, failed = 0, []
    for rel in paths:
        try:
            doc = read_doc(rel)
        except Exception as exc:
            failed.append({"path": rel, "err": str(exc)[:80]})
            continue
        title = (doc.get("title") or "").strip() or rel.rsplit("/", 1)[-1].removesuffix(".md")
        body = (doc.get("body") or "").strip()
        if not body:
            failed.append({"path": rel, "err": "正文为空"})
            continue
        note_key = "note_" + _hash.sha1((rel + "|" + title).encode("utf-8")).hexdigest()[:16]
        # 占位身份证（幂等：同 note_key 更新不重建）
        video = VideoCard.query.filter_by(platform="note", aweme_id=note_key).first()
        if video is None:
            video = VideoCard(
                user_id=1, platform="note", aweme_id=note_key,
                title=title, desc_text="", kb_status="included",
                is_note=1, folder_id=None, folder_status="confirmed",
            )
            db.session.add(video)
            db.session.flush()
        else:
            video.title = title
        # 清旧 chunk（幂等覆盖）
        old_chunks = KnowledgeChunk.query.filter_by(video_id=video.id).all()
        for oc in old_chunks:
            if oc.vector_row_id:
                vector_store.delete_by_chunk(oc.id)
            # 全量审核 P2（20261120）：旧 chunk 也要清 FTS（否则残留幽灵索引）
            try:
                vector_store.delete_fts(oc.id)
            except Exception as exc:
                logger.debug("FTS 清理失败（忽略）：%s", exc)
                pass
        KnowledgeChunk.query.filter_by(video_id=video.id).delete()
        # 建 note chunk（正文单块；长文按段落分块防超长）
        paras = [x.strip() for x in body.split("\n\n") if x.strip()]
        blocks = [body] if len(body) < 2000 else [p for p in paras if p][:8] or [body]
        try:
            vectors = llm_client.embed(blocks, is_query=False)
        except Exception:
            vectors = [vector_store.fake_embedding(b) for b in blocks]
        for i, (blk, vec) in enumerate(zip(blocks, vectors, strict=False)):
            chunk = KnowledgeChunk(
                video_id=video.id, folder_id=None, chunk_index=i,
                content=blk[:2000], source_type="note", embedding_status="done",
            )
            db.session.add(chunk)
            db.session.flush()
            try:
                vector_store.upsert(chunk.id, vec)
                chunk.vector_row_id = chunk.id
                # 全量审核 P2（20261120）：补 FTS 写入（此前漏写导致笔记关键词检索永不命中）
                try:
                    vector_store.add_fts(chunk.id, blk[:2000])
                except Exception as exc:
                    logger.debug("FTS 写入失败（不阻断向量化）：%s", exc)
            except Exception as exc:
                chunk.embedding_status = "failed"
                logger.warning("笔记 chunk 向量写入失败：%s", exc)
        db.session.commit()
        imported += 1
    return ok({"imported": imported, "failed": failed},
              msg=f"导入 {imported} 条笔记" + (f"（{len(failed)} 条失败）" if failed else ""))


def _md_root():
    """知识库 Markdown 导出根（library_export 同口径）。"""
    from app.services import library_export

    return library_export.export_root()


@bp.post("/save")
def doc_save():
    """保存文档（C7-2 笔记编辑）：笔记类可写；系统导出（front-matter 含 video_id/aweme_id）只读。

    body: {"path": "库内相对路径.md", "content": "markdown 全文"}
    安全：safe_doc_path 防穿越；只允许 .md；只读保护防误改系统镜像。
    """
    from flask import request

    payload = request.get_json(silent=True) or {}
    rel = (payload.get("path") or "").strip()
    content = payload.get("content")
    if not rel or content is None:
        return fail("缺少 path 或 content", code=400)
    if not rel.endswith(".md"):
        return fail("仅支持 .md 文档", code=400)
    try:
        target = safe_doc_path(rel)
    except ValueError:
        return fail("文档路径非法（不允许越出知识库目录）", code=404)
    if not target.exists():
        if _virtual_doc_map().get(rel.replace("\\", "/")) is not None:
            # 演示虚拟文档只读——「演示不写磁盘」红线（历史 bug#14 不复燃）
            return fail("演示文档为只读快照——演示模式不写磁盘，如需修改请回系统内编辑", code=403)
        return fail("文档不存在", code=404)
    # 只读保护：系统导出镜像（front-matter 含 video_id/aweme_id）不可编辑——
    # 真源在数据库，改镜像会被下次导出覆盖（设计稿决策 1=A：DB 真源）
    try:
        fm = library_export._read_front_matter(target)
    except Exception:
        fm = {}
    if fm.get("video_id") or fm.get("aweme_id"):
        return fail("系统导出镜像只读（真源在数据库）——如需修改请回系统内编辑", code=403)
    try:
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        logger.warning("文档保存失败：%s %s", rel, exc)
        return fail("文档保存失败，请稍后重试", code=500)
    return ok({"path": rel}, msg="已保存")


@bp.get("/search")
def doc_search():
    """文档搜索：?q=关键词&scope=kb|all → 命中清单（≤50 条，带命中来源与片段）。

    匹配面：文件名/标题/front-matter summary/正文（简单包含匹配，大小写不敏感）。
    v1.6.3 K5：补语义向量通道——关键词查不全时（<CAP 的一半）用本地向量检索
    反查视频身份证文档，命中来源标「语义向量」，与关键词结果按文档去重合并；
    未配置向量模型时静默跳过（仅关键词，行为不变）。
    BUG-7 修（20261129 拍板二批①）：语义通道分双档——
      scope=kb   只搜知识库向量库（vec_chunks，已入库内容）
      scope=all  身份证+知识库（identity_vec 全量含未入库，默认）——知识库文档页
                 混排全部身份证文档，语义通道必须覆盖未入库卡（此前只搜已入库）。
    """
    q = (request.args.get("q") or "").strip()
    if not q:
        return fail("请输入搜索关键词", code=400)
    scope = (request.args.get("scope") or "all").strip().lower()
    if scope not in ("kb", "all"):
        scope = "all"
    try:
        items = scan_library_docs()
    except OSError as exc:
        logger.warning("知识库文档扫描失败：%s %s", q, exc)
        return fail("知识库目录读取失败，请稍后重试", code=500)
    ql = q.lower()
    results: list[dict] = []
    seen_paths: set[str] = set()
    for it in items:
        try:
            doc = read_doc(it["rel_path"])
        except (ValueError, FileNotFoundError) as exc:
            logger.debug("搜索跳过不可读文档 %s：%s", it["rel_path"], exc)
            continue
        except OSError as exc:
            logger.warning("搜索读取文档失败（跳过）：%s %s", it["rel_path"], exc)
            continue
        title = doc["title"]
        summary = doc["summary"]
        body = doc["body"]
        hit_in: list[str] = []
        if ql in it["rel_path"].lower():
            hit_in.append("文件名")
        if ql in title.lower():
            hit_in.append("标题")
        if ql in summary.lower():
            hit_in.append("摘要")
        pos = body.lower().find(ql)
        snippet = ""
        if pos >= 0:
            hit_in.append("正文")
            start = max(0, pos - SNIPPET_PAD)
            end = min(len(body), pos + len(q) + SNIPPET_PAD)
            seg = re.sub(r"\s+", " ", body[start:end]).strip()
            snippet = ("…" if start > 0 else "") + seg + ("…" if end < len(body) else "")
        else:
            snippet = re.sub(r"\s+", " ", summary or body[:80]).strip()
        if hit_in:
            seen_paths.add(it["rel_path"])
            results.append({
                "rel_path": it["rel_path"],
                "name": it["name"],
                "category": it["category"],
                "title": title,
                "hit_in": hit_in,
                "snippet": snippet,
            })
        if len(results) >= SEARCH_CAP:
            break
    # v1.6.3 K5：语义向量补通道（关键词命中少于一半时启用；失败静默不影响主结果）
    # BUG-7（20261129）：scope=all 时并接 identity_vec（全量身份证含未入库）
    if len(results) < SEARCH_CAP // 2:
        try:
            from app.services import rag_retriever

            hits = rag_retriever.hybrid_search(q, top_k=10)
            by_aweme = {it["aweme_id"]: it for it in items if it.get("aweme_id")}
            for h in hits:
                v = h.video
                if v is None:
                    continue
                it = by_aweme.get(str(v.aweme_id))
                if it is None or it["rel_path"] in seen_paths:
                    continue  # 已被关键词命中或无对应文档
                seen_paths.add(it["rel_path"])
                results.append({
                    "rel_path": it["rel_path"],
                    "name": it["name"],
                    "category": it["category"],
                    "title": it["title"] or v.title,
                    "hit_in": ["语义向量"],
                    "snippet": re.sub(r"\s+", " ", it.get("summary") or v.brief_desc[:120]).strip(),
                })
                if len(results) >= SEARCH_CAP:
                    break
        except Exception as exc:
            logger.info("文档语义向量搜索跳过（未配置向量模型或检索失败）：%s", str(exc)[:80])
        # BUG-7：身份证库补通道（scope=all，含未入库卡）
        if scope == "all" and len(results) < SEARCH_CAP:
            try:
                from app.extensions import db
                from app.models import VideoCard
                from app.services import identity_retriever

                id_matches = identity_retriever.identity_search(q, top_k=10)
                for m in id_matches:
                    # identity_search 返回无 aweme_id——按 video_id 反查 aweme 映射文档
                    vrow = db.session.get(VideoCard, m.get("video_id"))
                    it = by_aweme.get(str(getattr(vrow, "aweme_id", ""))) if vrow else None
                    if it is None or it["rel_path"] in seen_paths:
                        continue
                    seen_paths.add(it["rel_path"])
                    results.append({
                        "rel_path": it["rel_path"],
                        "name": it["name"],
                        "category": it["category"],
                        "title": it["title"] or m.get("title") or "",
                        "hit_in": ["语义向量·身份证"],
                        "snippet": re.sub(r"\s+", " ",
                                          it.get("summary") or m.get("content") or "")[:160].strip(),
                    })
                    if len(results) >= SEARCH_CAP:
                        break
            except Exception as exc:
                logger.info("身份证语义通道跳过（未配置向量模型或检索失败）：%s", str(exc)[:80])
    return ok({"q": q, "scope": scope, "results": results, "total": len(results)})
