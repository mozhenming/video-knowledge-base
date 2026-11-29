# -*- coding: utf-8 -*-
"""1.2 身份证字段增强 + 1.3 过时知识库标记测试。

覆盖：
- set-knowledge-state 端点：normal/junk/stale 流转；非法 state 拦截；junk 清向量
- 检索层：junk 跳过、stale 降权且 Hit.stale 标记（mock KNN/FTS）
- 问答三口径：全古早（专口径）/ 混有古早（注明）/ 未收录
- 详情：card_no 序号 + stale_suggest 古早建议（超阈值）
- 列表：knowledge_state 筛选 + 发布时间排序
"""
from __future__ import annotations

from datetime import datetime, timedelta

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def _make_card(aweme_id="7500000000000000001", state="normal",
               publish_days_ago=None, project_id=None) -> int:
    v = VideoCard(user_id=1, project_id=project_id, platform="douyin",
                  aweme_id=aweme_id, title=f"测试{aweme_id}",
                  video_url=f"https://www.douyin.com/video/{aweme_id}",
                  knowledge_state=state)
    if publish_days_ago is not None:
        v.publish_time = datetime.now() - timedelta(days=publish_days_ago)
    db.session.add(v)
    db.session.commit()
    return v.id


def _cleanup(vid: int):
    db.session.delete(db.session.get(VideoCard, vid))
    db.session.commit()


# ---- 标记端点 ----

def test_set_knowledge_state_flow(client):
    """normal→stale→junk→normal 流转；非法值拦截。"""
    with app_pkg._current_app.app_context():
        vid = _make_card()
    try:
        for state, kw in (("stale", "古早"), ("junk", "垃圾"), ("normal", "恢复")):
            r = client.post(f"/api/videos/{vid}/set-knowledge-state", json={"state": state})
            body = r.get_json()
            assert body["code"] == 0, body
            assert body["data"]["knowledge_state"] == state
            assert kw in body["msg"]
        r2 = client.post(f"/api/videos/{vid}/set-knowledge-state", json={"state": "bad"})
        assert r2.get_json()["code"] != 0
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


def test_junk_clears_vectors(client, monkeypatch):
    """标 junk 时调用向量清理（防幽灵片段）。"""
    from app.services import vector_store

    calls = {"n": 0}
    monkeypatch.setattr(vector_store, "delete_by_video",
                        lambda vid: calls.__setitem__("n", calls["n"] + 1))
    with app_pkg._current_app.app_context():
        vid = _make_card()
    try:
        client.post(f"/api/videos/{vid}/set-knowledge-state", json={"state": "junk"})
        assert calls["n"] == 1
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


# ---- 检索层：junk 跳过 / stale 降权 ----

def test_search_skips_junk_and_downweights_stale(client, monkeypatch):
    """hybrid_search：junk 命中被丢弃；stale 保留但 score×0.5 且 Hit.stale=True。"""
    from app.services import rag_retriever

    with app_pkg._current_app.app_context():
        vid_junk = _make_card("7500000000000000011", state="junk")
        vid_stale = _make_card("7500000000000000012", state="stale")
        vid_norm = _make_card("7500000000000000013", state="normal")
    try:
        with app_pkg._current_app.app_context():
            from app.models import KnowledgeChunk

            chunks = {}
            for vid, key in ((vid_junk, "junk"), (vid_stale, "stale"), (vid_norm, "norm")):
                c = KnowledgeChunk(video_id=vid, folder_id=None, content=f"{key} 内容",
                                   start_ts_ms=0)
                db.session.add(c)
                db.session.flush()
                chunks[key] = c.id
            db.session.commit()

        # mock 两通道都命中三片段
        monkeypatch.setattr(rag_retriever, "_fts_search",
                            lambda q, k: {chunks["junk"]: 1, chunks["stale"]: 1, chunks["norm"]: 1})
        monkeypatch.setattr("app.services.llm_client.embed",
                            lambda texts: [[0.5] * 1536])
        monkeypatch.setattr("app.services.vector_store.knn",
                            lambda vec, k: [(chunks["norm"], 0.1), (chunks["stale"], 0.2), (chunks["junk"], 0.3)])

        hits = rag_retriever.hybrid_search("测试", top_k=5)
        ids = {h.video.id for h in hits}
        assert vid_junk not in ids, "junk 必须被检索跳过"
        by_video = {h.video.id: h for h in hits}
        assert by_video[vid_norm].stale is False
        assert by_video[vid_stale].stale is True
        # stale 降权：原始 RRF 同分情况下 stale 得分减半，排后面
        assert by_video[vid_norm].score > by_video[vid_stale].score
    finally:
        with app_pkg._current_app.app_context():
            for vid in (vid_junk, vid_stale, vid_norm):
                _cleanup(vid)


# ---- 问答三口径 ----

def test_qa_three_answer_modes(client, monkeypatch):
    """全古早→专口径；混有古早→注明；全 junk 过滤后空→真未收录。"""
    from app.models import KnowledgeChunk
    from app.services import qa_service, rag_retriever

    # 全程单一 app_context（Hit 持有 ORM 对象，context 退出会 Detached）
    with app_pkg._current_app.app_context():
        def _mk(state, idx):
            vid = _make_card(f"75000000000000001{idx}", state=state)
            c = KnowledgeChunk(video_id=vid, folder_id=None, content=f"c{idx}", start_ts_ms=0)
            db.session.add(c)
            db.session.commit()
            v = db.session.get(VideoCard, vid)
            return rag_retriever.Hit(chunk=c, score=1.0, video=v,
                                     stale=(state == "stale"))

        hit_stale1 = _mk("stale", 21)
        hit_stale2 = _mk("stale", 22)
        hit_norm = _mk("normal", 23)
        try:
            # 全古早
            monkeypatch.setattr(rag_retriever, "hybrid_search",
                                lambda *a, **k: [hit_stale1, hit_stale2])
            monkeypatch.setattr(qa_service, "_verify_hits", lambda q, p: p)
            r = qa_service._find_video("测试", _FakeIntent(), "s1", 0.0)
            assert "仅在被标记「古早」" in r["answer"], r["answer"]
            # 混有古早
            monkeypatch.setattr(rag_retriever, "hybrid_search",
                                lambda *a, **k: [hit_norm, hit_stale1])
            r2 = qa_service._find_video("测试", _FakeIntent(), "s2", 0.0)
            assert "古早" in r2["answer"] and "找到 2 个" in r2["answer"]
            # 空（如全被 junk 过滤）→ 真未收录
            monkeypatch.setattr(rag_retriever, "hybrid_search", lambda *a, **k: [])
            r3 = qa_service._find_video("测试", _FakeIntent(), "s3", 0.0)
            assert r3["intent"] == "unanswered" or "未收录" in r3["answer"] or r3.get("options")
        finally:
            for h in (hit_stale1, hit_stale2, hit_norm):
                _cleanup(h.video.id)


class _FakeIntent:
    keywords = ["测试"]
    folder_id = None
    intent = "find_video"


# ---- 详情字段与列表 ----

def test_detail_card_no_and_stale_suggest(client):
    """详情带 card_no 序号；发布超阈值且 normal → stale_suggest=True。"""
    from app.services import settings_service

    settings_service.save({"stale_days": "30"})
    with app_pkg._current_app.app_context():
        vid_old = _make_card("7500000000000000201", publish_days_ago=90)
        vid_new = _make_card("7500000000000000202", publish_days_ago=1)
    try:
        r1 = client.get(f"/api/videos/{vid_old}").get_json()
        assert r1["data"]["card_no"] == "douyin:7500000000000000201"
        assert r1["data"]["stale_suggest"] is True
        r2 = client.get(f"/api/videos/{vid_new}").get_json()
        assert r2["data"]["stale_suggest"] is False
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid_old)
            _cleanup(vid_new)
        settings_service.save({"stale_days": ""})


def test_list_filter_and_sort(client):
    """knowledge_state 筛选 + 发布时间排序。"""
    from app.models import Project

    with app_pkg._current_app.app_context():
        p = Project(user_id=1, name="筛选测试", mode="manual")
        db.session.add(p)
        db.session.commit()
        pid = p.id
        vid_new = _make_card("7500000000000000301", publish_days_ago=1, project_id=pid)
        vid_old = _make_card("7500000000000000302", publish_days_ago=90, project_id=pid)
        vid_stale = _make_card("7500000000000000303", state="stale", project_id=pid)
    try:
        r = client.get(f"/api/projects/{pid}/videos",
                       query_string={"knowledge_state": "stale"}).get_json()
        assert r["data"]["total"] == 1
        assert r["data"]["items"][0]["knowledge_state"] == "stale"
        r2 = client.get(f"/api/projects/{pid}/videos",
                        query_string={"sort": "publish_desc"}).get_json()
        ids = [i["id"] for i in r2["data"]["items"]]
        assert ids.index(vid_new) < ids.index(vid_old), "publish_desc 新的在前"
    finally:
        with app_pkg._current_app.app_context():
            for vid in (vid_new, vid_old, vid_stale):
                _cleanup(vid)
            db.session.delete(db.session.get(Project, pid))
            db.session.commit()
