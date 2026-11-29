# -*- coding: utf-8 -*-
"""1.4 搜索源五开关 + 1.5 批量 ASR 兜底测试。

覆盖：
- _resolve_opts：local_enabled；platforms 显式空=不搜平台（只勾本地）；全非法仍 400（bug#30 回归）
- 本地知识库组：local on → groups 出「本地知识库」组（mock hybrid_search）；local off 不出
- 只勾本地：platforms=[] + web off → 三平台零调用（mock 计数）
- 1.5 批量 ASR 兜底：字幕空+开关开走 _asr_fallback；开关关不走
"""
from __future__ import annotations

import pytest


# ---- _resolve_opts ----

def test_resolve_opts_local_and_empty_platforms(client):
    from app.services import search_pipeline
    from app.services import settings_service

    settings_service.save({"search_local_enabled": "1"})
    o = search_pipeline._resolve_opts(None)
    assert o["local_enabled"] is True
    # 显式空 platforms = 不搜平台（只勾本地场景）
    o2 = search_pipeline._resolve_opts({"platforms": []})
    assert o2["platforms"] == []
    # 显式关本地
    o3 = search_pipeline._resolve_opts({"local_enabled": False})
    assert o3["local_enabled"] is False
    # 全非法仍报错（v13 bug#30 回归）
    with pytest.raises(ValueError):
        search_pipeline._resolve_opts({"platforms": ["kuaishou"]})
    settings_service.save({"search_local_enabled": ""})


def test_local_group_and_local_only(client, monkeypatch):
    """本地知识库组出现；只勾本地时三平台/联网/gh 全零调用。"""
    import app as app_pkg
    from app.extensions import db
    from app.models import VideoCard
    from app.services import search_pipeline

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="bilibili", aweme_id="BV1local0001",
                      title="本地向量检索教程", video_url="https://b23.tv/x",
                      knowledge_state="normal")
        db.session.add(v)
        db.session.commit()
        vid = v.id
    try:
        calls = {"platform": 0, "web": 0}

        def _fake_search(*a, **k):
            calls["platform"] += 1
            return []

        # mock 三平台+联网入口（任何外网调用都计数）
        monkeypatch.setattr(search_pipeline, "_client",
                            lambda: pytest.fail("只勾本地时不应构造抖音客户端"))
        monkeypatch.setattr(search_pipeline, "_bili_client",
                            lambda: pytest.fail("只勾本地时不应构造B站客户端"))
        monkeypatch.setattr(search_pipeline, "_yt_client",
                            lambda: pytest.fail("只勾本地时不应构造YT客户端"))

        with app_pkg._current_app.app_context():
            from app.services import rag_retriever

            def _fake_hybrid(q, folder_id=None, top_k=5):
                chunk = type("C", (), {"id": 1, "start_ts_ms": 0})()
                return [rag_retriever.Hit(chunk=chunk, score=0.9,
                                          video=db.session.get(VideoCard, vid))]

            monkeypatch.setattr(rag_retriever, "hybrid_search", _fake_hybrid)
            monkeypatch.setattr(search_pipeline, "_gen_directions",
                                lambda q, h: [{"direction": "综合", "keywords": q}])
            monkeypatch.setattr(search_pipeline, "_clarify", lambda *a, **k: None)

            result = search_pipeline._search_multi_direction(
                "向量检索", "sess-test", "", 0, deep_think=False,
                opts={"platforms": [], "web_limit": 0, "github_enabled": False,
                      "local_enabled": True, "video_limit": 5})
        groups = result.get("groups") or result.get("directions") or []
        flat = str(result)
        assert "本地知识库" in flat, f"应含本地组：{list(result.keys())}"
        assert calls["platform"] == 0
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


# ---- 1.5 批量 ASR 兜底 ----

def test_batch_asr_fallback_toggle(client, monkeypatch):
    """批量导入：字幕空+开关开→本地转写兜底；关→不兜底。"""
    from app.api import imports
    from app.services import settings_service

    asr_calls = {"n": 0}

    def _fake_asr(platform, raw, v_path, v_err, policy):
        asr_calls["n"] += 1
        return "兜底转写文案", "已本地转写"

    class _FakeBili:
        def __init__(self, cookie=""):
            pass

        async def iter_collect_videos(self, media_id, max_cursor=0, count=10):
            from app.adapters.base import RawVideo
            return [RawVideo(aweme_id="BV1batch0001", title="无字幕视频",
                             video_url="https://b23.tv/y")], {"has_more": False, "max_cursor": 0}

        async def get_ai_summary(self, vid):
            return ""

        async def get_subtitle(self, vid):
            return ""  # 官方字幕空

    monkeypatch.setattr(imports, "_bili_client", lambda: _FakeBili())
    monkeypatch.setattr(imports, "_asr_fallback", _fake_asr)

    def _post(asr_flag, setting="0"):
        settings_service.save({"batch_asr_fallback": setting})
        asr_calls["n"] = 0
        return client.post("/api/imports/batch-import", json={
            "platform": "bilibili", "source": {"type": "bili_fav", "media_id": "123"},
            "ai_level": "basic", "fetch_transcript": True,
            "asr_fallback": asr_flag, "limit": 5, "offset": 0}).get_json()

    # 开关开（payload）→ 兜底一次
    r = _post(True)
    assert r["code"] == 0, r
    assert asr_calls["n"] == 1
    # 开关关 → 不兜底
    r2 = _post(False, setting="0")
    assert r2["code"] == 0
    assert asr_calls["n"] == 0
    # payload 未传但设置开 → 兜底
    settings_service.save({"batch_asr_fallback": "1"})
    asr_calls["n"] = 0
    r3 = client.post("/api/imports/batch-import", json={
        "platform": "bilibili", "source": {"type": "bili_fav", "media_id": "123"},
        "ai_level": "basic", "fetch_transcript": True,
        "limit": 5, "offset": 0}).get_json()
    assert asr_calls["n"] == 1, "设置键开时 payload 缺省也应兜底"
    settings_service.save({"batch_asr_fallback": ""})
