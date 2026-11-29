# -*- coding: utf-8 -*-
"""身份证「简略要素说明」合成优先级单测（任务三：brief_desc 必有非空）。

优先级：ai_summary > platform_ai_summary > 系统规则整理（主题句+关键词+文案前80字）。
"""


def _make(client, **kw):
    """建一条视频并返回 to_dict（含 brief_desc/brief_source）。"""
    from app.models.video import VideoCard
    from app.extensions import db

    defaults = dict(user_id=1, platform="douyin", aweme_id=f"t{kw.get('aweme_id', '0')}", title="标题")
    defaults.update(kw)
    v = VideoCard(**defaults)
    db.session.add(v)
    db.session.commit()
    return v


def test_brief_prefers_ai_summary(client):
    v = _make(client, aweme_id="b1", ai_summary="AI 摘要内容", platform_ai_summary="官方总结", ai_keywords='["k"]', desc_text="文案")
    assert v.brief_desc == "AI 摘要内容"
    assert v.brief_source == "ai"


def test_brief_falls_back_to_official(client):
    v = _make(client, aweme_id="b2", platform_ai_summary="官方总结内容", desc_text="文案")
    assert v.brief_desc == "官方总结内容"
    assert v.brief_source == "official"


def test_brief_system_fallback_nonempty(client):
    v = _make(client, aweme_id="b3", title="只有标题#话题标签", ai_keywords='["k1","k2","k3","k4"]', desc_text="文案前80字测试内容")
    assert v.brief_source == "system"
    assert v.brief_desc  # 非空
    assert "只有标题" in v.brief_desc  # 主题句（话题标签已剥）
    assert "k1" in v.brief_desc and "k4" not in v.brief_desc  # 前3关键词


def test_brief_never_empty_even_blank(client):
    v = _make(client, aweme_id="b4", title="", desc_text="")
    assert v.brief_desc  # 极端全空也有引导文案
    assert v.brief_source == "system"


def test_to_dict_contains_brief_fields(client):
    v = _make(client, aweme_id="b5", ai_summary="AI 版")
    d = v.to_dict()
    assert d["brief_desc"] == "AI 版"
    assert d["brief_source"] == "ai"
