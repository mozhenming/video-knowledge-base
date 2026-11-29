"""MCP 工具集（3.1 + R3 全托管）：核心能力包装为 MCP tools，任意 agent 即插即用。

设计（拷打收口）：
- 工具描述含「何时用 / 如何用 / 何时不要用」；列举一律批量工具，get_video 仅单条全文
- 风险拦截下沉服务端（3.4）：危险工具默认禁用 + 一次性确认令牌（两通道共用 DB 令牌）
- R3「设置页能做的 MCP 都能做」：设置读写/模型配置与连接测试/向量重建/备份恢复/
  向导状态/配置体检——全部复用后端 service 层既有函数，不重复实现业务逻辑
- 独立进程运行时自建 Flask app context（create_app 惰性单例）
"""
from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

_app = None
_app_lock = threading.Lock()

# 列表类工具结果条数上限（成本护栏：防止一次拉全库撑爆上下文）
LIST_CAP = 50

# 单篇文档全文回传上限（成本护栏：身份证 Markdown 可能含长字幕）
DOC_CONTENT_CAP = 8000

# 设置键分组（助手/MCP 代管范围）：
# - 日常参数（安全，可直接读写）：画质/下载策略/限额/路径/缓存/开关等
# - 模型配置（走 set_model_config 专管）：llm_*/emb_*/model_capabilities 等
# - 账号安全类（危险，需确认令牌）：密保问题/密保答案/免密登录
DAILY_SETTING_KEYS = frozenset({
    "video_quality", "video_download_policy",
    "collect_daily_limit", "collect_delay_min", "collect_delay_max",
    "collect_login_cooldown", "collect_auto_enabled", "collect_auto_hours",
    "collect_auto_targets",
    "comments_enabled", "comments_count", "comments_filter",
    "search_top_n", "search_video_limit", "search_web_limit", "search_platforms",
    "search_source_mode", "search_manual_sources", "search_local_enabled",
    "search_github_enabled",
    "study_new_cards_per_day", "study_max_cards_per_video",
    "study_daily_token_budget", "study_desired_retention", "study_auto_generate",
    "path_exports", "path_logs", "path_covers", "path_asr_models", "path_temp",
    "path_cache",
    "video_dir_douyin", "video_dir_bilibili", "video_dir_youtube",
    "stale_days", "batch_asr_fallback", "ai_summary_on_import", "default_ai_level",
    "deep_think_qa", "deep_think_search", "knowledge_expand_qa",
    "web_search_enabled", "local_embed_enabled",
    "asr_engine", "asr_cloud_enabled", "asr_cloud_provider", "asr_cloud_model",
    "asr_model_path",
    "update_check_url", "anysearch_base_url",
})
MODEL_SETTING_KEYS = frozenset({
    "llm_base_url", "llm_api_key", "llm_model", "llm_temperature", "llm_max_tokens",
    "llm_profiles", "active_llm_profile", "model_capabilities",
    "custom_model_templates",
    "emb_base_url", "emb_api_key", "emb_model", "emb_dims", "emb_model_path",
})
RISKY_SETTING_KEYS = frozenset({
    # P3 修（20261118）：mcp_enabled=MCP 通道开关=安全边界，曾归 DAILY 可免确认改
    "mcp_enabled",
    "security_question", "security_answer", "local_auto_login",
})


class _ToolCtx:
    """P1-0a/20261111 同款修复（MCP 通道）：app_context + 请求上下文 + owner 登录态——
    工具层 single_import_impl 等依赖 current_user.id，裸调必炸 NoneType/WinError 3。"""

    def __init__(self, app):
        self._app = app
        self._stack = []

    def __enter__(self):
        self._stack.append(self._app.app_context())
        self._stack[-1].__enter__()
        self._stack.append(self._app.test_request_context())
        self._stack[-1].__enter__()
        try:
            from flask_login import login_user

            from app.models import User

            u = User.query.order_by(User.id).first()
            if u is not None:
                login_user(u)
        except Exception:
            pass  # 登录注入失败不阻断只读工具
        return self

    def __exit__(self, *exc):
        while self._stack:
            self._stack.pop().__exit__(*exc)
        return False


def _ctx():
    """app context 入口：复用已有 app（测试/宿主进程），独立进程惰性 create_app。"""
    global _app
    import app as app_pkg

    existing = getattr(app_pkg, "_current_app", None)
    if existing is not None:
        return _ToolCtx(existing)
    with _app_lock:
        if _app is None:
            _app = app_pkg.create_app()
    return _ToolCtx(_app)


# ---- 3.4 风险拦截（确认令牌，两通道共用 settings 存储）----


def issue_confirm_token() -> str:
    """签发一次性危险操作确认令牌（何时用：用户已明确同意执行危险操作，需要
    confirm_token 调 delete_video/clear_library 等危险工具时；如何用：无参数，
    返回 16 位令牌，校验即焚不可复用；何时不要用：未获用户明确同意前严禁调用——
    令牌是危险操作的最后闸门，签发本身必须由用户授权）。"""
    import uuid

    from app.services import settings_service

    token = uuid.uuid4().hex[:16]
    # B-06 修（20261124）：MCP 独立进程无 Flask app context，settings_service.save
    # 写库会抛「Working outside of application context」——与 search_videos 同款包 _ctx()
    with _ctx():
        settings_service.save({"mcp_confirm_token": token})
        # 拍板收口（20261119 用户定「维持现状」：连接令牌=完整信任边界）——
        # 但签发行为必须可追溯：每次签发留审计（防提示注入静默自签无痕）
        from app.services import audit_service

        audit_service.log("mcp.issue_confirm_token", {"via": "mcp_tool"})
    return token


def _check_confirm(confirm_token: str | None, burn: bool = True) -> None:
    """校验一次性确认令牌（危险工具必过）。

    burn=True 校验即焚；burn=False 只验不焚（set_settings 保存成功后再焚，
    失败不吞用户的重试机会）。P3 修（20261118）：校验+焚毁持锁原子化——
    并发两请求同令牌曾可双花。
    """
    from app.services import settings_service

    if not hasattr(_check_confirm, "_lock"):
        import threading

        _check_confirm._lock = threading.Lock()
    # B-06 修（20261124）：独立进程无 Flask context——settings 读写需 _ctx 包裹
    #（与 issue_confirm_token 同款；锁内建 context 保证校验+焚毁原子性不破坏）
    with _check_confirm._lock, _ctx():
        if settings_service.get("mcp_dangerous_enabled", "0") != "1":
            raise RuntimeError("危险工具默认禁用——请先在设置中显式开启 MCP 危险工具")
        expected = settings_service.get("mcp_confirm_token", "") or ""
        # 复审修（🟡）：恒时比较（与 server.py/inbox.py 统一口径——同类比较漏网）
        import hmac as _hmac

        if not expected or not _hmac.compare_digest((confirm_token or "").strip(), expected):
            raise RuntimeError("危险操作需要一次性确认令牌（先调 issue_confirm_token 获取）")
        if burn:
            settings_service.save({"mcp_confirm_token": ""})  # 校验即焚


# ---- 只读工具 ----


def search_videos(query: str, limit: int = 10, scope: str = "all") -> dict:
    """搜索视频（何时用：按内容找视频/找知识；如何用：给自然语言 query；
    何时不要用：列举某分类的视频用 videos_by_folder，批量看详情用 batch_video_details）。

    双库检索（BUG-11 修 20261129 拍板二批①）：scope=all（默认）=身份证+知识库
    两库合并（含未入库身份证）；scope=knowledge=仅知识库向量库（已入库内容）；
    scope=identity=仅身份证库（全量身份证）。只增不改：不传 scope 行为=全量，
    旧客户端兼容。
    """
    from app.services import identity_retriever, rag_retriever

    with _ctx():
        limit = max(1, min(20, limit))
        scope = (scope or "all").strip().lower()
        if scope not in ("all", "knowledge", "identity"):
            scope = "all"
        if scope == "knowledge":
            hits = rag_retriever.hybrid_search(query, top_k=limit)
            return {"scope": scope, "results": [
                {"video_id": h.video.id, "title": h.video.title,
                 "url": h.video.video_url, "platform": h.video.platform,
                 "stale": h.stale, "in_kb": True}
                for h in hits if h.video]}
        if scope == "identity":
            matches = identity_retriever.identity_search(query, top_k=limit)
            return {"scope": scope, "results": [
                {"video_id": m["video_id"], "title": m.get("title") or "",
                 "author": m.get("author") or "",
                 "snippet": (m.get("content") or "")[:100]}
                for m in matches]}
        # all：知识库（含已入库状态）+ 身份证库（全量）合并，按 video_id 去重
        results: list[dict] = []
        seen: set[int] = set()
        hits = rag_retriever.hybrid_search(query, top_k=limit)
        for h in hits:
            if h.video and h.video.id not in seen:
                seen.add(h.video.id)
                results.append({"video_id": h.video.id, "title": h.video.title,
                                "url": h.video.video_url, "platform": h.video.platform,
                                "stale": h.stale, "in_kb": True})
        matches = identity_retriever.identity_search(query, top_k=limit)
        for m in matches:
            vid = m.get("video_id")
            if vid in seen:
                continue
            seen.add(vid)
            results.append({"video_id": vid, "title": m.get("title") or "",
                            "author": m.get("author") or "",
                            "snippet": (m.get("content") or "")[:100],
                            "in_kb": False})
        return {"scope": scope, "results": results}


def ask_knowledge(question: str, deep_think: bool = False,
                  folder_id: int | None = None) -> dict:
    """知识库问答（何时用：问「我收藏过什么」类综合问题；如何用：自然语言提问，
    folder_id 可选限定分类范围；何时不要用：列举/统计优先用 list_folders、kb_stats，
    别拿它当通用聊天）。

    图谱+向量双通道检索后 LLM 作答（带引用）。
    """
    from app.services import qa_service

    with _ctx():
        result = qa_service.ask(question,
                                folder_id=int(folder_id) if folder_id else None,
                                deep_think=deep_think)
        return {"answer": result.get("answer"), "intent": result.get("intent"),
                "sources": result.get("sources", [])[:5],
                "generated_by": result.get("generated_by", "llm")}  # BUG-13：生成方式透传


def get_video(video_id: int) -> dict:
    """查看视频身份证全文详情（何时用：已拿到 video_id 且确实要看单条全文/字幕；
    何时不要用：列举一律用 videos_by_folder / batch_video_details / search_videos——
    逐条 get_video 是反模式，会撑爆上下文）。"""
    from app.extensions import db
    from app.models import VideoCard

    with _ctx():
        v = db.session.get(VideoCard, video_id)
        # P3 修（20261118）：软删/演示行不外泄（与 videos_by_folder 口径一致）
        if v is None or v.deleted_at is not None or v.is_demo:
            raise RuntimeError("视频不存在")
        return v.to_dict()


def list_projects() -> list[dict]:
    """列出采集项目（何时用：了解知识库结构；何时不要用：视频检索用 search_videos）。"""
    from app.models import Project

    with _ctx():
        return [{"id": p.id, "name": p.name, "video_count": p.video_count,
                 "status": p.status} for p in Project.query.filter_by(user_id=1).all()]


def kb_stats() -> dict:
    """知识库体检概览（何时用：了解规模/健康度；如何用：无参数）。

    BUG-11（20261129）：口径随双库更新——total（全量身份证）+ included（已入
    知识库）两态分清，助手回答「500 多条身份证/已入库 N 条」有了直接数据源。
    """
    from app.models import VideoCard

    with _ctx():
        base = VideoCard.query.filter_by(deleted_at=None).filter(VideoCard.is_demo.isnot(True))
        total = base.count()
        included = base.filter(VideoCard.kb_status == "included").count()
        return {"total_videos": total, "included_in_kb": included,
                "not_included": total - included}


def starred_videos(limit: int = LIST_CAP) -> dict:
    """列出⭐收藏视频（何时用：问「我收藏/标星了哪些视频」；如何用：limit 可选，默认上限 50；
    何时不要用：按内容找视频用 search_videos，按分类列举用 videos_by_folder）。

    返回轻量字段列表（id/标题/分类/状态/摘要），不含字幕全文。
    """
    from app.models import VideoCard

    with _ctx():
        limit = max(1, min(LIST_CAP, int(limit or LIST_CAP)))
        total = VideoCard.query.filter(
            VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True), VideoCard.starred.is_(True)).count()
        rows = VideoCard.query.filter(
            VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True), VideoCard.starred.is_(True)) \
            .order_by(VideoCard.id.desc()).limit(limit).all()
        return {"videos": [_video_summary(v) for v in rows],
                "total": total, "limit": limit, "truncated": total > limit}


def storage_paths() -> list[dict]:
    """产物路径一览（何时用：找文件在哪/检查磁盘占用；如何用：无参数）。"""
    from app.services.storage_service import list_storage_paths

    with _ctx():
        return [{k: it[k] for k in ("key", "label", "path", "size_bytes")}
                for it in list_storage_paths()]


# ---- 知识库文档层（R4.4：Markdown 镜像阅读）----


def list_library_docs(category: str | None = None, limit: int = LIST_CAP) -> dict:
    """知识库文档清单（何时用：浏览/枚举库内 Markdown 文档，或先看清单再读全文；
    如何用：category 传分类相对路径过滤（如「未分类」「大模型/Agent 开发」），
    limit 默认/上限 50；何时不要用：搜内容用 search_videos，读全文用 read_library_doc，
    库入口用 list_index——本工具只列身份证文档，INDEX.md 与 learning/ 学习区不列入）。

    返回轻量字段（rel_path/title/summary/platform/kb_status），不含正文。
    """
    from app.api import docs as docs_api

    with _ctx():
        items = [it for it in docs_api.scan_library_docs()
                 if not it["is_index"] and not it["is_learning"]]
        cat = (category or "").strip().replace("\\", "/").strip("/")
        if cat:
            items = [it for it in items
                     if it["category"] == cat or it["category"].startswith(cat + "/")]
        limit = max(1, min(LIST_CAP, int(limit or LIST_CAP)))
        total = len(items)
        docs = [{"rel_path": it["rel_path"], "title": it["title"] or it["name"],
                 "summary": it["summary"], "platform": it["platform"],
                 "kb_status": it["kb_status"]}
                for it in items[:limit]]
        return {"docs": docs, "total": total, "limit": limit,
                "truncated": total > limit}


def read_library_doc(path: str) -> dict:
    """读单篇知识库文档全文（何时用：已从 list_library_docs/list_index 拿到 rel_path
    需要看正文时；如何用：path 传库内相对路径；何时不要用：找内容先用 search_videos/
    ask_knowledge 定位，严禁逐篇轮询读全文——全文截 8000 字防上下文爆炸）。

    返回 {rel_path, title, summary, content, truncated}，content 含 front-matter 原文。
    """
    from app.api import docs as docs_api

    with _ctx():
        try:
            doc = docs_api.read_doc(path)
        except ValueError as exc:
            raise RuntimeError("文档路径非法（不允许越出知识库目录）") from exc
        except FileNotFoundError as exc:
            raise RuntimeError("文档不存在（先用 list_library_docs 查看清单）") from exc
        text = doc["text"]
        truncated = len(text) > DOC_CONTENT_CAP
        content = text[:DOC_CONTENT_CAP] + ("…已截断" if truncated else "")
        return {"rel_path": doc["rel_path"], "title": doc["title"],
                "summary": doc["summary"], "content": content,
                "truncated": truncated}


def list_index() -> dict:
    """知识库检索入口（何时用：刚接入不知道库里有什么，先读本工具再深入；
    如何用：无参数；何时不要用：单篇全文用 read_library_doc，问答用 ask_knowledge）。

    返回库根 llms.txt 全文 + 各分类 INDEX.md 摘要行（标题链接清单见 INDEX 全文）。
    """
    from app.api import docs as docs_api
    from app.services import library_index

    with _ctx():
        from app.services.library_export import export_root

        root = export_root()
        llms_path = root / library_index.LLMS_NAME
        llms_txt = ""
        if llms_path.is_file():
            llms_txt = llms_path.read_text(encoding="utf-8", errors="replace")
        indexes = []
        seen: set[str] = set()
        for it in docs_api.scan_library_docs():
            cat = it["category"]
            if it["is_learning"] or not cat or cat in seen:
                continue
            seen.add(cat)
            idx_rel = f"{cat}/{library_index.INDEX_NAME}"
            summary = ""
            try:
                idx_doc = docs_api.read_doc(idx_rel)
                for line in idx_doc["body"].splitlines():
                    if line.startswith(">"):
                        summary = line.lstrip("> ").strip()
                        break
            except (ValueError, FileNotFoundError, OSError) as exc:
                logger.debug("分类索引读取失败（跳过）：%s %s", idx_rel, exc)
            indexes.append({"category": cat, "index_path": idx_rel,
                            "summary": summary})
        return {"llms_txt": llms_txt,
                "indexes": sorted(indexes, key=lambda x: x["category"])}


# ---- 查询类（R3：批量/列举治理，N+1 反模式收口）----


def _video_summary(v) -> dict:
    """视频轻量摘要字段（列表类统一口径：id/标题/分类/状态/摘要）。"""
    summary = (v.ai_summary or "")[:80]
    return {
        "video_id": v.id,
        "title": (v.title or "")[:80],
        "folder_id": v.folder_id,
        "folder_path": (v.folder.path if v.folder else "") or "",
        "status": v.status,
        "knowledge_state": v.knowledge_state,
        "kb_status": v.kb_status,
        "enrich_status": v.enrich_status,
        "summary": summary,
    }


def list_folders() -> dict:
    """分类树+每类计数（何时用：问「有哪些分类/分类结构/每类多少视频」或归档前先看树；
    如何用：无参数；何时不要用：找具体视频用 search_videos）。

    返回嵌套树（含直连 video_count 与子树合计 total_count）；
    未归类视频（无分类）以虚拟节点「未分类」（id=None）并入树尾——表格与正文口径一致。
    """
    from sqlalchemy import func

    from app.extensions import db
    from app.models import VideoCard
    from app.services import folder_service

    with _ctx():
        tree = folder_service.get_tree()
        # 报告#11：补 is_demo 过滤——演示视频此前混入计数，与正式口径打架
        rows = db.session.query(VideoCard.folder_id, func.count(VideoCard.id)) \
            .filter(VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True)) \
            .group_by(VideoCard.folder_id).all()
        direct: dict[int | None, int] = dict(rows)

        def _fill(nodes: list[dict]) -> int:
            """递归填 video_count（直连）与 total_count（含子树）。返回子树合计。"""
            acc = 0
            for node in nodes:
                sub = _fill(node.get("children") or [])
                node["video_count"] = direct.get(node["id"], 0)
                node["total_count"] = node["video_count"] + sub
                acc += node["total_count"]
            return acc

        grand = _fill(tree)
        # N3：实体同名「未分类」文件夹标注——防助手把它当未归类口径（实测曾答「未分类 0 条」）
        for node in tree:
            if node.get("name") == "未分类":
                node["note"] = (f"⚠ 用户自建同名实体文件夹（id={node['id']}，共 {node.get('total_count', 0)} 条）"
                                "——不是「未归类」口径；未归类视频请看树尾虚拟节点「未分类」")
        unclassified = direct.get(None, 0)
        if unclassified:
            # 虚拟节点并入树尾：助手回答「未分类 N 条」有了直接数据源
            tree.append({
                "id": None, "name": "未分类", "path": "未分类", "level": 1,
                "children": [], "is_virtual": True,
                "video_count": unclassified, "total_count": unclassified,
            })
        return {"folders": tree, "total_videos": unclassified + grand,
                "unclassified": unclassified}


def videos_by_folder(folder_id: int | None = None, path: str | None = None,
                     include_children: bool = True,
                     limit: int = LIST_CAP) -> dict:
    """按分类列视频（何时用：问「某分类下有什么/放了哪些视频」；
    如何用：folder_id 或 path 二选一，path="未分类" 查无分类（未归类）视频，limit 默认 50 上限 50；
    何时不要用：按内容找视频用 search_videos，看单条全文用 get_video；
    ⚠ 未归类视频只能 path="未分类" 查（folder_id IS NULL）——folder_id 查不到它们，
    也不要用实体同名「未分类」文件夹的 id（那是用户自建文件夹，不是未归类口径）。

    返回轻量字段列表（id/标题/分类/状态/摘要），不含字幕全文。
    """
    from app.extensions import db
    from app.models import Folder, VideoCard
    from app.services.folder_service import subtree_like

    with _ctx():
        # 报告#11：支持查「未分类」（folder_id 为 NULL）——此前该口径根本查不了
        if path and path.strip() == "未分类":
            limit = max(1, min(LIST_CAP, int(limit or LIST_CAP)))
            q = VideoCard.query.filter(
                VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True),
                VideoCard.folder_id.is_(None))
            total = q.count()
            rows = q.order_by(VideoCard.id.desc()).limit(limit).all()
            return {"folder": {"id": None, "path": "未分类"},
                    "videos": [_video_summary(v) for v in rows],
                    "total": total, "limit": limit,
                    "truncated": total > limit,
                    "hint": (f"共 {total} 条，仅返回前 {limit} 条（列表类上限 {LIST_CAP}）")
                            if total > limit else ""}
        folder = None
        if folder_id is not None:
            folder = db.session.get(Folder, int(folder_id))
        elif path:
            from app.services import folder_service

            folder = folder_service.find_by_path(path.strip())
        if folder is None:
            raise RuntimeError("分类不存在（请先用 list_folders 查看分类树）")

        ids = [folder.id]
        if include_children:
            subs = Folder.query.filter(
                Folder.view_scope == folder.view_scope,  # P2-F：防 demo/real 树串
                Folder.path.like(subtree_like(folder.path), escape="\\"),
                Folder.is_deleted == 0).all()
            ids.extend(f.id for f in subs)
        limit = max(1, min(LIST_CAP, int(limit or LIST_CAP)))
        total = VideoCard.query.filter(
            VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True),
            VideoCard.folder_id.in_(ids)).count()
        rows = VideoCard.query.filter(
            VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True),
            VideoCard.folder_id.in_(ids)) \
            .order_by(VideoCard.id.desc()).limit(limit).all()
        # N3：实体同名「未分类」文件夹防呆——同查未归类真实计数，防口径分裂
        warn = ""
        if folder.name == "未分类":
            real_unclassified = VideoCard.query.filter(
                VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True),
                VideoCard.folder_id.is_(None)).count()
            warn = (f"⚠ 这是用户自建的「未分类」同名实体文件夹（id={folder.id}，{total} 条）——"
                    f"不是「未归类」口径；未归类视频（无分类）共 {real_unclassified} 条。"
                    f"回答「未分类有几条」请以 {real_unclassified} 为准（可传 path=\"未分类\" 复核）。")
        return {"folder": {"id": folder.id, "path": folder.path},
                "videos": [_video_summary(v) for v in rows],
                "total": total, "limit": limit,
                "truncated": total > limit,
                **({"warning": warn} if warn else {}),
                "hint": (f"共 {total} 条，仅返回前 {limit} 条（列表类上限 {LIST_CAP}），"
                         "需要更细范围请指定子分类或用 batch_video_details 按 id 查") if total > limit
                        else ""}


def batch_video_details(video_ids: list[int], limit: int = 20) -> dict:
    """批量查视频摘要（何时用：拿到多个 video_id 后一次看摘要；
    如何用：video_ids 传 id 数组，一次最多 50 条，只回摘要字段；
    何时不要用：需要单条字幕/全文才用 get_video——严禁逐条 get_video 拼列表）。

    返回 [{video_id,title,folder_path,status,summary...}] + missing 未找到 id。
    """
    from app.extensions import db
    from app.models import VideoCard

    with _ctx():
        try:
            ids = [int(x) for x in (video_ids or [])][:LIST_CAP]
        except (TypeError, ValueError) as exc:
            raise RuntimeError("video_ids 必须是整数数组") from exc
        if not ids:
            raise RuntimeError("video_ids 不能为空")
        limit = max(1, min(LIST_CAP, int(limit or 20)))
        rows = db.session.query(VideoCard).filter(
            VideoCard.id.in_(ids), VideoCard.deleted_at.is_(None),
            db.or_(VideoCard.is_demo.is_(None), VideoCard.is_demo == 0)).all()
        by_id = {v.id: v for v in rows}
        videos = [_video_summary(by_id[i]) for i in ids if i in by_id][:limit]
        missing = [i for i in ids if i not in by_id]
        return {"videos": videos, "missing": missing, "count": len(videos)}


def get_settings(keys: list[str] | None = None) -> dict:
    """读取设置（何时用：查画质/下载策略/限额/路径/缓存等日常参数；
    如何用：keys 传键名数组或省略读全部；何时不要用：改设置用 set_settings）。

    秘密键（API Key/密保答案）返回脱敏串，不回明文。
    """
    from app.services import settings_service

    with _ctx():
        all_cfg = settings_service.get_all(mask_secrets=True)
        if keys:
            all_cfg = {k: all_cfg.get(k, "") for k in keys}
        return {"settings": all_cfg, "masked_secrets": True,
                "writable_daily_keys": sorted(DAILY_SETTING_KEYS),
                "note": "秘密键已脱敏；模型配置键请用 set_model_config；"
                        "账号安全类键（security_question/security_answer/local_auto_login）"
                        "需确认令牌"}


# ---- 写工具（非危险）----


def collect_video(share_url: str, ai_level: str = "basic") -> dict:
    """采集一条视频入知识库（何时用：丢一条抖音/B站/YouTube 链接自动干活；
    如何用：share_url=分享文本或链接，ai_level=basic/enriched/full；
    何时不要用：整夹采集请提示用户走界面「发起采集」（REST /api/tasks/collect，MCP 未提供整夹工具）。

    走单条入库链路（含字幕/转写/下载策略）。
    """
    from app.api.imports import single_import_impl

    with _ctx():
        resp = single_import_impl({"url": share_url, "ai_level": ai_level,
                                   "fetch_transcript": True})
        # P1-0a 同款（20261111）：single_import_impl 返回 Flask Response——取 get_json
        result = resp.get_json() if hasattr(resp, "get_json") else resp
        if not isinstance(result, dict):
            result = {"code": 1001, "msg": "入库返回异常"}
        return {"code": result.get("code"), "msg": result.get("msg"),
                "data": result.get("data")}


def classify_video(video_id: int, folder_id: int | None = None,
                   path: str | None = None) -> dict:
    """归档/改分类（何时用：把视频移到某分类、确认 AI 分类建议；
    如何用：folder_id 或 path 二选一；何时不要用：批量看分类用 videos_by_folder）。

    与 REST 同一服务层（video_service.update_video）：分类变更联动重建向量。
    """
    from app.extensions import db
    from app.models import Folder
    from app.services import video_service

    with _ctx():
        folder = None
        if folder_id is not None:
            folder = db.session.get(Folder, int(folder_id))
        elif path:
            from app.services import folder_service

            folder = folder_service.find_by_path(path.strip())
        if folder is None:
            raise RuntimeError("目标分类不存在（先用 list_folders 查看分类树）")
        video, rebuild_info = video_service.update_video(video_id,
                                                         {"folder_id": folder.id})
        if video is None:
            raise RuntimeError("视频不存在")
        try:
            from app.services import embedding_service

            embedding_service.update_folder_for_chunks(video.id, folder.id)
        except Exception as exc:  # 向量联动失败不回滚归档（与 REST 口径一致）
            logger.warning("归档后片段分类同步失败 video=%s：%s", video_id, exc)
        return {"video_id": video_id, "folder_id": folder.id,
                "folder_path": folder.path, "rebuilt": rebuild_info.get("rebuilt")}


def enrich_video(video_id: int, force: bool = False) -> dict:
    """AI 增强（何时用：补关键词/摘要/分类建议；如何用：video_id，force=true 重算；
    何时不要用：只想看内容别增强——增强会消耗 LLM 费用）。"""
    from app.services import ai_enrich

    with _ctx():
        try:
            return ai_enrich.enrich_video(video_id, force=force)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc


def rebuild_video_vectors(video_id: int) -> dict:
    """重建单条视频向量（何时用：换模型/检索不到该条时；如何用：传 video_id；
    何时不要用：全库重建是危险操作 rebuild_all_vectors，别用它循环全库）。"""
    from app.services import video_service

    with _ctx():
        return video_service.rebuild_vectors(video_id)


def set_settings(updates: dict, confirm_token: str = "") -> dict:
    """写设置（何时用：改画质/下载策略/限额/路径/缓存等日常参数；
    如何用：updates 传 {键: 值}，仅接受日常参数键（get_settings 的
    writable_daily_keys）；何时不要用：模型配置用 set_model_config，
    账号安全类键（security_question/security_answer/local_auto_login）属危险项
    需要一次性确认令牌）。"""
    if not isinstance(updates, dict) or not updates:
        raise RuntimeError("updates 必须是 {键: 值} 且非空")
    risky = [k for k in updates if k in RISKY_SETTING_KEYS]
    unknown = [k for k in updates
               if k not in DAILY_SETTING_KEYS and k not in RISKY_SETTING_KEYS]
    if unknown:
        if all(k in MODEL_SETTING_KEYS for k in unknown):
            raise RuntimeError(f"模型配置键 {unknown} 请用 set_model_config 修改")
        raise RuntimeError(f"设置项 {unknown} 不支持助手修改，请到设置页手动操作")
    if risky:
        with _ctx():
            _check_confirm(confirm_token, burn=False)  # 账号安全类：先验不焚
    from app.services import settings_service

    with _ctx():
        settings_service.save({k: str(v) for k, v in updates.items()})
        if risky:
            # P3 修（20261118）：保存成功才焚——失败场景令牌保留可重试
            settings_service.save({"mcp_confirm_token": ""})
        return {"saved": sorted(updates.keys()),
                "settings": settings_service.get_all(mask_secrets=True)}


# ---- 管理类（R3：设置页能做的 MCP 都能做）----


def set_model_config(base_url: str | None = None, api_key: str | None = None,
                     model: str | None = None, temperature: float | None = None,
                     max_tokens: int | None = None, emb_base_url: str | None = None,
                     emb_api_key: str | None = None, emb_model: str | None = None,
                     emb_model_path: str | None = None) -> dict:
    """模型配置（何时用：改对话模型/Embedding 的地址、Key、模型名；
    如何用：只传要改的字段，密钥传明文（内部加密），传 *** 视为不改；
    何时不要用：改日常参数用 set_settings，改完请用 test_model_connection 验证）。"""
    updates: dict[str, str] = {}
    secret_keys = {"llm_api_key", "emb_api_key"}
    for key, val in (("llm_base_url", base_url), ("llm_api_key", api_key),
                     ("llm_model", model), ("emb_base_url", emb_base_url),
                     ("emb_api_key", emb_api_key), ("emb_model", emb_model),
                     ("emb_model_path", emb_model_path)):
        if val is None:
            continue
        s = str(val).strip()
        # R4.4 P1-6/P1-A/P2-H 三类视为「不改」：纯星号（***/****）、
        # 系统真实掩码（含 ***，如 sk-r***-123）、密钥类空值（防误清）。
        # 与 settings_service.save 的「秘密键传空值不清空」口径对齐
        if set(s) == {"*"} or "***" in s:
            continue
        if key in secret_keys and not s:
            continue
        updates[key] = s  # P2-1：strip 后落库（防首尾空格入 key）
    if temperature is not None:
        updates["llm_temperature"] = str(temperature)
    if max_tokens is not None:
        updates["llm_max_tokens"] = str(int(max_tokens))
    if not updates:
        raise RuntimeError("至少传一个要修改的模型配置字段")
    from app.services import settings_service

    with _ctx():
        settings_service.save(updates)
        return {"saved": sorted(updates.keys()),
                "hint": "模型配置已保存——建议调 test_model_connection 验证连通性",
                "settings": settings_service.get_all(mask_secrets=True)}


def test_model_connection(kind: str = "llm", override: dict | None = None) -> dict:
    """模型连接测试（何时用：改完模型配置后验证；如何用：kind=llm|embedding，
    override 可传 {base_url,api_key,model} 试连不落库；何时不要用：本地 ASR 模型
    用设置页扫描）。"""
    from app.services import llm_client

    with _ctx():
        if kind == "embedding":
            return llm_client.test_embedding(override)
        return llm_client.test_connection(override)


def wizard_status() -> dict:
    """首次使用向导状态（何时用：判断模型/登录态/首次采集是否配好；
    如何用：无参数；何时不要用：细节配置直接读 get_settings）。"""
    from app.models import DouyinAccount, Project
    from app.services import bootstrap, settings_service

    with _ctx():
        llm_ok = bool(settings_service.get("llm_base_url")
                      and settings_service.get("llm_model"))
        has_account = DouyinAccount.query.filter_by(user_id=1, is_active=1).count() > 0
        has_project = Project.query.filter_by(user_id=1).count() > 0
        return {
            "step1_model": llm_ok,
            "step2_cookie": has_account,
            "step3_collect": has_project,
            "consent": bool(settings_service.get("consent_accepted_at")),
            "current_step": bootstrap.get_wizard_step(1),
        }


def config_checkup() -> dict:
    """配置体检（何时用：排查「为什么不能用/哪里没配好」；如何用：无参数；
    何时不要用：内容层面体检用 kb_stats/flow_health_check）。

    组合只读检查：模型/Embedding 配置、下载策略、Cookie 状态、存储路径、向量进度。
    """
    from app.services import rebuild_service, settings_service
    from app.services.storage_service import list_storage_paths

    with _ctx():
        llm_ok = bool(settings_service.get("llm_base_url")
                      and settings_service.get("llm_model"))
        emb_ok = bool(settings_service.get("emb_model") or settings_service.get("emb_model_path"))
        issues = []
        if not llm_ok:
            issues.append("未配置大模型（llm_base_url/llm_model）——AI 功能不可用，"
                          "请到设置→模型配置")
        if not emb_ok:
            issues.append("未配置 Embedding（emb_model 或 emb_model_path）——"
                          "语义检索降级关键词通道")
        if settings_service.get("bili_cookie_status", "unknown") == "invalid":
            issues.append("B站 Cookie 失效——收藏夹采集/字幕将失败，请到设置→登录态更新")
        if settings_service.get("mcp_enabled", "0") == "1" \
                and not settings_service.get("mcp_token", ""):
            issues.append("MCP HTTP 通道已开但未设置连接令牌——通道实际不开放")
        return {
            "ok": not issues,
            "issues": issues,
            "llm_configured": llm_ok,
            "embedding_configured": emb_ok,
            "video_download_policy": settings_service.get("video_download_policy",
                                                          "extract_only"),
            "video_quality": settings_service.get("video_quality", "720p"),
            "bili_cookie_status": settings_service.get("bili_cookie_status", "unknown"),
            "mcp_enabled": settings_service.get("mcp_enabled", "0") == "1",
            "storage": [{k: it[k] for k in ("key", "label", "path", "size_bytes")}
                        for it in list_storage_paths()],
            "rebuild_progress": rebuild_service.get_progress(),
        }


def backup_export(include_videos: bool = False) -> dict:
    """导出数据备份包（何时用：用户要求备份；如何用：include_videos=true 连视频文件
    一起打包（很慢很大）；何时不要用：恢复用 backup_restore）。"""
    from app.services import backup_service

    with _ctx():
        return backup_service.export_backup(include_videos=include_videos)


# ---- 危险工具（服务端拦截确认令牌）----


def set_knowledge_state(video_id: int, state: str, confirm_token: str = "") -> dict:
    """【危险】标记知识状态（何时用：清理垃圾内容/标记古早；何时不要用：不确定就先用 get_video 看）。

    需要一次性确认令牌（issue_confirm_token）；junk 会清向量与图谱实体（与 REST 同一服务层实现）。
    """
    from app.services import video_service

    with _ctx():
        _check_confirm(confirm_token)
        try:
            v = video_service.set_knowledge_state(video_id, state)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        if v is None:
            raise RuntimeError("视频不存在")
        return {"video_id": video_id, "state": state}


def delete_video(video_id: int, confirm_token: str = "") -> dict:
    """【危险】删除视频身份证（何时用：清理误采/垃圾；何时不要用：想留档请改用 set_knowledge_state=junk）。

    不可恢复（向量/图谱联动删除）；需要一次性确认令牌。
    """
    from app.services import audit_service, video_service

    with _ctx():
        _check_confirm(confirm_token)
        ok_del = video_service.delete_video(video_id)
        audit_service.log("mcp.delete_video", {"video_id": video_id, "deleted": bool(ok_del)})
        return {"deleted": bool(ok_del)}


def clear_library(confirm_token: str = "") -> dict:
    """【危险】清空全库（何时用：用户明确要求重置知识库；何时不要用：删个别视频用
    delete_video）。不可恢复：全部视频身份证+向量+图谱联动删除；需要一次性确认令牌。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import audit_service, video_service

    with _ctx():
        _check_confirm(confirm_token)
        # P2 修（20261118）：口径对齐 agent_tools._exec_clear_library——
        # 演示数据归「清除演示资料」、笔记归笔记删除，清库只清真实视频
        ids = [row[0] for row in db.session.query(VideoCard.id)
               .filter(VideoCard.deleted_at.is_(None),
                       db.or_(VideoCard.is_demo.is_(None), VideoCard.is_demo == 0),
                       db.or_(VideoCard.is_note.is_(None), VideoCard.is_note == 0)).all()]
        deleted = 0
        for vid in ids:
            if video_service.delete_video(vid):
                deleted += 1
        audit_service.log("mcp.clear_library", {"deleted": deleted, "total": len(ids)})
        return {"deleted": deleted, "total": len(ids)}


def rebuild_all_vectors(confirm_token: str = "") -> dict:
    """【危险】重建全库向量（何时用：换 Embedding 模型/维度迁移后；何时不要用：单条
    用 rebuild_video_vectors）。重建期间检索结果不完整；维度不一致会先删旧向量表；
    需要一次性确认令牌。"""
    from app.services import audit_service, rebuild_service

    with _ctx():
        _check_confirm(confirm_token)
        st = rebuild_service.start_rebuild()
        audit_service.log("mcp.rebuild_all_vectors",
                          {"started": bool(st.get("running") or st.get("started"))})
        return st


def backup_restore(zip_path: str, confirm_token: str = "") -> dict:
    """【危险】恢复备份（何时用：用户明确要求用备份包回滚；何时不要用：只是查看备份
    列表请到设置页）。会校验并暂存数据包，覆盖当前数据；需要一次性确认令牌。"""
    from pathlib import Path

    from app.services import audit_service, backup_service

    with _ctx():
        _check_confirm(confirm_token)
        result = backup_service.stage_restore(Path(str(zip_path)))
        audit_service.log("mcp.backup_restore", {"zip_path": str(zip_path),
                                                 "items": len(result.get("items") or [])})
        return {"staged": True, "items": result.get("items"),
                "hint": "备份已校验暂存——重启应用后自动执行恢复"}


def change_password(old_password: str, new_password: str,
                    confirm_token: str = "") -> dict:
    """【危险】修改登录密码（何时用：用户明确要求改密码；何时不要用：忘记密码用
    设置页的密保找回流程）。需旧密码验证；需要一次性确认令牌。"""
    from app.extensions import db
    from app.models import User

    with _ctx():
        _check_confirm(confirm_token)
        if len(new_password or "") < 6:
            raise RuntimeError("新密码至少 6 位")
        user = db.session.get(User, 1)
        if user is None or not user.check_password(old_password or ""):
            raise RuntimeError("旧密码错误")
        user.set_password(new_password)
        db.session.commit()
        from app.services import audit_service

        audit_service.log("mcp.password_change", user_id=user.id)
        return {"changed": True}
