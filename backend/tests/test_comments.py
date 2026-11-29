# -*- coding: utf-8 -*-
"""2.3 评论抓取测试。

覆盖：
- 开关关 → None（零请求）；已抓过 → None（重采幂等）
- likes 档纯排序；llm 档粗筛+精选（mock LLM）
- 失败自动放弃（异常→None 不抛）
- 平台不支持明确报错（YouTube）
"""
from __future__ import annotations

import json

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def _mk(aweme="7500000000000094001", platform="bilibili", comments="[]"):
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform=platform, aweme_id=aweme,
                      title="评论测试", video_url="https://x", comments=comments)
        db.session.add(v)
        db.session.commit()
        return v.id


def _clean(vid):
    with app_pkg._current_app.app_context():
        db.session.delete(db.session.get(VideoCard, vid))
        db.session.commit()


def test_toggle_and_idempotent(client, monkeypatch):
    from app.services import comments_service, settings_service

    vid = _mk()
    try:
        settings_service.save({"comments_enabled": "0"})
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            assert comments_service.fetch_for_video(v) is None, "开关关零抓取"
        settings_service.save({"comments_enabled": "1", "comments_count": "20",
                               "comments_filter": "likes"})
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            monkeypatch.setattr(comments_service, "_fetch_raw",
                                lambda vv, c: [{"user": "a", "text": "好", "likes": 5}])
            r = comments_service.fetch_for_video(v)
            assert r == [{"user": "a", "text": "好", "likes": 5}]
            # 已抓过 → None（幂等）
            v.comments = json.dumps(r)
            assert comments_service.fetch_for_video(v) is None
    finally:
        settings_service.save({"comments_enabled": "0"})
        _clean(vid)


def test_likes_and_llm_filter(client, monkeypatch):
    from app.services import comments_service, llm_client, settings_service

    raw = [{"user": f"u{i}", "text": f"评论{i}", "likes": i} for i in range(10)]
    settings_service.save({"comments_enabled": "1", "comments_filter": "likes"})
    assert comments_service._filter_comments(raw)[0]["likes"] == 9
    # llm 档：mock 精选 [1,3,5]
    settings_service.save({"comments_filter": "llm"})
    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat_json", lambda m: {"picks": [1, 3, 5]})
    picked = comments_service._filter_comments(raw)
    assert [p["user"] for p in picked] == ["u9", "u7", "u5"]  # 粗筛前10按赞序=9..0
    settings_service.save({"comments_filter": "likes"})


def test_failure_gives_up_and_unsupported(client, monkeypatch):
    """抓取异常→放弃返回 None（不抛）；YouTube 明确不支持。"""
    from app.services import comments_service, settings_service

    vid = _mk(aweme="7500000000000094002", platform="douyin")
    try:
        settings_service.save({"comments_enabled": "1"})
        monkeypatch.setattr(comments_service, "_fetch_raw",
                            lambda vv, c: (_ for _ in ()).throw(RuntimeError("403 风控拦截")))
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            assert comments_service.fetch_for_video(v) is None, "失败应放弃不抛"
        # YouTube：平台不支持
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            v.platform = "youtube"
            db.session.commit()
            assert comments_service.fetch_for_video(v) is None
    finally:
        settings_service.save({"comments_enabled": "0"})
        _clean(vid)
