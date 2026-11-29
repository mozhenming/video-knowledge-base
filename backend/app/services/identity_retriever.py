"""
身份证向量服务（评测轮 N16：身份证物理分库）

职责：为每条视频身份证建立独立于知识库的向量+FTS 索引（identity_chunk /
identity_vec / identity_fts），素材只取干净字段——标题/文案/关键词/AI 总结，
**不含字幕与评论**（数据干净优先，命中精度优先于覆盖面）。

与知识库检索的关系：完全隔离——知识库问答走 rag_retriever.hybrid_search
（vec_chunks），身份证找视频走本文件 identity_search（identity_vec）；
智能搜索「本地身份证」源升级为向量+关键词双通道（search_pipeline 接线）。

触发时机：入库（upsert_from_raw）/AI 增强完成（ai_summary 更新）/全库重建/
删除联动——四处接线保证 identity 向量与身份证数据同步。
"""
from __future__ import annotations

import logging

from app.extensions import db
from app.models import IdentityChunk, VideoCard
from app.services import llm_client, vector_store

logger = logging.getLogger(__name__)


def _identity_text(video: VideoCard) -> str:
    """拼接身份证干净素材（不含字幕/评论——数据干净优先）。

    字段缺省跳过不拼空串；关键词/AI 总结是 enriched 档产出，未增强的视频
    天然只有标题+文案（质量随处理级别递增，重增强后重索引即升级）。
    """
    parts: list[str] = []
    title = (video.title or "").strip()
    if title:
        parts.append(f"标题：{title}")
    desc = (getattr(video, "desc_text", "") or getattr(video, "brief_desc", "") or "").strip()
    if desc:
        parts.append(f"文案：{desc[:800]}")
    kw = (video.ai_keywords or "").strip()
    if kw:
        parts.append(f"关键词：{kw}")
    summary = (video.ai_summary or "").strip()
    if summary:
        parts.append(f"AI 总结：{summary[:600]}")
    author = (video.author_nickname or "").strip()
    if author:
        parts.append(f"作者：{author}")
    return "\n".join(parts).strip()


def index_identity(video: VideoCard) -> bool:
    """为单条视频建立/更新身份证向量（upsert 语义）。

    返回：是否成功（失败标 embedding_status=failed 可重试；素材为空跳过）。
    素材为空（无标题无文案）的视频不建块——脏数据不进向量库。

    事务边界（与 index_video 同款）：业务行先 commit 释放写锁，再用独立短事务
    写 identity_vec/identity_fts——否则挂起事务期间裸连接写虚拟表必撞锁
    （busy_timeout 5s/条×142 条=12 分钟假死的实测根因）。
    """
    try:
        text = _identity_text(video)
        if not text:
            return False
        row = IdentityChunk.query.filter_by(video_id=video.id).first()
        if row is None:
            row = IdentityChunk(video_id=video.id, content=text)
            db.session.add(row)
        else:
            row.content = text
        row.embedding_status = "pending"
        db.session.commit()  # 先提交业务行，释放写锁再写向量
        try:
            vec = llm_client.embed([text], is_query=False)[0]
        except Exception as exc:
            logger.info("身份证向量化失败（标 failed 可重试）video=%s：%s", video.id, exc)
            row.embedding_status = "failed"
            db.session.commit()
            return False
        ok_vec = vector_store.identity_upsert(row.id, vec)
        ok_fts = vector_store.identity_add_fts(row.id, text)
        row.embedding_status = "done" if (ok_vec and ok_fts) else "failed"
        row.vector_row_id = row.id if ok_vec else None
        db.session.commit()
        return row.embedding_status == "done"
    except Exception as exc:
        logger.warning("身份证索引异常 video=%s：%s", getattr(video, "id", "?"), exc)
        db.session.rollback()
        return False


def remove_identity(video_id: int) -> None:
    """删除某视频的身份证向量块（删除视频联动）。"""
    try:
        row = IdentityChunk.query.filter_by(video_id=video_id).first()
        if row is None:
            return
        vector_store.identity_delete(row.id)
        db.session.delete(row)
        db.session.flush()
    except Exception as exc:
        logger.warning("身份证索引删除异常 video=%s：%s", video_id, exc)


def identity_search(query: str, top_k: int = 10) -> list[dict]:
    """身份证向量+关键词双通道检索（找视频场景）。

    返回：[{video_id, title, author, content, dist, vec_hit, kw_hit}] 按融合
    排名降序（RRF 同款口径，W_VEC/W_KW 与知识库一致）；已删视频过滤。
    向量化失败时自动降级仅 FTS 关键词通道（与 hybrid_search 同策略）。
    """
    from collections import Counter

    from app.services.rag_retriever import RRF_K, W_KW, W_VEC, _fts_quote

    vec_rank: dict[int, int] = {}
    vec_dist: dict[int, float] = {}
    try:
        q_vec = llm_client.embed([query], is_query=True)[0]
        pairs = vector_store.identity_knn(q_vec, k=max(top_k * 3, 15))
        vec_rank = {cid: rank for rank, (cid, _d) in enumerate(pairs, start=1)}
        vec_dist = dict(pairs)
    except Exception as exc:
        logger.info("身份证向量通道降级仅关键词（%s）", exc)

    kw_rank: dict[int, int] = {}
    try:
        import jieba

        from app.services.storage_service import jieba_cache_file

        jieba.dt.cache_file = str(jieba_cache_file())
        words = [w.strip() for w in jieba.cut(query) if len(w.strip()) >= 2]
        if words:
            hit_counts: Counter[int] = Counter()
            for w in dict.fromkeys(words):
                for cid in vector_store.identity_fts_match(_fts_quote(w), 60):
                    hit_counts[cid] += 1
            threshold = 2 if len(dict.fromkeys(words)) >= 3 else 1
            qualified = [(cid, c) for cid, c in hit_counts.items() if c >= threshold]
            qualified.sort(key=lambda x: -x[1])
            kw_rank = {cid: rank for rank, (cid, _c) in enumerate(qualified[: max(top_k * 3, 15)], start=1)}
    except Exception as exc:
        logger.warning("身份证 FTS 检索失败（不影响向量通道）：%s", exc)

    scores: dict[int, float] = {}
    for cid in set(vec_rank) | set(kw_rank):
        s = 0.0
        if cid in vec_rank:
            s += W_VEC / (RRF_K + vec_rank[cid])
        if cid in kw_rank:
            s += W_KW / (RRF_K + kw_rank[cid])
        scores[cid] = s
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
    if not ranked:
        return []
    rows = IdentityChunk.query.filter(IdentityChunk.id.in_([cid for cid, _ in ranked])).all()
    by_id = {r.id: r for r in rows}
    results: list[dict] = []
    for cid, score in ranked:
        row = by_id.get(cid)
        if row is None:
            continue
        video = db.session.get(VideoCard, row.video_id)
        if video is None or video.deleted_at is not None:
            continue
        results.append({
            "video_id": video.id,
            "title": video.title or "",
            "author": video.author_nickname or "",
            "content": row.content,
            "score": round(score, 6),
            "dist": vec_dist.get(cid),
            "vec_hit": cid in vec_rank,
            "kw_hit": cid in kw_rank,
        })
    return results


def reindex_all(progress_cb=None) -> dict:
    """全库身份证向量重建（rebuild_service 联动调用）。

    返回：{total, ok, failed, empty}——empty=素材为空未建块。
    """
    stats = {"total": 0, "ok": 0, "failed": 0, "empty": 0}
    videos = VideoCard.query.filter(VideoCard.deleted_at.is_(None)).all()
    for i, v in enumerate(videos, start=1):
        stats["total"] += 1
        if index_identity(v):
            stats["ok"] += 1
        elif not _identity_text(v):
            stats["empty"] += 1
        else:
            stats["failed"] += 1
        if progress_cb and i % 10 == 0:
            progress_cb(i, len(videos))
    db.session.commit()
    return stats
