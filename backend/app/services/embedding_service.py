# -*- coding: utf-8 -*-
"""
Embedding 与知识库索引服务（BUG-10 口径重构 20261129）

职责：干净元数据切分（chunk_service.split_clean_meta）→ Embedding → 写向量表与 FTS。
     素材=锚点块（标题/文案/关键词/主旨）+ 分节块（AI 摘要逐要点）；字幕/平台总结/
     评论一律不进索引——字幕只作 AI 增强 Prompt 原料，整篇摘要作父块在 qa 组装时
     回喂 LLM（rag 父子块，见 qa_service._ask_knowledge）。
降级：未配置向量模型（云端 API / 本地轻量模型）时用确定性哈希占位向量（检索档位归
     keyword=仅关键词）；真实向量化失败同样降级并标记。
联动：视频删除/移动/编辑时由调用方触发重建（video_service / folder_service）。
"""
from __future__ import annotations

import logging

from app.extensions import db
from app.models import KnowledgeChunk, VideoCard
from app.services import chunk_service, llm_client, vector_store

logger = logging.getLogger(__name__)


def index_video(video: VideoCard) -> dict:
    """把一个视频的干净元数据切分并写入知识库（向量 + FTS）。

    BUG-10 口径重构（20261129）：唯一入库素材=split_clean_meta 产物
    （锚点块+分节块）；字幕/平台总结/评论退出索引（拍板二批②⑥）。
    返回：{"chunks": 索引片段数, "vector_failed": 向量写入失败数}
    """
    drafts = chunk_service.split_clean_meta(
        video.title, video.desc_text, video.keywords_list, video.ai_summary
    )
    if not drafts:
        video.kb_status = "excluded"  # 无任何素材可索引
        db.session.commit()
        return {"chunks": 0, "vector_failed": 0}

    # 批量向量化（失败降级哈希占位向量兜底——检索档位归 keyword=仅关键词）
    # 索引侧=文档侧（is_query=False：不加查询指令前缀，与查询侧口径配对）
    texts = [d.content for d in drafts]
    try:
        vectors = llm_client.embed(texts, is_query=False)
    except Exception as exc:
        logger.info("Embedding 降级为哈希占位向量（keyword 档）（%s）", exc)
        vectors = [vector_store.fake_embedding(t) for t in texts]

    total = 0
    chunk_vec_pairs: list[tuple[int, list[float], str]] = []
    for draft in drafts:
        chunk = KnowledgeChunk(
            video_id=video.id,
            folder_id=video.folder_id,
            chunk_index=draft.chunk_index,
            content=draft.content,
            source_type=draft.source_type,
            start_ts_ms=draft.start_ts_ms,
            end_ts_ms=draft.end_ts_ms,
            embedding_status="done",
        )
        db.session.add(chunk)
        db.session.flush()
        chunk_vec_pairs.append((chunk.id, None, draft.content))  # vec 后填
        total += 1
    # 事务边界（关键）：业务行先提交释放写锁，再用独立短事务写向量/FTS，
    # 否则 SQLAlchemy 持锁期间裸连接写 vec_chunks 会 database is locked
    db.session.commit()

    # 向量/FTS 写入逐条容错（v4 图6：失败不再冒泡 500，标 failed 可经「重建向量」重试）
    failed = 0
    # 复审修（🟡）：zip strict=False 截断=尾部 chunk 没向量却保持 done（假成功）——
    # 长度不匹配时把未写入的尾部 chunk 标 failed（可重试，业务数据不丢）
    if len(vectors) < len(chunk_vec_pairs):
        for chunk_id, _, _ in chunk_vec_pairs[len(vectors):]:
            chunk = db.session.get(KnowledgeChunk, chunk_id)
            if chunk:
                chunk.embedding_status = "failed"
            failed += 1
        db.session.commit()
    for (chunk_id, _, content), vec in zip(chunk_vec_pairs, vectors, strict=False):
        ok_vec = vector_store.upsert(chunk_id, vec)
        ok_fts = vector_store.add_fts(chunk_id, content)
        if not (ok_vec and ok_fts):
            failed += 1
            chunk = db.session.get(KnowledgeChunk, chunk_id)
            if chunk:
                chunk.embedding_status = "failed"  # 失败标记：可重试，业务数据不丢

    # 审核修（🟡）：excluded=用户显式「移出知识库」决定——重建/项目重建不得静默拉回
    # （与 retranscribe 审计③「入不入库由用户显式决定」同语义）；pending/未设定正常升级
    if video.kb_status != "excluded":
        video.kb_status = "included"
    db.session.commit()
    logger.info("视频 %s 已入库：%s 个片段（向量失败 %s）", video.aweme_id, total, failed)
    return {"chunks": total, "vector_failed": failed}




def update_folder_for_chunks(video_id: int, folder_id: int | None) -> None:
    """视频移动分类时同步 chunk.folder_id（检索按分类过滤的正确性保证）。"""
    KnowledgeChunk.query.filter_by(video_id=video_id).update({"folder_id": folder_id})
    db.session.commit()
