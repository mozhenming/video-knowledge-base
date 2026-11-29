# -*- coding: utf-8 -*-
"""v1.8.0 三档链路修复测试钉子（第一批：审计②③④⑤）。

覆盖：
- 审计③：retranscribe_video 对 excluded 条目保持原状态（不建向量不改 kb_status+note 提示）
- 审计②：upsert 文案覆盖链 excluded 不调度向量化（enrich_rescheduled 语义并存）
- 审计④：重采 enriched 对旧条目补排 pending（enrich_rescheduled=True）
- 审计⑤：_schedule_enrich_batch 存在且 _upsert_many enriched 档触发调度
- _purge_vectors 清块清向量
"""
from __future__ import annotations

from types import SimpleNamespace


def _mk_video(db, platform="douyin", aweme_id="v180t1", kb_status="excluded",
              enrich_status="none", subtitle="原始文案内容"):
    from app.models import VideoCard

    v = VideoCard(user_id=1, platform=platform, aweme_id=aweme_id, title="v1.8.0 钉子",
                  subtitle_text=subtitle, enrich_status=enrich_status, kb_status=kb_status,
                  is_demo=0)
    db.session.add(v)
    db.session.commit()
    return v


def test_retranscribe_keeps_excluded_state(client, monkeypatch):
    """审计③：excluded 条目重转写——kb_status 保持 excluded、不建向量、note 附提示。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180r1", kb_status="excluded")

    monkeypatch.setattr(video_service, "_transcribe_for_card",
                        lambda card, **_: ("重新转写的新文案" * 5, "云 ASR 转写成功"))
    monkeypatch.setattr(video_service, "_schedule_md_export", lambda vid: None)
    monkeypatch.setattr(video_service, "_schedule_vectorize",
                        lambda vid: (_ for _ in ()).throw(RuntimeError("excluded 不应调度向量化")))

    res = video_service.retranscribe_video(v.id, re_enrich=False)
    card = db.session.get(VideoCard, v.id)
    assert res["ok"] is True
    assert card.kb_status == "excluded"  # 状态不被改写
    assert card.subtitle_text.startswith("重新转写的新文案")
    assert "未入知识库" in res["note"]
    assert len(card.chunks) == 0  # 不建向量


def test_retranscribe_included_still_vectorizes(client, monkeypatch):
    """included 条目重转写行为不变（回填+调度向量化）。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180r2", kb_status="included")
    calls = {"vec": 0}
    monkeypatch.setattr(video_service, "_transcribe_for_card",
                        lambda card, **_: ("included 新文案", ""))
    monkeypatch.setattr(video_service, "_schedule_md_export", lambda vid: None)
    monkeypatch.setattr(video_service, "_schedule_vectorize", lambda vid: calls.__setitem__("vec", calls["vec"] + 1))

    res = video_service.retranscribe_video(v.id, re_enrich=False)
    assert res["ok"] is True
    assert calls["vec"] == 1
    assert db.session.get(VideoCard, v.id).kb_status == "included"


def test_upsert_overwrite_excluded_no_vectorize(client):
    """审计②：excluded 条目单条重采覆盖文案——不调度向量化且清残留向量。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180o1", kb_status="excluded", subtitle="旧文案")
    raw = SimpleNamespace(
        aweme_id=v.aweme_id, title=v.title, desc_text="", author_nickname="", sec_uid="",
        video_url="", cover_remote_url="", platform_ai_summary=None,
        subtitle_text="重采覆盖的新文案", subtitle_segments=[], digg_count=1, collect_count=0,
        comment_count=0, play_count=0, share_count=0, duration_ms=1000, publish_time=None,
        extra={},
    )
    res = video_service.upsert_from_raw(raw, 1, None, collects_name="", collects_id="",
                                        ai_level="basic", platform="douyin",
                                        overwrite_subtitle=True)
    card = db.session.get(VideoCard, v.id)
    assert res["created"] is False
    assert card.subtitle_text.startswith("重采覆盖的新文案")
    assert card.kb_status == "excluded"
    assert len(card.chunks) == 0  # 不被静默建向量


def test_upsert_rescheduled_enrich_for_basic(client):
    """审计④：basic 旧条目重采选 enriched——enrich_status 补排 pending。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180e1", kb_status="excluded", enrich_status="none")
    raw = SimpleNamespace(
        aweme_id=v.aweme_id, title=v.title, desc_text="", author_nickname="", sec_uid="",
        video_url="", cover_remote_url="", platform_ai_summary=None,
        subtitle_text=None, subtitle_segments=[], digg_count=1, collect_count=0,
        comment_count=0, play_count=0, share_count=0, duration_ms=1000, publish_time=None,
        extra={},
    )
    res = video_service.upsert_from_raw(raw, 1, None, collects_name="", collects_id="",
                                        ai_level="enriched", platform="douyin")
    card = db.session.get(VideoCard, v.id)
    assert res["enrich_rescheduled"] is True
    assert card.enrich_status == "pending"


def test_upsert_done_not_rescheduled(client):
    """已 done 的条目重采不重复排 AI（避免无谓 token）。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180e2", enrich_status="done")
    raw = SimpleNamespace(
        aweme_id=v.aweme_id, title=v.title, desc_text="", author_nickname="", sec_uid="",
        video_url="", cover_remote_url="", platform_ai_summary=None,
        subtitle_text=None, subtitle_segments=[], digg_count=1, collect_count=0,
        comment_count=0, play_count=0, share_count=0, duration_ms=1000, publish_time=None,
        extra={},
    )
    res = video_service.upsert_from_raw(raw, 1, None, collects_name="", collects_id="",
                                        ai_level="enriched", platform="douyin")
    assert res["enrich_rescheduled"] is False
    assert db.session.get(VideoCard, v.id).enrich_status == "done"


def test_purge_vectors_clears_chunks(client):
    """_purge_vectors 清片段与向量（审计②共用语义）。"""
    from app.extensions import db
    from app.models import KnowledgeChunk, VideoCard
    from app.services import video_service

    v = _mk_video(db, aweme_id="v180p1", kb_status="included")
    db.session.add(KnowledgeChunk(video_id=v.id, content="块内容", source_type="subtitle"))
    db.session.commit()
    assert len(v.chunks) == 1
    video_service._purge_vectors(v.id)
    assert len(db.session.get(VideoCard, v.id).chunks) == 0


def test_schedule_enrich_batch_wired(client, monkeypatch):
    """审计⑤：_schedule_enrich_batch 存在且 _upsert_many enriched 档触发（mock 计数）。"""
    from types import SimpleNamespace as NS
    from app.api import imports as imp

    assert hasattr(imp, "_schedule_enrich_batch")
    calls = {"n": 0}
    monkeypatch.setattr(imp, "_schedule_enrich_batch", lambda: calls.__setitem__("n", calls["n"] + 1))
    monkeypatch.setattr(imp, "current_user", NS(id=1))
    raw = SimpleNamespace(
        aweme_id="v180s1", title="t", desc_text="", author_nickname="", sec_uid="",
        video_url="", cover_remote_url="", platform_ai_summary=None,
        subtitle_text=None, subtitle_segments=[], digg_count=1, collect_count=0,
        comment_count=0, play_count=0, share_count=0, duration_ms=1000, publish_time=None,
        extra={},
    )
    with client.application.test_request_context():
        imp._upsert_many([raw], None, "测试", "", "enriched", "douyin")
        assert calls["n"] == 1
        imp._upsert_many([raw], None, "测试", "", "basic", "douyin")
        assert calls["n"] == 1  # basic 档不调度
