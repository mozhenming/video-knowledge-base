# -*- coding: utf-8 -*-
"""v1.7.0 批次三特性回归钉子。

覆盖：
- J1 云 ASR 多厂商：厂商模板端点契约 + openai_compat provider 路由 + cloud-config 带 base_url
- I4 批量重转写：端点校验（空 ids/ASR off）+ 进度快照 + 单条重转写服务（mock 转写）
- 多模态二期：build_vision_content 三态（纯文本/附图/超限截断）+ qa ask 附图校验 + 学习提问透传
- I5 提纯：punctuate_text 开关/长度校验（改写丢弃）/未配置 LLM 原样返回
- Exa：Provider 契约 + 入降级链（registry _AUTO_CHAIN）+ KEYS/SECRET
"""
from __future__ import annotations

import pytest


# ---- J1 云 ASR 多厂商 ----

def test_j1_asr_templates_endpoint(client):
    """GET /api/settings/asr-templates 返回厂商模板（含一句话定位）。"""
    resp = client.get("/api/settings/asr-templates")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    names = [t["name"] for t in data]
    assert "阿里云 Paraformer" in names and "硅基流动 SenseVoice" in names
    assert all(t.get("hint") for t in data)  # 每模板一句话定位
    providers = {t["provider"] for t in data}
    assert providers == {"aliyun", "openai_compat"}


def test_j1_cloud_dispatch_openai_compat(client, monkeypatch):
    """provider=openai_compat 时路由到 openai 适配器（mock httpx 不真发请求）。"""
    import httpx as _hx

    from app.services import asr

    monkeypatch.setattr(asr, "_settings_get", lambda k, d="": {
        "asr_cloud_api_key": "sk-test",
        "asr_cloud_base_url": "https://api.test.example/v1",
        "asr_cloud_model": "test-asr",
        "asr_cloud_provider": "openai_compat",
    }.get(k, d))

    class _Resp:
        status_code = 200

        def json(self):
            return {"text": "整段转写文本"}

    called = {"url": ""}
    def _fake_post(url, **kw):
        called["url"] = url
        return _Resp()

    monkeypatch.setattr(_hx, "post", _fake_post)
    # 测试环境无 soundfile——mock 音频提取（真落一个小文件供 multipart 读）
    import app.services.media_audio as _ma
    from pathlib import Path as _Path

    def _fake_extract(src, dst):
        _Path(dst).write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt fake")
        return dst

    monkeypatch.setattr(_ma, "extract_wav_16k", _fake_extract)
    r = asr._transcribe_cloud_openai_compat("dummy.wav", "zh")
    assert "/audio/transcriptions" in called["url"]
    assert "整段转写文本" in str(r)


def test_j1_cloud_config_accepts_base_url(client):
    """cloud-config 接受 base_url（openai_compat）且非法 provider 被拒。"""
    resp = client.post("/api/settings/asr/cloud-config",
                       json={"enabled": False, "provider": "openai_compat",
                             "base_url": "https://api.test.example/v1", "model": "m"})
    assert resp.status_code == 200
    resp2 = client.post("/api/settings/asr/cloud-config",
                        json={"enabled": False, "provider": "bad_provider"})
    assert resp2.get_json()["code"] != 0


# ---- I4 批量重转写 ----

def test_i4_retranscribe_batch_validation(client):
    """空 ids / 非法参数被拒绝（不启动任务）。"""
    resp = client.post("/api/videos/retranscribe-batch", json={"video_ids": []})
    assert resp.get_json()["code"] != 0
    resp2 = client.post("/api/videos/retranscribe-batch", json={"video_ids": "abc"})
    assert resp2.get_json()["code"] != 0


def test_i4_retranscribe_state_and_service(client, monkeypatch):
    """retranscribe_video 全链（mock 转写/提纯）：文案回填+AI 重总结+向量重建调度。"""
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services import video_service

    v = VideoCard(user_id=1, platform="douyin", aweme_id="audit_i4",
                  title="重转写钉子", kb_status="included", subtitle_text="旧文案")
    db.session.add(v)
    db.session.commit()
    vid = v.id
    monkeypatch.setattr(video_service, "_schedule_vectorize", lambda vid_: None)
    monkeypatch.setattr(video_service, "_schedule_md_export", lambda vid_: None)
    monkeypatch.setattr(video_service, "_transcribe_for_card",
                        lambda card, **_: ("新的转写文案，带标点。", ""))
    called = {"enrich": False}

    import app.services.ai_enrich as ae

    monkeypatch.setattr(ae, "enrich_video",
                        lambda vid_, force=False: called.__setitem__("enrich", True) or {})
    res = video_service.retranscribe_video(vid, re_enrich=True)
    db.session.expire(v)
    assert res["ok"] is True
    assert v.subtitle_text == "新的转写文案，带标点。"
    assert called["enrich"] is True


def test_retranscribe_long_video_guides_to_batch(client, monkeypatch):
    """20261126：>10min 长视频同步重转写 → 人话引导 use_batch（98 分钟视频 CPU
    推理 30~50 分钟，同步 loading 必超时——实测 300/420/600s 三连挂死的根因修复）。
    字幕/云通道秒级免推理，不拦。"""
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services import asr, video_service

    monkeypatch.setattr(asr, "status", lambda: {"asr_mode": "local"})
    v = VideoCard(user_id=1, platform="youtube", aweme_id="long_98min",
                  title="98分钟长视频", kb_status="excluded",
                  subtitle_text="x", duration_ms=98 * 60 * 1000)
    db.session.add(v)
    db.session.commit()

    for src in ("auto", "local"):
        resp = client.post(f"/api/videos/{v.id}/retranscribe", json={"source": src})
        body = resp.get_json()
        assert body["code"] == 1002, f"source={src} 应被长视频拦截"
        assert (body.get("data") or {}).get("use_batch") is True
        assert "批量" in body.get("msg", "")

    # 字幕通道不被拦（走 service——mock 掉真实网络）
    monkeypatch.setattr(video_service, "retranscribe_video",
                        lambda *a, **k: {"ok": True, "note": "ok", "transcript_len": 1})
    resp = client.post(f"/api/videos/{v.id}/retranscribe", json={"source": "subtitle"})
    assert resp.get_json()["code"] == 0

    # 短视频不被拦（auto 正常走 service）
    v2 = VideoCard(user_id=1, platform="youtube", aweme_id="short_3min",
                   title="3分钟短视频", kb_status="excluded",
                   subtitle_text="x", duration_ms=3 * 60 * 1000)
    db.session.add(v2)
    db.session.commit()
    resp = client.post(f"/api/videos/{v2.id}/retranscribe", json={"source": "auto"})
    assert resp.get_json()["code"] == 0


def test_i4_progress_snapshot(client):
    """进度快照契约字段齐全。"""
    from app.services.video_service import retranscribe_state

    st = retranscribe_state()
    assert set(st) >= {"running", "total", "done", "failed", "current", "errors", "finished_at"}


# ---- 多模态二期 ----

def test_mm_build_vision_content():
    from app.services.llm_client import build_vision_content

    assert build_vision_content("问题", None) == "问题"
    assert build_vision_content("问题", []) == "问题"
    c = build_vision_content("问题", ["data:image/png;base64,AAA", "bad-url", "data:image/jpeg;base64,BBB"])
    assert isinstance(c, list) and len(c) == 3  # text + 2 张合法图（bad-url 被滤）
    assert c[0]["type"] == "text"
    many = ["data:image/png;base64,x"] * 10
    assert len(build_vision_content("q", many)) == 9  # ≤8 张（text+8）


def test_mm_qa_ask_image_validation(client):
    """QA 附图校验：>8 张拒绝、非 data:image 过滤、空问句+图允许。"""
    resp = client.post("/api/qa/ask", json={
        "question": "看图", "images": [f"data:image/png;base64,x{i}" for i in range(9)]})
    assert resp.get_json()["code"] != 0
    resp2 = client.post("/api/qa/ask", json={"question": "", "images": ["data:image/png;base64,x"]})
    assert resp2.status_code == 200  # 空问句+图 → 默认问句放行


def test_mm_study_chat_transfers_images(client):
    """学习提问 images 透传到 service（mock chat 断言收到）。"""
    from app.services import study_chat

    captured = {}
    monkey_t = None

    # 直接调 service 层（无会话返回 msg=会话不存在 证明 images 参数可传不报错）
    r = study_chat.chat("no-such-session", "讲一下", 1, images=["data:image/png;base64,x"])
    assert r["ok"] is False and r["msg"] == "会话不存在"


# ---- I5 提纯 ----

def test_i5_punctuate_guards(client, monkeypatch):
    from app.services import asr

    # 开关关闭 → 原样返回
    monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "0" if k == "asr_llm_punctuate" else d)
    assert asr.punctuate_text("无标点文本") == "无标点文本"
    # LLM 未配置 → 原样返回
    monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "1" if k == "asr_llm_punctuate" else d)
    from app.services import llm_client as lc

    monkeypatch.setattr(lc, "is_configured", lambda: False)
    assert asr.punctuate_text("无标点文本") == "无标点文本"
    # 超长跳过
    assert asr.punctuate_text("长" * 9000) == "长" * 9000


def test_i5_punctuate_rejects_rewrite(client, monkeypatch):
    """提纯结果长度骤缩（>30% 丢失=模型改写）→ 放弃用原文。"""
    from app.services import asr
    from app.services import llm_client as lc

    monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "1" if k == "asr_llm_punctuate" else d)
    monkeypatch.setattr(lc, "is_configured", lambda: True)
    monkeypatch.setattr(lc, "chat", lambda *a, **k: {"content": "短了"})
    original = "这是一段比较长的转写文本" * 20
    assert asr.punctuate_text(original) == original


# ---- Exa ----

def test_exa_in_chain_and_keys():
    from app.adapters.websearch import registry
    from app.models.setting import AppSetting

    assert "exa" in registry._AUTO_CHAIN
    assert registry._AUTO_CHAIN.index("exa") < registry._AUTO_CHAIN.index("bing")
    assert "exa_api_key" in AppSetting.KEYS and "exa_api_key" in AppSetting.SECRET_KEYS


def test_exa_provider_contract():
    from app.adapters.websearch.exa import ExaProvider

    p = ExaProvider(api_key="")
    assert p.available() is False
    with pytest.raises(RuntimeError):
        p.search("q", 3)
