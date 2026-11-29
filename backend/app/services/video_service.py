# -*- coding: utf-8 -*-
"""
视频身份证服务

职责：原始视频 → 身份证落库（aweme_id 去重 upsert）、封面本地化、编辑/删除/
     重建向量联动、处理级别控制（借鉴增强 E：basic 零 LLM / enriched / full 入库）。
上下游：collector 调 upsert_from_raw；api/videos 调编辑删除；search 一键入库复用。
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from pathlib import Path

import httpx
from flask import current_app

from app.adapters.base import RawVideo
from app.extensions import db
from app.models import KnowledgeChunk, Project, VideoCard
from app.services import cover_util

logger = logging.getLogger(__name__)


def upsert_from_raw(
    raw: RawVideo,
    user_id: int,
    project: Project | None,
    collects_name: str,
    collects_id: str,
    ai_level: str = "enriched",
    platform: str = "douyin",
    overwrite_subtitle: bool = False,
) -> dict:
    """落库一条视频（去重 upsert）。返回 {"created","kb_upgraded",...}。

    复审修（🟡）：注解原为 bool 与实际 dict 不符——调用方按 dict 用（res["created"]），
    bool 注解会误导 `if upsert_from_raw(...):`（dict 恒真=假成功）。

    参数：raw — 原始视频 DTO
          user_id — 归属用户
          project — 来源项目（可空）
          collects_name/collects_id — 来源收藏夹
          ai_level — 处理级别：basic（仅身份证零 LLM）/ enriched（AI 增强）/ full（+入库向量化）
    返回：{"created": True=新建 / False=已存在仅更新统计（AC-5.2-4 去重语义），
           "kb_upgraded": 本次是否触发知识库状态升级（L3：重采 full 升级 excluded/pending），
           "subtitle_overwritten": 本次是否覆盖了旧文案（终极测试 N1 扩展：
             单条入库勾选拉取文案=用户显式要新文案 → 覆盖；整夹批量保持跳过语义）}
    """
    existing = (
        VideoCard.query.filter_by(platform=platform, aweme_id=raw.aweme_id).first()
    )
    if existing:
        # 重复采集：更新统计与同步时间；本次档位更高（full）时升级入库状态（L3）
        _sync_stats(existing, raw)
        # 终极测试 N1 扩展：单条显式重采（勾选拉取文案）覆盖旧文案——原「已有文案
        # 不覆盖」保护在此场景变成「白转写+假成功 msg」（用户不能手动编辑文案，
        # 保护理由不成立）；整夹批量保持跳过（overwrite_subtitle=False）
        subtitle_overwritten = False
        if overwrite_subtitle and (getattr(raw, "subtitle_text", "") or "").strip():
            new_sub = (raw.subtitle_text or "").strip()
            if new_sub != (existing.subtitle_text or "").strip():
                existing.subtitle_text = new_sub[:20000]
                subtitle_overwritten = True
        existing.synced_at = datetime.now()
        kb_upgraded = False
        if ai_level == "full" and existing.kb_status != "included":
            existing.kb_status = "pending"
            kb_upgraded = True
        # v1.8.0 审计④：重采 enriched/full 对旧条目补排 AI 增强——此前 existing 分支
        # 不碰 enrich_status，选「+AI 自动填写」重采对旧条目静默无效（pending 队列不收）
        enrich_rescheduled = False
        if ai_level in ("enriched", "full") and existing.enrich_status not in ("done", "pending"):
            existing.enrich_status = "pending"
            enrich_rescheduled = True
        db.session.commit()
        _schedule_md_export(existing.id)  # 知识库文件化：统计/文案更新后重写 .md
        # N16 身份证物理分库：更新后同步重建 identity 向量（干净素材：标题/文案/
        # 关键词/AI 总结，不含字幕评论；单块嵌入成本低，失败降级不影响入库）
        try:
            from app.services.identity_retriever import index_identity

            index_identity(existing)
            db.session.commit()
        except Exception:
            logger.warning("身份证向量索引失败（降级继续）id=%s", existing.id, exc_info=True)
        if subtitle_overwritten:
            # v1.8.0 审计②：仅身份证（excluded）条目只改文案不动向量——
            # 此前无条件调度向量化会让 excluded 条目进 RAG 库（违反「问答搜不到」承诺）；
            # 并清掉可能的残留旧向量（included→excluded 后又重采的边缘）
            if existing.kb_status == "excluded":
                _purge_vectors(existing.id)
            else:
                _schedule_vectorize(existing.id)  # 文案变了——重建向量进检索
        if kb_upgraded:
            # L1 闭环：升级为入知识库后自动向量化（后台线程，不阻断返回）
            _schedule_vectorize(existing.id)
        return {"created": False, "kb_upgraded": kb_upgraded,
                "subtitle_overwritten": subtitle_overwritten,
                "enrich_rescheduled": enrich_rescheduled}

    video = VideoCard(
        user_id=user_id,
        project_id=project.id if project else None,
        platform=platform,
        aweme_id=raw.aweme_id,
        source_collects_id=collects_id,
        source_collects_name=collects_name or None,
        title=raw.title,
        desc_text=raw.desc_text,
        author_nickname=raw.author_nickname,
        sec_uid=raw.sec_uid,
        video_url=raw.video_url,
        cover_remote_url=raw.cover_remote_url,
        platform_ai_summary=raw.platform_ai_summary or None,
        subtitle_text=raw.subtitle_text or None,
        subtitle_segments=json.dumps(getattr(raw, "subtitle_segments", None) or [],
                                    ensure_ascii=False),
        digg_count=raw.digg_count,
        collect_count=raw.collect_count,
        comment_count=raw.comment_count,
        play_count=raw.play_count,
        share_count=raw.share_count,
        duration_ms=raw.duration_ms,
        publish_time=raw.publish_time,
        collected_at=datetime.now(),
        synced_at=datetime.now(),
        # v4 条3/7：mock 采集产出自动标记演示资料（与 aweme_id 前缀双保险）
        is_demo=1 if (raw.aweme_id.startswith(("demo", "mock")) or getattr(raw, "extra", {}).get("mock")) else 0,
        # 处理级别（借鉴 E）：basic 不排 AI；enriched/full 排 AI 增强
        enrich_status="pending" if ai_level in ("enriched", "full") else "none",
        kb_status="pending" if ai_level == "full" else "excluded",
    )
    # raw.extra 落 ai_extra（2.9 local_fp 等；此前仅用于 mock 判定被丢弃）
    extra = getattr(raw, "extra", None) or {}
    if extra:
        import json as _json

        video.ai_extra = _json.dumps(extra, ensure_ascii=False)
    db.session.add(video)
    db.session.flush()  # 拿到 video.id 供封面与向量使用

    # 封面本地化（PRD 4.5：下载到本地避免外链失效；mock 生成色块图）
    video.cover_local_path = cover_util.ensure_cover(raw)

    db.session.commit()

    # 知识库文件化（建议 4B）：身份证落 Markdown 镜像（异步容错，失败不影响入库）
    _schedule_md_export(video.id)

    # N16 身份证物理分库：新条目同步建 identity 向量（干净素材，失败降级不影响入库）
    try:
        from app.services.identity_retriever import index_identity

        index_identity(video)
        db.session.commit()
    except Exception:
        logger.warning("身份证向量索引失败（降级继续）id=%s", video.id, exc_info=True)

    # 2.1 知识图谱：入知识库（full 级别）的身份证增量入图（后台线程，LLM 实体抽取不阻断入库）
    if ai_level == "full":
        try:
            from app.services.knowledge_graph import add_card_async

            add_card_async(video.id)
        except Exception:
            logger.warning("入图调度失败（不影响入库）：%s", video.aweme_id, exc_info=True)
    # 2.3 评论抓取（开关开时后台抓；重采幂等——已有评论跳过）
    try:
        from app.services.comments_service import fetch_and_store_async

        fetch_and_store_async(video.id)
    except Exception:
        logger.warning("评论抓取调度失败（不影响入库）：%s", video.aweme_id, exc_info=True)
    # AI 增强与入库排队（由任务线程/调用方异步执行，此处仅标记状态；
    # mock/演示模式下由 seed 或批量接口直接执行，保证无 API 也能出完整演示数据）
    # 2.2 L1 闭环：full 档入库后自动向量化（本地模型零成本自动；云模型按用户确认开关）
    if ai_level == "full" and _should_auto_vectorize():
        _schedule_vectorize(video.id)
    return {"created": True, "kb_upgraded": False, "subtitle_overwritten": False}


def _should_auto_vectorize() -> bool:
    """L1 成本策略：本地 Embedding 零成本自动向量化；云 Embedding 按用户确认开关。

    settings 键 vectorize_auto_cloud：默认 "0"（云向量化需用户到设置页开启自动，
    避免不知情产生费用——借鉴增强 E 控成本语义）。
    """
    from app.services.model_scan import current_embedding_target

    try:
        if current_embedding_target().get("kind") == "local":
            return True
    except Exception:
        logger.warning("Embedding 目标判定失败，按云口径处理", exc_info=True)
    from app.services import settings_service

    return settings_service.get("vectorize_auto_cloud", "0") == "1"


_VECTORIZE_LOCK = threading.Lock()


def _schedule_vectorize(video_id: int) -> None:
    """后台线程向量化单视频（L1：入库/升级后自动建向量，不阻断调用方；T83 互斥）。"""

    import app as app_pkg

    app_instance = app_pkg._current_app

    def _run():
        with app_instance.app_context(), _VECTORIZE_LOCK:
            try:
                rebuild_vectors(video_id)
            except Exception:
                logger.warning("自动向量化失败（可手动重建）：%s", video_id, exc_info=True)

    from app.utils import bg

    bg.submit(_run)  # P3 修（20261119）：共享有界线程池（替代每任务一线程）


def _sync_stats(video: VideoCard, raw: RawVideo) -> None:
    """同步统计字段（重复采集更新场景）。"""
    video.digg_count = raw.digg_count if raw.digg_count is not None else video.digg_count
    video.collect_count = raw.collect_count if raw.collect_count is not None else video.collect_count
    video.comment_count = raw.comment_count if raw.comment_count is not None else video.comment_count
    video.play_count = raw.play_count if raw.play_count is not None else video.play_count
    video.share_count = raw.share_count if raw.share_count is not None else video.share_count
    if raw.subtitle_text and not video.subtitle_text:
        video.subtitle_text = raw.subtitle_text
    segs = getattr(raw, "subtitle_segments", None) or []
    if segs and not video.subtitle_segments_list:
        video.subtitle_segments = json.dumps(segs, ensure_ascii=False)
    if raw.platform_ai_summary and not video.platform_ai_summary:
        video.platform_ai_summary = raw.platform_ai_summary


def _schedule_md_export(video_id: int) -> None:
    """知识库文件化联动：重写该条身份证的 .md 镜像（异步容错钩子）。

    为什么统一走这里：入库/编辑/增强多处改身份证字段，.md 是衍生镜像——
    调度失败或写失败都只记日志，绝不影响数据库主流程。
    """
    try:
        from app.services import library_export

        library_export.schedule_export(video_id)
    except Exception:  # 钩子失败绝不影响业务（check_exceptions 可观测）
        logger.warning("Markdown 镜像导出调度失败（不影响主流程）：%s", video_id, exc_info=True)


def delete_video(video_id: int) -> bool:
    """删除视频（软删 + 联动删除向量/图谱/本地文件，PRD 5.6）。

    返回：是否存在并删除成功
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        return False
    platform, aweme_id = video.platform, video.aweme_id
    from app.services import vector_store

    # 先删向量与 FTS（knowledge_chunk 由 ORM cascade 删除）
    chunk_ids = [c.id for c in video.chunks]
    for cid in chunk_ids:
        vector_store.delete_by_chunk(cid)
        vector_store.delete_fts(cid)
    # N16 身份证物理分库：删除联动清 identity 向量块（防幽灵身份证继续被检索）
    try:
        from app.services.identity_retriever import remove_identity

        remove_identity(video.id)
    except Exception:
        logger.warning("身份证向量删除失败（降级继续）id=%s", video_id, exc_info=True)
    # 本地文件联动（0.2）：只删该视频白名单命中的 MP4 + 本地封面，防孤儿堆积
    _delete_local_files(platform, aweme_id, video)
    # R4.4 P0-2：删视频联动清学习数据（5 张学习表防孤儿；级联删在 delete(video) 之前）
    _purge_study_data(video_id)
    video.deleted_at = datetime.now()
    db.session.delete(video)  # 身份证物理删除；采集历史在 collect_task 中仍可审计
    db.session.commit()
    # 2.1 知识图谱联动：删除身份证同步清图谱实体（防幽灵实体继续被检索）
    try:
        from app.services.knowledge_graph import remove_doc

        remove_doc(f"{platform}:{aweme_id}")
    except Exception:
        logger.warning("删除身份证清图失败（图谱降级继续）：%s", aweme_id, exc_info=True)
    # R4.1 修复：删除身份证联动清 .md 镜像（remove_video_md 此前是孤儿函数无人调，
    # 删卡会留 .md 孤儿文件）
    try:
        from app.services import library_export

        library_export.remove_video_md(aweme_id)
    except Exception:
        logger.warning("删除身份证清 .md 失败（镜像降级继续）：%s", aweme_id, exc_info=True)
    return True


def _purge_study_data(video_id: int) -> None:
    """R4.4 P0-2：删视频联动清学习数据（防 5 张学习表孤儿）。

    StudyCard 走 ORM 删除（cascade 带走 study_schedule/study_review）；
    学习会话按 video_id 删 study_chat_session，其消息按 session_id 连删。
    study_generation 是出题审计记录（幂等键），随身份证删除保留可追溯。
    """
    from app.models import StudyCard, StudyChatMessage, StudyChatSession

    cards = StudyCard.query.filter_by(video_id=video_id).all()
    for card in cards:
        db.session.delete(card)  # ORM cascade：schedule/reviews 随卡删
    sessions = StudyChatSession.query.filter_by(video_id=video_id).all()
    sess_ids = [s.session_id for s in sessions]
    if sess_ids:
        for msg in StudyChatMessage.query.filter(
                StudyChatMessage.session_id.in_(sess_ids)).all():
            db.session.delete(msg)
    for s in sessions:
        db.session.delete(s)


def _delete_local_files(platform: str, aweme_id: str, video: VideoCard) -> None:
    """删除身份证对应的本地 MP4 与封面（白名单 + 根目录复验，失败不阻断业务）。"""
    try:
        from app.services.video_store import delete_local_videos

        delete_local_videos(platform, aweme_id)
    except Exception:
        logger.warning("本地视频清理失败（不影响身份证删除）：%s", aweme_id, exc_info=True)
    rel = (video.cover_local_path or "").strip()
    if not rel:
        return
    try:
        from app import config as cfg

        root = Path(cfg.UPLOADS_DIR).resolve()
        path = (root / rel).resolve()
        path.relative_to(root)  # 防越权：必须落在 uploads/ 内
        if path.is_file():
            path.unlink()
    except (OSError, ValueError):
        logger.warning("本地封面清理失败（忽略）：%s", rel, exc_info=True)


# ---- 知识生命周期（1.3；REST 与 MCP 共用同一实现）----

KNOWLEDGE_STATES = ("normal", "junk", "stale")
KNOWLEDGE_LABELS = {
    "normal": "已恢复正常",
    "junk": "已标垃圾（问答不再引用）",
    "stale": "已标古早（问答降权并标注）",
}


def set_knowledge_state(video_id: int, state: str) -> VideoCard | None:
    """设置知识状态（normal/junk/stale）。

    junk：清向量 + 清图谱（双保险，防幽灵片段继续被检索）；
    normal：若是从 junk 恢复，重建向量（junk 时已清），避免恢复后检索不到。
    返回：VideoCard；不存在返回 None；state 非法抛 ValueError。
    """
    if state not in KNOWLEDGE_STATES:
        raise ValueError("state 只能是 normal/junk/stale")
    video = db.session.get(VideoCard, video_id)
    if video is None:
        return None
    old = video.knowledge_state
    video.knowledge_state = state
    db.session.commit()

    if state == "junk":
        _purge_vectors_for_junk(video)
    elif state == "normal" and old == "junk":
        _restore_vectors_after_junk(video)
    return video


def _purge_vectors_for_junk(video: VideoCard) -> None:
    """垃圾标记：清向量与图谱（失败只记日志，检索层仍会跳过）。"""
    try:
        from app.services.vector_store import delete_by_video

        delete_by_video(video.id)
    except Exception:
        logger.warning("垃圾标记清理向量失败（检索层仍会跳过）：%s", video.id, exc_info=True)
    try:
        from app.services.knowledge_graph import remove_card

        remove_card(video)
    except Exception:
        logger.warning("垃圾标记清图失败：%s", video.id, exc_info=True)
    # R4.4 P2-9：垃圾标记同步清 .md 镜像（remove_video_md 内部刷新被波及分类的
    # INDEX.md，防已废弃文件继续被检索/索引死链）
    try:
        from app.services import library_export

        library_export.remove_video_md(video.aweme_id)
    except Exception:
        logger.warning("垃圾标记清 .md 失败（镜像降级继续）：%s", video.id, exc_info=True)


def _restore_vectors_after_junk(video: VideoCard) -> None:
    """从 junk 恢复 normal：重建向量（原本在库且已有片段时）。"""
    if video.kb_status != "included" or not video.chunks:
        return
    try:
        rebuild_vectors(video.id)
    except Exception:
        logger.warning("恢复正常后重建向量失败（可手动重建）：%s", video.id, exc_info=True)


def update_video(video_id: int, updates: dict) -> tuple[VideoCard | None, dict]:
    """编辑视频（关键词/摘要/分类/标签/状态）。

    联动：分类或内容变更 → 重建对应向量（PRD AC-5.4-3）。
    返回：(video, {"rebuilt": bool, "chunks": n, "vector_failed": k})——
    向量结果单独带回（v4 图6：业务保存与向量写入解耦，部分失败不回滚业务）。
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        return None, {"rebuilt": False, "chunks": 0, "vector_failed": 0}

    folder_changed = False
    # 后端#32：输入校验——防字符串 tags 逐字符迭代污染标签、悬空 folder_id、任意 status
    if "ai_keywords" in updates:
        kw = updates["ai_keywords"]
        if not isinstance(kw, list):
            kw = [str(kw)] if kw else []
        video.ai_keywords = json.dumps(kw, ensure_ascii=False)
    if "ai_summary" in updates:
        video.ai_summary = updates["ai_summary"] or ""
    if "folder_id" in updates:
        fid = updates["folder_id"]
        if fid is not None:
            from app.models import Folder
            if db.session.get(Folder, fid) is None:
                raise ValueError(f"folder_id={fid} 不存在")
        folder_changed = video.folder_id != fid
        video.folder_id = fid
        video.folder_status = "confirmed"  # 人工设置即确认
    if "status" in updates:
        st = updates["status"]
        if st not in ("normal", "invalid", "private", "removed"):
            raise ValueError(f"非法 status: {st}")
        video.status = st
    if "tags" in updates:
        tags = updates["tags"]
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.replace("，", ",").split(",") if t.strip()]  # 字符串按逗号拆而非逐字符
        if not isinstance(tags, list):
            raise ValueError("tags 必须是列表或逗号分隔字符串")
        _replace_tags(video, tags)
    if "title" in updates:
        video.title = updates["title"]

    db.session.commit()

    # 知识库文件化（建议 4B）：编辑后重写 .md 镜像（异步容错）
    _schedule_md_export(video_id)

    # 内容/分类变更 → 重建向量（若已入库）；结果带回给接口层提示
    rebuild_info = {"rebuilt": False, "chunks": 0, "vector_failed": 0}
    if video.kb_status == "included" and (folder_changed or "ai_keywords" in updates or "ai_summary" in updates):
        rebuild_info = rebuild_vectors(video_id)
        rebuild_info["rebuilt"] = True
    return video, rebuild_info


def _replace_tags(video: VideoCard, tags: list[str]) -> None:
    """整体替换标签集合（去重清洗）。"""
    from app.models import VideoTag

    seen = set()
    cleaned = []
    for t in tags or []:
        t = (t or "").strip()
        if t and t not in seen:
            seen.add(t)
            cleaned.append(t)
    # 先同步删除旧标签再插新值：ORM collection.clear() 的 DELETE 在 flush 时
    # 晚于新 INSERT，同 (video_id, tag) 复插会撞 UNIQUE 约束（线上 PATCH 500 根因）
    VideoTag.query.filter_by(video_id=video.id).delete(synchronize_session=False)
    video.tags = []
    db.session.flush()
    for t in cleaned:
        video.tags.append(VideoTag(tag=t))


def rebuild_vectors(video_id: int) -> dict:
    """重建某视频的全部知识片段与向量。

    返回：{"chunks": 重建片段数, "vector_failed": 向量写入失败数}
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        return {"chunks": 0, "vector_failed": 0}
    # 删除旧片段与向量（事务边界：先 ORM 删除并提交，再独立连接删向量/FTS）
    from app.services import embedding_service, vector_store

    old_chunk_ids = [c.id for c in video.chunks]
    for chunk in list(video.chunks):
        db.session.delete(chunk)
    db.session.commit()
    for cid in old_chunk_ids:
        vector_store.delete_by_chunk(cid)
        vector_store.delete_fts(cid)

    # 重新切分 + 向量化（内部逐条容错，不再冒泡 500）
    return embedding_service.index_video(video)


# ---- 批量重转写（v1.7.0 I4：重新 ASR→回填→AI 重总结覆盖）----

_RETRANS_LOCK = threading.Lock()
_RETRANS_STATE = {"running": False, "total": 0, "done": 0, "failed": 0,
                  "current": "", "errors": [], "finished_at": ""}


def retranscribe_state() -> dict:
    """重转写进度快照（前端轮询用）。"""
    with _RETRANS_LOCK:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in _RETRANS_STATE.items()}


def page_url_of(platform: str, aweme_id: str, video_url: str = "") -> str:
    """B-21 修（20261125）：条目页面 URL——video_url 字段优先（库里存的规范形态）。

    aweme_id 直拼 URL 对 B 站分 P 条目是错形态（aweme_id=BVxxx_pN，B 站只认
    ?p=N）→ 404（逃逸实锤）。video_url 缺失时回落拼接，B 站 _pN 形态转换 ?p=N。
    """
    vu = (video_url or "").strip()
    if vu.startswith("http"):
        return vu
    aid = aweme_id or ""
    if platform == "bilibili":
        m = re.match(r"(.+)_p(\d+)$", aid)
        if m:
            return f"https://www.bilibili.com/video/{m.group(1)}?p={m.group(2)}"
        return f"https://www.bilibili.com/video/{aid}"
    if platform == "youtube":
        return f"https://www.youtube.com/watch?v={aid}"
    return f"https://www.douyin.com/video/{aid}"


def _page_url_for_card(card: VideoCard) -> str:
    return page_url_of(card.platform, card.aweme_id or "", card.video_url or "")


def _fetch_platform_subs(card: VideoCard) -> list[dict] | None:
    """B-20：平台官方字幕提取（YouTube/B 站；抖音无公开字幕接口）。

    返回 [{"text","start_ms","end_ms"}]；无字幕/不支持/失败返回 None。
    """
    try:
        import asyncio as _aio

        if card.platform == "youtube":
            from app.adapters.youtube.client import YoutubeClient

            segs = _aio.run(YoutubeClient().get_transcript_segments(card.aweme_id))
            return segs or None
        if card.platform == "bilibili":
            from app.adapters.bilibili.client import BilibiliClient

            segs = _aio.run(BilibiliClient().get_subtitle_segments(card.aweme_id))
            return segs or None
        return None  # 抖音无公开字幕接口——降级引擎转写
    except Exception as exc:
        logger.info("平台字幕提取失败（降级引擎转写）：%s", str(exc)[:80])
        return None


def _transcribe_for_card(card: VideoCard, source: str = "auto") -> tuple[str, str]:
    """按来源取文案（B-20 重转写指定来源）。

    source："subtitle"=平台字幕优先（免下载秒级；取不到自动降级 auto）/
           "local"=强制本地 ASR / "cloud"=强制云 ASR / "auto"=引擎链现状。
    优先复用本地存量视频；无则临时下载 worst 画质转写后清理。
    返回：(文案, 说明)；失败说明非空。
    """
    from app.services.asr import transcribe
    from app.services.video_store import find_existing_video, make_asr_temp_dir

    force = {"local": "local", "cloud": "cloud"}.get(source)

    # 20261125 二审修：云未启用先拦给中文引导——否则 force=cloud 走到引擎才失败，
    # note 模糊（此前引擎层还会静默回落本地链=选云得本地，E5 同型，已双层堵死）
    if force == "cloud":
        from app.services.asr import status as asr_status

        if not (asr_status() or {}).get("cloud_enabled"):
            return "", ("云 ASR 未启用——请在「设置 → 模型相关」配置并开启云转写，"
                        "或改用「本地 ASR / 字幕优先」来源")

    if source == "subtitle":
        segs = _fetch_platform_subs(card)
        if segs:
            from app.services.asr import Transcript

            # B-20 补：时间轴不丢（此前只 join 文本，segments 沉默丢失）
            return (Transcript("\n".join(s["text"] for s in segs), segs), "已用平台字幕")
        source = "auto"  # 无字幕降级引擎链（force 保持 None）

    existing = find_existing_video(card.platform, card.aweme_id)
    tmp = None
    try:
        if existing is not None:
            text = transcribe(existing, language=None, force=force)
            if text:
                from app.services.asr import punctuate_text

                text = punctuate_text(text)  # 重转写=质量升级场景，默认提纯（保留时间轴）
            return (str(text) or "", "" if text else "本地转写未产出文案")
        # 临时下载（worst 画质，转写后即删）——B-21：URL 走规范形态 helper
        page_url = _page_url_for_card(card) if card.platform in ("douyin", "bilibili", "youtube") else ""
        if not page_url:
            return "", f"平台 {card.platform} 暂不支持重转写"
        from app.services import settings_service as _ss
        from app.services.video_downloader import download_platform_video

        tmp = make_asr_temp_dir()
        cookie = _ss.get("bili_cookie") if card.platform == "bilibili" else ""
        p, _ = download_platform_video(card.platform, page_url, card.aweme_id,
                                       card.title or card.aweme_id, tmp, cookie,
                                       quality="worst")
        text = transcribe(p, language=None, force=force)
        if text:
            from app.services.asr import punctuate_text

            text = punctuate_text(text)  # 保留 Transcript 时间轴
        return (str(text) or "", "" if text else "本地转写未产出文案")
    except Exception as exc:
        # B-32（20261125）：登录态类错误给中文引导——原始英文 ERROR（f2「Fresh
        # cookies...」类）直出用户看不懂；原始错误进日志保排障
        _msg = str(exc)
        logger.info("重转写失败原始错误 vid=%s: %s", card.id, _msg[:200])
        if any(k in _msg.lower() for k in ("cookie", "logged in", "login", "登录")):
            return "", ("重转写失败：平台登录态可能已过期——请到「设置 → 平台登录态」"
                        "更新 Cookie 后重试（或在重新转写菜单改用「云 ASR / 字幕优先」来源）")
        return "", f"重转写失败：{_msg[:90]}"
    finally:
        if tmp is not None:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)


def retranscribe_video(video_id: int, re_enrich: bool = True, source: str = "auto") -> dict:
    """单条重转写（I4）：重新 ASR → 覆盖回填 subtitle_text → AI 重总结 → 重建向量。

    source（B-20）：subtitle=平台字幕优先 / local=本地 ASR / cloud=云 ASR / auto=引擎链。

    v1.8.0 审计③：语义收口为「重转写只管文案」——kb_status 保持原状态：
    excluded 条目只回填文案+AI 总结，不建向量不改状态（入不入库由用户在
    「知识库状态」显式决定）；note 附提示。included/pending 行为不变。
    返回 {"ok": bool, "note": str, "transcript_len": int}
    """
    video = db.session.get(VideoCard, video_id)
    if video is None or video.deleted_at is not None:
        return {"ok": False, "note": "视频不存在", "transcript_len": 0}
    text, note = _transcribe_for_card(video, source=source)
    if not text:
        return {"ok": False, "note": note or "转写未产出文案", "transcript_len": 0}
    video.subtitle_text = text[:20000]
    video.enrich_status = "pending"
    db.session.commit()
    if re_enrich:
        try:
            from app.services import ai_enrich

            ai_enrich.enrich_video(video_id, force=True)  # AI 重总结覆盖
        except Exception:
            logger.warning("重转写后 AI 重总结失败（文案已回填）：%s", video_id, exc_info=True)
    _schedule_md_export(video_id)
    if video.kb_status == "excluded":
        # v1.8.0 审计③：仅身份证条目不建向量不改状态（此前会被 index_video 静默
        # 改写为 included——「重新转写」变成等效「加入知识库」且无提示）
        _purge_vectors(video_id)  # 清可能的残留旧向量
        note = (note or "已重新转写并回填") + "；该视频未入知识库——文案已补全，可在「知识库状态」选择加入后参与问答检索"
    else:
        _schedule_vectorize(video_id)  # 文案变了——重建向量进检索
    return {"ok": True, "note": note or "已重新转写并回填", "transcript_len": len(text)}


def retranscribe_batch(video_ids: list[int], re_enrich: bool = True, source: str = "auto") -> dict:
    """批量重转写（I4）：后台线程逐条处理（_RETRANS_LOCK 串行）。

    返回：{"started": bool, "total": n, "msg": str}——进度走 retranscribe_state 轮询。
    """

    import app as app_pkg

    app_instance = app_pkg._current_app
    with _RETRANS_LOCK:
        if _RETRANS_STATE["running"]:
            return {"started": False, "total": 0,
                    "msg": "上一批重转写还在进行中，请等它完成"}
        _RETRANS_STATE.update(running=True, total=len(video_ids), done=0, failed=0,
                              current="", errors=[], finished_at="")
    if not video_ids:
        _RETRANS_STATE.update(running=False, finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        return {"started": True, "total": 0, "msg": "没有需要重转写的视频"}

    def _run():
        try:
            with app_instance.app_context():
                for vid in video_ids:
                    card = db.session.get(VideoCard, vid)
                    with _RETRANS_LOCK:
                        _RETRANS_STATE["current"] = (card.title if card else f"#{vid}")[:30]
                    try:
                        res = retranscribe_video(vid, re_enrich=re_enrich, source=source)
                        with _RETRANS_LOCK:
                            _RETRANS_STATE["done"] += 1
                            if not res.get("ok"):
                                _RETRANS_STATE["failed"] += 1
                                if len(_RETRANS_STATE["errors"]) < 20:
                                    _RETRANS_STATE["errors"].append(
                                        f"#{vid} {(card.title or '')[:20]}：{res.get('note', '')[:60]}")
                    except Exception as exc:
                        try:
                            db.session.rollback()
                        except Exception:
                            pass
                        with _RETRANS_LOCK:
                            _RETRANS_STATE["done"] += 1
                            _RETRANS_STATE["failed"] += 1
                            if len(_RETRANS_STATE["errors"]) < 20:
                                _RETRANS_STATE["errors"].append(f"#{vid}：{str(exc)[:60]}")
                        logger.warning("批量重转写单条失败 vid=%s：%s", vid, exc, exc_info=True)
        finally:
            with _RETRANS_LOCK:
                _RETRANS_STATE["running"] = False
                _RETRANS_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    from app.utils import bg

    bg.submit(_run)  # P3 修（20261119）：共享有界线程池
    return {"started": True, "total": len(video_ids),
            "msg": f"批量重转写已开始（{len(video_ids)} 条，逐条 30~60 秒，进度见轮询）"}


def _purge_vectors(video_id: int) -> None:
    """清除某视频全部知识片段与向量/FTS（v1.8.0 抽公共：set_kb_status/审计②共用）。

    「excluded=不在 RAG 库」的事实口径保障——凡 kb_status 落到 excluded，
    残留向量一律清掉（身份证保留）。
    """
    from app.services import vector_store

    video = db.session.get(VideoCard, video_id)
    if video is None:
        return
    old_chunk_ids = [c.id for c in video.chunks]
    for chunk in list(video.chunks):
        db.session.delete(chunk)
    db.session.commit()
    for cid in old_chunk_ids:
        vector_store.delete_by_chunk(cid)
        vector_store.delete_fts(cid)


def set_kb_status(video_id: int, kb_status: str) -> VideoCard | None:
    """设置知识库状态（借鉴增强 E：用户手动加入/移出知识库，控 token 成本）。"""
    video = db.session.get(VideoCard, video_id)
    if video is None:
        return None
    if kb_status not in ("excluded", "pending", "included"):
        raise ValueError("非法知识库状态")
    old = video.kb_status
    video.kb_status = kb_status
    db.session.commit()
    # 移出知识库 → 删除向量与片段（但保留身份证）
    if old == "included" and kb_status == "excluded":
        _purge_vectors(video_id)
    # 加入知识库（pending → included 由 embedding_service 处理）
    if kb_status == "included" and old != "included":
        from app.services import embedding_service

        embedding_service.index_video(video)
        # B-27 修（20261125）：事后入知识库同样入图——此前只在入库时 ai_level=full
        # 建图，手动「+入知识库」路径漏建（25 条 included 图谱 0 实体实锤）。
        try:
            from app.services.knowledge_graph import add_card_async

            add_card_async(video.id)
        except Exception:
            logger.warning("入图调度失败（不影响入库）id=%s", video.id, exc_info=True)
    return video
