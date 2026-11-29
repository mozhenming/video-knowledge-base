# -*- coding: utf-8 -*-
"""2.5 章节大纲 + 2.7 定时增量采集测试。

覆盖：
- chapters_for：LLM 产出落 ai_extra；缓存复用（不重调）；太短/无 LLM 明确报错
- POST /videos/<id>/chapters 端点
- auto_collect.tick：开关关/未到点零执行；到点对 targets 逐个增量（mock 批量导入）
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def _mk_video(sub_len=500) -> int:
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="7500000000000090001",
                      title="章节测试", video_url="https://x/1",
                      subtitle_text="转写内容。" * (sub_len // 5))
        db.session.add(v)
        db.session.commit()
        return v.id


def _clean(vid):
    with app_pkg._current_app.app_context():
        db.session.delete(db.session.get(VideoCard, vid))
        db.session.commit()


def test_chapters_for_flow(client, monkeypatch):
    """LLM 章节产出落 ai_extra；缓存命中不重调 LLM。"""
    from app.services import ai_enrich, llm_client

    vid = _mk_video()
    llm_calls = {"n": 0}

    def _fake_chat_json(messages):
        llm_calls["n"] += 1
        return {"chapters": [{"percent": 0, "title": "开场", "summary": "引入"},
                             {"percent": "50", "title": "正题", "summary": "核心"}],
                "quotes": ["金句一"]}

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat_json", _fake_chat_json)
    try:
        r = ai_enrich.chapters_for(vid)
        assert len(r["chapters"]) == 2
        assert r["chapters"][1]["percent"] == 50  # 字符串数字被规整
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            assert v.extra_dict.get("chapters")
        # 缓存命中：不重调
        ai_enrich.chapters_for(vid)
        assert llm_calls["n"] == 1
        # force 重生成
        ai_enrich.chapters_for(vid, force=True)
        assert llm_calls["n"] == 2
    finally:
        _clean(vid)


def test_chapters_validation(client, monkeypatch):
    """转写太短 / 未配置 LLM → ValueError 明确提示。"""
    from app.services import ai_enrich, llm_client

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="7500000000000090002",
                      title="短文", video_url="https://x/2", subtitle_text="太短")
        db.session.add(v)
        db.session.commit()
        vid = v.id
    try:
        monkeypatch.setattr(llm_client, "is_configured", lambda: False)
        import pytest

        with pytest.raises(ValueError, match="太短"):
            ai_enrich.chapters_for(vid)
        with app_pkg._current_app.app_context():
            db.session.get(VideoCard, vid).subtitle_text = "转写内容。" * 100
            db.session.commit()
        with pytest.raises(ValueError, match="未配置"):
            ai_enrich.chapters_for(vid)
        # 端点层：ValueError 转友好 fail
        r = client.post(f"/api/videos/{vid}/chapters").get_json()
        assert r["code"] != 0 and "未配置" in r["msg"]
    finally:
        _clean(vid)


def test_auto_collect_tick(client, monkeypatch):
    """开关关/未到点零执行；到点对 targets 逐个增量并记录时间。"""
    from app.services import auto_collect, settings_service

    ran = {"targets": []}

    def _fake_one(media_id):
        ran["targets"].append(media_id)

    monkeypatch.setattr(auto_collect, "_incremental_one", _fake_one)
    try:
        # 开关关
        settings_service.save({"collect_auto_enabled": "0",
                               "collect_auto_targets": "111,222",
                               "collect_auto_last": ""})
        auto_collect.tick()
        assert ran["targets"] == []
        # 开 + 到点（last 为空=从未跑过）
        settings_service.save({"collect_auto_enabled": "1", "collect_auto_hours": "24"})
        auto_collect.tick()
        assert ran["targets"] == ["111", "222"]
        # 刚跑过 → 未到点不再执行
        ran["targets"].clear()
        auto_collect.tick()
        assert ran["targets"] == []
        # 推远 last → 再次到点
        old = (datetime.now() - timedelta(hours=25)).isoformat(timespec="seconds")
        settings_service.save({"collect_auto_last": old})
        auto_collect.tick()
        assert ran["targets"] == ["111", "222"]
    finally:
        settings_service.save({"collect_auto_enabled": "0", "collect_auto_targets": "",
                               "collect_auto_last": ""})
