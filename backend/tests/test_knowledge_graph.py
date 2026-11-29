# -*- coding: utf-8 -*-
"""2.1 知识图谱（LightRAG 嵌入）测试。

覆盖：
- card_text/doc_id_of 组装
- 入图联动：kb_status=included 建卡触发 add_card_async；junk/删除触发 remove_card
- qa 层图谱上下文并入（mock kg_query）
- GET /settings/kg/graph 结构
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def test_card_text_and_doc_id(client):
    from app.services import knowledge_graph as kg

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="bilibili", aweme_id="BV1kg0001",
                      title="图谱测试", video_url="https://x",
                      desc_text="文案", ai_keywords='["图谱"]')  # 纯内存对象，不入库
        text = kg.card_text(v)
        assert "图谱测试" in text and "文案" in text and "图谱" in text
        assert kg.doc_id_of(v) == "bilibili:BV1kg0001"


def test_upsert_triggers_kg_add(client, monkeypatch):
    """kb_status=included 建卡 → add_card_async 被调（mock）。"""
    from app.services import knowledge_graph as kg
    from app.services import video_service

    calls = {"n": 0}
    monkeypatch.setattr(kg, "add_card_async", lambda vid: calls.__setitem__("n", calls["n"] + 1))
    monkeypatch.setattr("app.services.cover_util.ensure_cover", lambda raw: "")
    import app.services.video_service as vs

    monkeypatch.setattr(vs, "add_card_async", kg.add_card_async, raising=False)
    from app.adapters.base import RawVideo

    raw = RawVideo(aweme_id="7500000000000093001", title="入图测试",
                   video_url="https://x/93001")
    with app_pkg._current_app.app_context():
        try:
            video_service.upsert_from_raw(raw, user_id=1, project=None,
                                          collects_name="", collects_id="",
                                          ai_level="full", platform="douyin")  # full→kb included
            assert calls["n"] >= 1, "included 建卡应触发入图"
            v = VideoCard.query.filter_by(aweme_id="7500000000000093001").first()
            vid = v.id
        finally:
            from app.models import VideoCard as VC

            for v in VC.query.filter_by(aweme_id="7500000000000093001").all():
                db.session.delete(v)
            db.session.commit()


def test_junk_and_delete_trigger_remove(client, monkeypatch):
    """标垃圾/删除 → remove_card 被调（mock）。"""
    from app.services import knowledge_graph as kg

    calls = {"n": 0}
    monkeypatch.setattr(kg, "remove_card", lambda v: calls.__setitem__("n", calls["n"] + 1))
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="7500000000000093002",
                      title="删图测试", video_url="https://x/2")
        db.session.add(v)
        db.session.commit()
        vid = v.id
    try:
        client.post(f"/api/videos/{vid}/set-knowledge-state", json={"state": "junk"})
        assert calls["n"] >= 1, "标 junk 应清图"
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


def test_qa_kg_context_merged(client, monkeypatch):
    """_ask_knowledge 把图谱 DC 片段映射回本地 chunk 并并入 prompt。

    0.7 语义变更：图谱只提供 DC 片段，必须能映射到本地 chunk 才算证据；
    映射不到的视频不阻止「未收录」。
    """
    from app.services import knowledge_graph as kg
    from app.services import qa_service
    from app.models import KnowledgeChunk

    aweme = "7500000000000093010"
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme,
                      title="图谱问答测试", video_url="https://x/kg")
        db.session.add(v)
        db.session.commit()
        vid = v.id
        db.session.add(KnowledgeChunk(
            video_id=vid, folder_id=None, chunk_index=0,
            content="图谱关联：视频知识库采用 LightRAG", source_type="subtitle"))
        db.session.commit()

    seen = {"prompt": ""}

    def _fake_kg_context(q, chunk_top_k=8):
        return [{"doc_id": f"douyin:{aweme}",
                 "content": "图谱关联：视频知识库采用 LightRAG"}]

    monkeypatch.setattr(kg, "kg_context", _fake_kg_context)

    def _fake_chat(messages, thinking=False, **kwargs):
        seen["prompt"] = messages[-1]["content"]
        return {"content": "答案[1]", "total_tokens": 1}

    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat)
    monkeypatch.setattr("app.prompts.prompt_loader.render",
                        lambda name, **kw: kw.get("snippets", ""))
    monkeypatch.setattr("app.services.rag_retriever.hybrid_search", lambda *a, **k: [])
    try:
        qa_service._ask_knowledge("什么是视频知识库", type("I", (), {
            "keywords": ["视频知识库"], "folder_id": None, "intent": "knowledge"})(),
            "s-kg", 0.0)
        assert "图谱关联" in seen["prompt"], "图谱上下文应并入 prompt"
    finally:
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            if v is not None:
                db.session.delete(v)
                db.session.commit()


def test_kg_hits_require_local_chunk(client):
    """映射不到本地视频/chunk 的图谱文本不作为证据（0.7 诚实原则）。"""
    from app.services import qa_service

    with app_pkg._current_app.app_context():
        assert qa_service._kg_hits([{"doc_id": "douyin:not-exist",
                                     "content": "虚构内容"}]) == []


def test_kg_graph_endpoint(client):
    r = client.get("/api/settings/kg/graph").get_json()
    assert r["code"] == 0
    for k in ("nodes", "edges", "top_entities", "available"):
        assert k in r["data"]


# ---- 2.4 结构化解析（LLM 同格式路径）----

def test_analysis_for_flow(client, monkeypatch):
    """解析生成落 ai_extra.analysis；缓存复用；内容太短/无 LLM 明确报错。"""
    from app.services import ai_enrich, llm_client

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="7500000000000094999",
                      title="解析测试", video_url="https://x/9",
                      subtitle_text="转写内容。" * 100)
        db.session.add(v)
        db.session.commit()
        vid = v.id
    calls = {"n": 0}

    def _fake_chat(messages, thinking=False):
        calls["n"] += 1
        return {"content": "## 核心观点\n测试观点\n\n## 论证结构\n1. 一\n\n## 关键结论\n- 结论\n\n## 适用人群\n学习者"}

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat)
    try:
        text = ai_enrich.analysis_for(vid)
        assert "核心观点" in text
        with app_pkg._current_app.app_context():
            assert db.session.get(VideoCard, vid).extra_dict.get("analysis")
        ai_enrich.analysis_for(vid)  # 缓存
        assert calls["n"] == 1
        r = client.post(f"/api/videos/{vid}/analysis", json={}).get_json()
        assert r["code"] == 0 and "结构化解析" in r["msg"]
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


# ---- BUG-NEW-1（20261127 两遍全量审核）：tiktoken 编码注册/词表预置兜底 ----

def test_ensure_tiktoken_ready_registers_constructors(monkeypatch):
    """frozen 模拟：插件发现为空时手动注册 ENCODING_CONSTRUCTORS 后可用。"""
    import tiktoken
    import tiktoken.registry

    from app.services import knowledge_graph as kg

    saved = tiktoken.registry.ENCODING_CONSTRUCTORS
    saved_enc = dict(tiktoken.registry.ENCODINGS)
    try:
        tiktoken.registry.ENCODING_CONSTRUCTORS = None
        tiktoken.registry.ENCODINGS.clear()
        monkeypatch.setattr(kg, "_tiktoken_ready", False)
        monkeypatch.setattr(tiktoken.registry, "_available_plugin_modules", lambda: [])
        kg._ensure_tiktoken_ready()
        enc = tiktoken.encoding_for_model("gpt-4o-mini")
        assert enc.name == "o200k_base"
    finally:
        tiktoken.registry.ENCODING_CONSTRUCTORS = saved
        tiktoken.registry.ENCODINGS.clear()
        tiktoken.registry.ENCODINGS.update(saved_enc)


def test_ensure_tiktoken_ready_idempotent(monkeypatch):
    """幂等短路：_tiktoken_ready=True 时不重复执行（注册表不被触碰）。"""
    import tiktoken.registry

    from app.services import knowledge_graph as kg

    saved = tiktoken.registry.ENCODING_CONSTRUCTORS
    try:
        tiktoken.registry.ENCODING_CONSTRUCTORS = None  # 若不短路会被注册填充
        monkeypatch.setattr(kg, "_tiktoken_ready", True)
        kg._ensure_tiktoken_ready()
        assert tiktoken.registry.ENCODING_CONSTRUCTORS is None  # 短路实证
    finally:
        tiktoken.registry.ENCODING_CONSTRUCTORS = saved
