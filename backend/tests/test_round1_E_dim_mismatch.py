# -*- coding: utf-8 -*-
"""全量测试第一遍抓出的集成回归：向量维度不一致（换找料模型未重建）不许 500。

场景：向量表按 1536 维建表（未配真实模型时期），用户配置真实 bge-m3（1024 维）后
查询向量 1024 维 → vec0 抛 OperationalError: Dimension mismatch → 问答 500。
修复口径：
1. vector_store.knn 把维度不匹配转 RuntimeError（中文指路「一键重建全库向量」）
2. rag_retriever.hybrid_search 兜底降级仅关键词通道，绝不冒泡 500
3. vector_store.upsert 失败返回 False 并给可行动日志（不抛异常）
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def app_ctx(client):
    """基于 conftest 的临时库 client 取 app 上下文（建表维度=配置维度）。"""
    app = client.application
    with app.app_context():
        yield app


def _make_mismatch(app_ctx):
    """把向量表改造成与查询向量不一致的维度（drop 后按 1536 重建）。"""
    from app.services import vector_store

    with vector_store.vec_conn() as conn:
        conn.execute("DROP TABLE IF EXISTS vec_chunks")
        conn.execute(
            "CREATE VIRTUAL TABLE vec_chunks USING vec0("
            "embedding float[1536], chunk_id INTEGER PRIMARY KEY)"
        )
        conn.commit()
    return vector_store


def test_knn_dimension_mismatch_raises_actionable_error(app_ctx, monkeypatch):
    """knn 遇维度不一致 → RuntimeError 且文案指路一键重建。"""
    vector_store = _make_mismatch(app_ctx)
    with pytest.raises(RuntimeError, match="一键重建全库向量"):
        vector_store.knn([0.1] * 1024, k=5)


def test_hybrid_search_degrades_to_keyword_not_500(app_ctx, monkeypatch):
    """hybrid_search 向量通道异常 → 降级关键词通道正常返回，不抛异常。"""
    import app.services.rag_retriever as rr
    from app.services import embedding_service, vector_store

    _make_mismatch(app_ctx)
    # 真实模型返回 1024 维（与 1536 表不一致）
    monkeypatch.setattr(rr.llm_client, "embed", lambda texts, **kw: [[0.1] * 1024] * len(texts))
    # 建一条关键词可命中的片段（FTS 通道照常工作）
    from app.models import VideoCard

    video = VideoCard(user_id=1, platform="douyin", aweme_id="dimtest1",
                      title="维度不一致降级测试视频", desc_text="降级关键词")
    from app.extensions import db

    db.session.add(video)
    db.session.commit()
    embedding_service.index_video(video)  # 写入失败不抛（upsert 返回 False）
    hits = rr.hybrid_search("降级关键词", top_k=5)  # 不许抛异常
    assert isinstance(hits, list)


def test_upsert_dimension_mismatch_returns_false(app_ctx, monkeypatch):
    """upsert 遇维度不一致 → 返回 False（调用方可标 failed），不抛。"""
    vector_store = _make_mismatch(app_ctx)
    ok = vector_store.upsert(1, [0.1] * 1024)
    assert ok is False
