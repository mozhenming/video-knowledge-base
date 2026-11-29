# -*- coding: utf-8 -*-
"""v1.6.3 批次二特性回归钉子。

覆盖：
- ASR 三态（asr_mode local/cloud/off）+ 当前应用模型名（active_model）
- ŠŠ 口令人话引导（App 专属分享文本给可行动文案，不再报「无法识别的链接平台」）
- /article/ 图文链接识别（imports 白名单 + douyin_collector 提取 aweme_id）
- LLM 保存顺带建 profile 兜底（ensure_profile_from_current）
- 搜索本地身份证源开关（search_card_enabled 契约 + 请求透传）
- 学习难度自适应反馈调档（_adjust_difficulty_by_feedback）
- 向导 status 亮徽标（auto_models 非空=本地模型已生效）
"""
from __future__ import annotations

import json

import pytest


# ---- ASR 三态 ----

def test_asr_status_has_mode_and_active_model(client, monkeypatch):
    from app.services import asr

    monkeypatch.setattr(asr, "is_sensevoice_ready", lambda: True)
    monkeypatch.setattr(asr, "is_whisper_ready", lambda: False)
    st = asr.status()
    assert st["asr_mode"] == "local"
    assert st["active_model"]  # 未指名模型时按就位引擎给默认名
    assert "active_model" in st and "asr_mode" in st


def test_asr_status_off_when_nothing_ready(client, monkeypatch):
    from app.services import asr

    monkeypatch.setattr(asr, "is_sensevoice_ready", lambda: False)
    monkeypatch.setattr(asr, "is_whisper_ready", lambda: False)
    st = asr.status()
    assert st["asr_mode"] == "off"
    assert st["active_model"] == ""
    assert "不转写" in st["hint"]


def test_asr_active_model_name_whisper_size(client, monkeypatch):
    from app.services import asr

    monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "faster-whisper-small" if k == "asr_model_path" else "")
    assert asr.active_model_name() == "faster-whisper-small"


# ---- ŠŠ 口令人话引导 ----

def test_ss_passcode_detected(client):
    from app.services.douyin_collector import is_ss_passcode

    text = "【黄仁勋辞职】长按复制打开抖音，即可阅读文章 ŠŠ3vlSXHkwlCnb9ŠŠ"
    assert is_ss_passcode(text) is True
    # 带正常链接的文本不是纯 ŠŠ 口令
    assert is_ss_passcode("看这个 https://v.douyin.com/abcDEF/ 很赞 ŠŠxŠŠ") is False


def test_ss_share_text_guides_human_message(client):
    """ŠŠ 分享文本入库 → 1002 + 人话引导（复制链接/网页版搜索两条路）。"""
    body = {
        "url": "【黄仁勋辞职】长按复制打开抖音，即可阅读文章 ŠŠ3vlSXHkwlCnb9ŠŠ",
        "ai_level": "basic",
    }
    resp = client.post("/api/imports/single", json=body)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["code"] == 1002
    msg = data.get("msg") or ""
    assert "ŠŠ 口令" in msg and "复制链接" in msg
    assert "article" in msg  # 给出 /article/ 链接形态指引


# ---- /article/ 图文识别 ----

def test_douyin_article_url_classified_as_video(client):
    from app.api.imports import _classify_douyin_target

    kind, rid = _classify_douyin_target("https://www.douyin.com/article/7707660683738959104")
    assert kind == "video"
    assert rid == "7707660683738959104"


def test_douyin_collector_extracts_article_id(client):
    from app.services.douyin_collector import extract_aweme_id

    assert extract_aweme_id("https://www.douyin.com/article/7707660683738959104") == "7707660683738959104"


# ---- LLM profile 兜底 ----

def test_ensure_profile_from_current_creates(client):
    from app.services import settings_service

    settings_service.save({"llm_base_url": "https://api.test.example/v1",
                           "llm_model": "test-model-x",
                           "llm_api_key": "sk-test-abc"})
    made = settings_service.ensure_profile_from_current()
    assert made == "test-model-x"
    names = [p["name"] for p in settings_service.list_profiles()]
    assert "test-model-x" in names


def test_ensure_profile_no_overwrite_existing(client):
    from app.services import settings_service

    settings_service.save({"llm_base_url": "https://api.test.example/v1", "llm_model": "dup-model"})
    settings_service.save_profile("dup-model", "https://manual.example/v1", "sk-manual", "dup-model")
    made = settings_service.ensure_profile_from_current()
    assert made == ""  # 同名已存在=手动管理过，不覆盖
    p = next(x for x in settings_service.list_profiles() if x["name"] == "dup-model")
    assert p["base_url"] == "https://manual.example/v1"


# ---- 搜索本地身份证源 ----

def test_search_opts_accept_card_enabled(client):
    from app.services.search_pipeline import _resolve_opts

    o = _resolve_opts({"card_enabled": False, "local_enabled": True})
    assert o["card_enabled"] is False and o["local_enabled"] is True
    d = _resolve_opts(None)
    assert d["card_enabled"] is True  # 默认开


def test_search_start_passes_card_toggle(client, monkeypatch):
    """请求体 card_enabled 透传到 pipeline（False 时不产生本地身份证组）。"""
    captured: dict = {}

    def _fake_start(query, deep_think=None, opts=None):
        captured["opts"] = opts
        return {"session_id": "s", "groups": [], "notices": []}

    from app.api import search as search_api

    monkeypatch.setattr(search_api.search_pipeline, "start", _fake_start)
    resp = client.post("/api/search/start", json={"query": "测试", "card_enabled": False})
    assert resp.status_code == 200
    assert captured["opts"] and captured["opts"].get("card_enabled") is False


# ---- 学习难度自适应 ----

def test_difficulty_feedback_downgrades():
    from app.services.study_chat import _adjust_difficulty_by_feedback

    d, note = _adjust_difficulty_by_feedback("太难了听不懂", "intermediate")
    assert d == "beginner" and note
    d2, _ = _adjust_difficulty_by_feedback("讲得太简单了", "beginner")
    assert d2 == "intermediate"
    # 边界：beginner 再降仍是 beginner（不崩）
    d3, note3 = _adjust_difficulty_by_feedback("太难了", "beginner")
    assert d3 == "beginner" and note3 == ""  # 已到底不重复提示


# ---- 向导徽标 ----

def test_wizard_status_auto_models_badge(client, monkeypatch):
    from app.services import model_scan

    monkeypatch.setattr(model_scan, "current_embedding_target",
                        lambda: {"kind": "local", "name": "harrier-oss-v1-270m",
                                 "dims": 640, "path": "x"})
    resp = client.get("/api/wizard/status")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert "harrier-oss-v1-270m" in (data.get("auto_models") or "")


# ---- 图文 vision 链路（服务层降级路径） ----

def test_analyze_gallery_images_no_urls():
    from app.services.douyin_collector import analyze_gallery_images

    summary, err, paths = analyze_gallery_images([], title="t", desc="d")
    assert summary == "" and "无图片" in err and paths == []


def test_transcribe_by_aweme_id_no_detail(monkeypatch):
    """detail 拿不到时降级说明不抛异常（整夹转写绝不阻断采集）。"""
    from app.services import douyin_collector as dc

    monkeypatch.setattr(dc, "_resolve_detail", lambda aid, cookie: {})
    text, note = dc.transcribe_by_aweme_id("123456", "")
    assert text == "" and note
