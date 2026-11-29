# -*- coding: utf-8 -*-
"""第一轮 A 组回归：修复6 抖音官方 AI 总结 0token + D9 文案链路契约。

覆盖：
- mapper.parse_detail 多候选路径取数（aigc_summary/extra_info/aigc_info 等，
  含 dict 形态子键）——对照 f2 源码与抖音接口字段变化
- 取不到时 content_chain 明示 empty+原因（不静默、不拿空当成功）
- 浏览器通道 _raw_from_browser_detail 不再丢弃 AI 总结/字幕字段
- D9：GET /api/videos/<id> 返回 content_chain{platform_summary, subtitles, asr, reason}
真实样本（官方总结均空，测试夹具）：7689864800491157864 / 7693194211059871461 / 7693807213714288970
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db
from app.models import VideoCard

# 真实样本视频 ID（官方 AI 总结实测为空的三条）
_EMPTY_SUMMARY_IDS = ("7689864800491157864", "7693194211059871461", "7693807213714288970")


# ---- mapper 取数与解析 ----


def test_mapper_reads_aigc_summary_legacy_key():
    """修复6：老键 aigc_summary（str）仍取。"""
    from app.adapters.douyin.mapper import parse_detail

    raw = parse_detail({"aweme_id": _EMPTY_SUMMARY_IDS[0], "aigc_summary": "这是官方总结"})
    assert raw.platform_ai_summary == "这是官方总结"
    chain = raw.extra["content_chain"]
    assert chain["platform_summary"] == "ok"
    assert chain["reason"] == ""


def test_mapper_reads_new_field_variants():
    """修复6：接口字段变化后的新形态（extra_info/aigc_info/dict 子键）全收敛。"""
    from app.adapters.douyin.mapper import parse_detail

    cases = [
        {"aweme_id": "1", "extra_info": {"aigc_summary": "总结A"}},
        {"aweme_id": "2", "aigc_info": {"summary": "总结B"}},
        {"aweme_id": "3", "aigc_info": {"text": "总结C"}},
        {"aweme_id": "4", "aigc_summary": {"text": "总结D"}},  # dict 形态子键
        {"aweme_id": "5", "ai_summary_v2": "总结E"},
    ]
    expect = ["总结A", "总结B", "总结C", "总结D", "总结E"]
    for item, want in zip(cases, expect):
        raw = parse_detail(item)
        assert raw.platform_ai_summary == want, f"{item} 应取到 {want}"
        assert raw.extra["content_chain"]["platform_summary"] == "ok"


def test_mapper_empty_summary_marks_chain_not_silent():
    """修复6：总结取空 → content_chain 记 empty + 降级原因（不静默当成功）。"""
    from app.adapters.douyin.mapper import parse_detail

    raw = parse_detail({"aweme_id": _EMPTY_SUMMARY_IDS[1], "desc": "视频文案"})
    assert raw.platform_ai_summary == ""
    chain = raw.extra["content_chain"]
    assert chain["platform_summary"] == "empty"
    assert "降级" in chain["reason"] and chain["reason"], "必须明示降级原因"


def test_mapper_caption_variants():
    """修复6：字幕候选键（caption_info 两级 + caption_infos 数组 + text 键）。"""
    from app.adapters.douyin.mapper import parse_detail

    assert parse_detail(
        {"aweme_id": "1", "caption_info": {"caption": "字幕1"}}
    ).subtitle_text == "字幕1"
    assert parse_detail(
        {"aweme_id": "2", "video": {"caption_info": {"text": "字幕2"}}}
    ).subtitle_text == "字幕2"
    assert parse_detail(
        {"aweme_id": "3", "caption_infos": [{"caption_text": "字幕3"}]}
    ).subtitle_text == "字幕3"


def test_browser_detail_parses_ai_summary_too():
    """修复6：浏览器通道复用 mapper 解析——不再丢弃 AI 总结/字幕（0token 失效根因之一）。"""
    from app.adapters.douyin.browser_client import _raw_from_browser_detail

    detail = {
        "aweme_id": _EMPTY_SUMMARY_IDS[2],
        "desc": "标题",
        "aigc_summary": "浏览器拦截到的官方总结",
        "caption_info": {"caption": "浏览器字幕"},
    }
    raw = _raw_from_browser_detail(detail, _EMPTY_SUMMARY_IDS[2])
    assert raw.platform_ai_summary == "浏览器拦截到的官方总结"
    assert raw.subtitle_text == "浏览器字幕"
    assert raw.extra.get("via") == "browser"
    assert raw.extra["content_chain"]["platform_summary"] == "ok"


# ---- 链路标记（imports._mark_chain）与 D9 契约 ----


def test_mark_chain_records_stage_status_and_reason():
    from app.adapters.base import RawVideo
    from app.api.imports import _mark_chain

    raw = RawVideo(aweme_id="1")
    _mark_chain(raw, "platform_summary", "empty", reason="平台未返回 AI 总结")
    _mark_chain(raw, "subtitles", "ok")
    _mark_chain(raw, "asr", "failed", reason="本地转写未产出文案")
    chain = raw.extra["content_chain"]
    assert chain["platform_summary"] == "empty"
    assert chain["subtitles"] == "ok"
    assert chain["asr"] == "failed"
    # 多级原因拼接保留：第一环降级原因不被后级覆盖丢失
    assert "平台未返回 AI 总结" in chain["reason"]
    assert "本地转写未产出文案" in chain["reason"]


def test_d9_content_chain_recorded_wins(client):
    """D9：详情接口 content_chain 优先用采集时记录（契约四值+原因）。"""
    from app.api.videos import _content_chain

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="cc1", title="t",
                      ai_extra='{"content_chain": {"platform_summary": "empty",'
                               ' "subtitles": "skipped", "asr": "ok",'
                               ' "reason": "抖音无公开字幕接口，直接走本地转写"}}')
        db.session.add(v)
        db.session.commit()
        chain = _content_chain(v, v.extra_dict)
        # v1.6.1 报告#29：详情契约升级为逐级对象 {status, reason}（前端兼容两种形态）
        assert chain["platform_summary"]["status"] == "empty"
        assert chain["subtitles"]["status"] == "skipped"
        assert chain["asr"]["status"] == "ok"
        assert "本地转写" in chain["reason"]
        db.session.delete(v)
        db.session.commit()


def test_d9_content_chain_inferred_for_legacy_rows(client):
    """D9：旧数据无记录按字段推断（有总结 ok / 仅转写文本 asr=ok / 全空给原因）。"""
    from app.api.videos import _content_chain

    with app_pkg._current_app.app_context():
        v1 = VideoCard(user_id=1, platform="douyin", aweme_id="cc2", title="t",
                       platform_ai_summary="有总结", subtitle_text="有转写")
        v2 = VideoCard(user_id=1, platform="douyin", aweme_id="cc3", title="t")
        db.session.add_all([v1, v2])
        db.session.commit()
        c1 = _content_chain(v1, v1.extra_dict)
        assert c1["platform_summary"]["status"] == "ok"
        assert c1["subtitles"]["status"] == "ok" and c1["asr"]["status"] == "ok"
        c2 = _content_chain(v2, v2.extra_dict)
        assert c2["platform_summary"]["status"] == "empty"
        assert c2["subtitles"]["status"] == "empty" and c2["asr"]["status"] == "empty"
        assert c2["reason"], "全空必须给降级/失败原因"
        db.session.delete(v1)
        db.session.delete(v2)
        db.session.commit()


def test_d9_detail_endpoint_returns_content_chain(client):
    """D9 端到端：GET /api/videos/<id> 详情带 content_chain 字段（D 组渲染契约）。"""
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id="cc4", title="t",
                      subtitle_text="转写文本")
        db.session.add(v)
        db.session.commit()
        vid = v.id
    try:
        r = client.get(f"/api/videos/{vid}").get_json()
        assert r["code"] == 0
        chain = r["data"]["content_chain"]
        assert set(chain) == {"platform_summary", "subtitles", "asr", "reason"}
        assert chain["platform_summary"]["status"] == "empty"
        assert chain["asr"]["status"] == "ok"
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


def test_bili_import_marks_empty_summary_not_silent(client, monkeypatch):
    """修复6 端到端：B站 AI 总结取空 → 落库 content_chain=empty+原因（不静默）。"""
    from app.adapters.base import RawVideo
    from app.api import imports as imports_mod

    class _FakeBili:
        def __init__(self, cookie=""):
            pass

        def validate_cookie(self):
            return True

        async def get_video_detail(self, url):
            return RawVideo(aweme_id="BV1xx411c7mD", title="样例视频",
                            video_url="https://www.bilibili.com/video/BV1xx411c7mD")

        async def get_ai_summary(self, vid):
            return ""  # 官方总结为空（0token 失效样本同款）

        async def get_subtitle_segments(self, vid):
            return []

    monkeypatch.setattr(imports_mod, "BilibiliClient", _FakeBili)
    monkeypatch.setattr(imports_mod, "_asr_fallback",
                        lambda *a, **k: ("", "官方字幕不可用，本地转写未产出文案"))
    try:
        r = client.post("/api/imports/single", json={
            "url": "https://www.bilibili.com/video/BV1xx411c7mD",
            "fetch_transcript": True,
        }).get_json()
        assert r["code"] == 0, r
        with app_pkg._current_app.app_context():
            v = VideoCard.query.filter_by(platform="bilibili", aweme_id="BV1xx411c7mD").first()
            assert v is not None
            chain = v.extra_dict.get("content_chain") or {}
            assert chain.get("platform_summary") == "empty", "总结取空必须明示"
            assert "降级" in chain.get("reason", "")
            assert chain.get("subtitles") == "empty"
            assert chain.get("asr") == "failed"
    finally:
        with app_pkg._current_app.app_context():
            v = VideoCard.query.filter_by(platform="bilibili", aweme_id="BV1xx411c7mD").first()
            if v is not None:
                db.session.delete(v)
                db.session.commit()
