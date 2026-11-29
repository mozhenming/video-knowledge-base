# -*- coding: utf-8 -*-
"""v1.5 阶段 0 回归测试（0.1~0.7）。

覆盖：
- 知识状态 junk 联动清向量+图谱；normal 恢复
- 删除身份证联动清理本地 MP4/封面（白名单）
- resume 清理旧错误/终态
- 采集 items_state 按视频 ID 去重
- 字幕/ASR 时间轴贯通（segment → chunk）
- B站公开字幕优先 + 时间戳保留
- FTS 操作符转义
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import app as app_pkg
from app.extensions import db
from app.models import CollectTask, KnowledgeChunk, VideoCard


def _mk_video(aweme_id: str, platform: str = "douyin", **kw) -> int:
    v = VideoCard(user_id=1, platform=platform, aweme_id=aweme_id,
                  title=kw.pop("title", "测试视频"), video_url="https://x",
                  **kw)
    db.session.add(v)
    db.session.commit()
    return v.id


def _cleanup_video(vid: int) -> None:
    v = db.session.get(VideoCard, vid)
    if v is not None:
        db.session.delete(v)
        db.session.commit()


def test_set_knowledge_state_junk_clears_vectors_and_kg(client, monkeypatch):
    """0.1：junk 必须同时清向量与图谱（REST/MCP 共用服务层）。"""
    from app.services import knowledge_graph, vector_store

    calls = {"vec": [], "kg": []}
    monkeypatch.setattr(vector_store, "delete_by_video", lambda vid: calls["vec"].append(vid))
    monkeypatch.setattr(knowledge_graph, "remove_card", lambda v: calls["kg"].append(v.id))
    with app_pkg._current_app.app_context():
        vid = _mk_video("7500000000000094101")
    try:
        r = client.post(f"/api/videos/{vid}/set-knowledge-state",
                        json={"state": "junk"}).get_json()
        assert r["code"] == 0, r
        assert calls["vec"] == [vid] and calls["kg"] == [vid]
        with app_pkg._current_app.app_context():
            assert db.session.get(VideoCard, vid).knowledge_state == "junk"
    finally:
        with app_pkg._current_app.app_context():
            _cleanup_video(vid)


def test_set_knowledge_state_normal_restores_vectors(client, monkeypatch):
    """0.1：junk → normal 时重建向量（否则恢复后检索不到）。"""
    from app.services import video_service

    rebuilt = []
    monkeypatch.setattr(video_service, "rebuild_vectors", lambda vid: rebuilt.append(vid))
    with app_pkg._current_app.app_context():
        vid = _mk_video("7500000000000094102", knowledge_state="junk",
                        kb_status="included")
        db.session.add(KnowledgeChunk(video_id=vid, chunk_index=0,
                                      content="可检索片段", source_type="subtitle"))
        db.session.commit()
    try:
        video_service.set_knowledge_state(vid, "normal")
        assert rebuilt == [vid]
    finally:
        with app_pkg._current_app.app_context():
            _cleanup_video(vid)


def test_delete_video_removes_local_mp4_and_cover(client, monkeypatch, tmp_path):
    """0.2：删除身份证联动清理本地 MP4 与封面（只删白名单命中）。"""
    from app import config as cfg
    from app.services import knowledge_graph, video_service

    monkeypatch.setattr(cfg, "BASE_DIR", tmp_path)
    monkeypatch.setattr(cfg, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(knowledge_graph, "remove_doc", lambda doc_id: None)

    aweme = "7500000000000094103"
    video_dir = tmp_path / "video" / "douyin"
    video_dir.mkdir(parents=True)
    mp4 = video_dir / f"douyin_{aweme}_测试.mp4"
    mp4.write_bytes(b"x" * 10)
    cover_dir = tmp_path / "uploads" / "covers"
    cover_dir.mkdir(parents=True)
    cover = cover_dir / "cov.jpg"
    cover.write_bytes(b"x")

    with app_pkg._current_app.app_context():
        vid = _mk_video(aweme, cover_local_path="covers/cov.jpg")
    try:
        assert video_service.delete_video(vid) is True
        assert not mp4.exists() and not cover.exists()
    finally:
        with app_pkg._current_app.app_context():
            _cleanup_video(vid)


def test_delete_video_ignores_file_outside_roots(client, monkeypatch, tmp_path):
    """0.2：不在视频根白名单内的同名文件不能被删（防越权）。"""
    from app import config as cfg
    from app.services import knowledge_graph, video_service

    monkeypatch.setattr(cfg, "BASE_DIR", tmp_path / "app")
    monkeypatch.setattr(cfg, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(knowledge_graph, "remove_doc", lambda doc_id: None)
    outside = tmp_path / "outside"
    outside.mkdir()
    f = outside / "douyin_7500000000000094104_x.mp4"
    f.write_bytes(b"x")
    with app_pkg._current_app.app_context():
        vid = _mk_video("7500000000000094104")
    try:
        video_service.delete_video(vid)
        assert f.exists(), "根目录外的文件绝不能被删除"
    finally:
        with app_pkg._current_app.app_context():
            _cleanup_video(vid)


def test_resume_clears_old_error_and_terminal_state(client, monkeypatch):
    """0.3：resume 清 last_error/finished_at/consecutive_failures。"""
    from app.api import tasks as tasks_api

    monkeypatch.setattr(tasks_api, "_launch", lambda *a, **k: None)
    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x",
                        status="paused", last_error="旧错误",
                        finished_at=datetime.now(), consecutive_failures=2)
        db.session.add(t)
        db.session.commit()
        tid = t.id
    try:
        r = client.post(f"/api/tasks/{tid}/resume").get_json()
        assert r["code"] == 0, r
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert t.status == "pending"
            assert t.last_error is None
            assert t.finished_at is None
            assert t.consecutive_failures == 0
    finally:
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            if t is not None:
                db.session.delete(t)
                db.session.commit()


def test_collector_items_state_dedupes_by_item_id(client):
    """0.3：resume 重跑同一视频不产生重复条目。"""
    from app.adapters.douyin.collector import Collector

    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x", status="running")
        db.session.add(t)
        db.session.commit()
        c = Collector(t.id)
        c._mark_item(t, "标题", "parsing", item_id="aweme-1")
        c._mark_item(t, "标题", "done", item_id="aweme-1")
        items = json.loads(t.items_state)
        assert len(items) == 1
        assert items[0]["status"] == "done"
        db.session.delete(t)
        db.session.commit()


def test_split_by_length_overlap_and_hard_cut():
    """0.6 保留行为（BUG-10 后 _split_by_length 仍服务分节块）：超长句硬切+相邻重叠。"""
    from app.services import chunk_service

    # 超长单句硬切（>MAX_CHUNK=500）
    long_text = "丙" * 1200
    drafts = chunk_service._split_by_length(long_text, source_type="ai_section")
    assert len(drafts) >= 2
    assert all(len(d.content) <= chunk_service.MAX_CHUNK + chunk_service.OVERLAP_CHARS
               for d in drafts), "硬切后不得超窗口上限"
    # 相邻块重叠（第二块开头 = 第一块末尾 OVERLAP_CHARS 字）
    assert drafts[1].content[: chunk_service.OVERLAP_CHARS] == \
        drafts[0].content[-chunk_service.OVERLAP_CHARS:]
    # 短文本单块
    small = chunk_service._split_by_length("一句短话", source_type="ai_section")
    assert len(small) == 1 and small[0].content == "一句短话"


def test_asr_transcript_carries_segments():
    """0.5：ASR 返回值是 str 子类，兼容旧调用并携带时间轴。"""
    from app.services import asr

    t = asr.Transcript("文案", [{"text": "文案", "start_ms": 0, "end_ms": 1200}])
    assert t == "文案"
    assert asr.segments_of(t)[0]["end_ms"] == 1200
    assert asr.segments_of("普通字符串") == []


def test_bilibili_public_subtitle_segments(client, monkeypatch):
    """0.5：B站公开字幕接口优先，保留 from/to 时间轴（无 Cookie）。"""
    from app.adapters.bilibili.client import BilibiliClient

    class _Resp:
        def json(self):
            return {"body": [
                {"content": "第一句", "from": 1.5, "to": 2.5},
                {"content": "第二句", "from": 2.5, "to": 4.0},
            ]}

    c = BilibiliClient(cookie="")
    calls = []

    def fake_get(path, params=None, timeout=15.0, allow_codes=(-101,)):
        calls.append(path)
        if path == "/x/web-interface/view":
            return {"cid": 1, "aid": 2, "bvid": "BV1test12345"}
        if path == "/x/player/v2":
            return {"subtitle": {"subtitles": [
                {"lan": "ai-zh", "subtitle_url": "//example/sub.json"}]}}
        raise AssertionError(f"不应调用 {path}")

    monkeypatch.setattr(c, "_get", fake_get)
    monkeypatch.setattr("app.adapters.bilibili.client.httpx.get",
                        lambda *a, **k: _Resp())
    segs = __import__("asyncio").run(c.get_subtitle_segments("BV1test12345"))
    assert [s["text"] for s in segs] == ["第一句", "第二句"]
    assert segs[0]["start_ms"] == 1500 and segs[1]["end_ms"] == 4000
    assert "/x/player/v2" in calls, "应优先走公开字幕接口"


def test_fts_quote_escapes_operators():
    """0.6：FTS 查询词转义为字符串字面量，操作符不再当语法。"""
    from app.services.rag_retriever import _fts_quote

    assert _fts_quote("NOT") == '"NOT"'
    assert _fts_quote('a"b') == '"a""b"'
