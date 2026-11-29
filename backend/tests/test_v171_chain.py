# -*- coding: utf-8 -*-
"""v1.7.1 转写引擎顺序（asr_engine_chain）测试钉子。

覆盖：
- cloud_first（新默认）：云开启时云打头，本地只做降级
- local_first：本地主引擎先跑，云只兜底
- cloud_only：仅云；云未启用→防呆回退本地链（绝不空链）
- local_only：云完全不参与
- 非法值回退默认；status 带 chain/chain_label 回显
- Diarize 说话人前缀清洗（≥2 行剥、单行不动、无前缀不动）
"""
from __future__ import annotations


def test_chain_cloud_first(client, monkeypatch):
    """云优先（新默认）：云开启时 cloud 先跑，本地引擎不被动用。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "cloud_first",
                           "asr_cloud_enabled": "1", "asr_engine": "sensevoice"})
    calls = {"cloud": 0, "sv": 0}

    def _ok_cloud(path, language=None):
        calls["cloud"] += 1
        return "云端文案"

    def _sv(path):
        calls["sv"] += 1
        raise RuntimeError("本地不应被调用")

    monkeypatch.setattr(asr, "_transcribe_cloud", _ok_cloud)
    monkeypatch.setattr(asr, "_transcribe_sensevoice", _sv)
    text = asr.transcribe("fake.mp4")
    assert text == "云端文案"
    assert calls == {"cloud": 1, "sv": 0}


def test_chain_local_first(client, monkeypatch):
    """本地优先：本地主引擎先跑，云只兜底。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "local_first",
                           "asr_cloud_enabled": "1", "asr_engine": "sensevoice"})
    order: list[str] = []

    def _sv(path):
        order.append("sv")
        return ""  # 无产出→降级

    def _cloud(path, language=None):
        order.append("cloud")
        return "云端兜底"

    monkeypatch.setattr(asr, "_transcribe_sensevoice", _sv)
    monkeypatch.setattr(asr, "_transcribe_cloud", _cloud)
    text = asr.transcribe("fake.mp4")
    assert text == "云端兜底"
    assert order == ["sv", "cloud"]


def test_chain_cloud_only_without_cloud(client, monkeypatch):
    """仅云但云未启用→防呆回退本地链（不空转、不报错）。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "cloud_only",
                           "asr_cloud_enabled": "0"})
    calls = {"sv": 0, "cloud": 0}

    def _sv(path):
        calls["sv"] += 1
        return "本地兜底"

    def _cloud(path, language=None):
        calls["cloud"] += 1
        raise RuntimeError("云未启用不应被调")

    monkeypatch.setattr(asr, "_transcribe_sensevoice", _sv)
    monkeypatch.setattr(asr, "_transcribe_cloud", _cloud)
    assert asr.transcribe("fake.mp4") == "本地兜底"
    assert calls == {"sv": 1, "cloud": 0}


def test_chain_local_only(client, monkeypatch):
    """仅本地：云开启也不参与（音频不出本机的强承诺）。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "local_only",
                           "asr_cloud_enabled": "1"})
    calls = {"cloud": 0, "sv": 0, "wh": 0}

    def _sv(path):
        calls["sv"] += 1
        raise RuntimeError("sv 炸")

    def _wh(path, language=None):
        calls["wh"] += 1
        return "whisper 兜底"

    def _cloud(path, language=None):
        calls["cloud"] += 1
        raise RuntimeError("仅本地模式云不应被调")

    monkeypatch.setattr(asr, "_transcribe_sensevoice", _sv)
    monkeypatch.setattr(asr, "_transcribe_whisper", _wh)
    monkeypatch.setattr(asr, "_transcribe_cloud", _cloud)
    assert asr.transcribe("fake.mp4") == "whisper 兜底"
    assert calls == {"cloud": 0, "sv": 1, "wh": 1}


def test_chain_invalid_value_fallback(client):
    """非法 chain 值→回退默认 cloud_first（不炸、行为可预期）。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "cloud_first_speed!",
                           "asr_cloud_enabled": "0"})
    assert asr._engine_chain() == ["sensevoice", "whisper"]


def test_status_reports_chain(client):
    """status 回显 chain/chain_label（设置页回显契约）。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine_chain": "cloud_first"})
    st = asr.status()
    assert st["chain"] == "cloud_first"
    assert st["chain_label"] == "云优先（失败回本地）"
    settings_service.save({"asr_engine_chain": "local_only"})
    st = asr.status()
    assert st["chain"] == "local_only"
    assert st["chain_label"] == "仅本地模型"


def test_strip_speaker_prefix():
    """Diarize 类输出清洗：≥2 行带「N: 」前缀整体剥离；单行/无前缀不动。"""
    from app.services.asr import _strip_speaker_prefix as strip

    multi = "1: 有很多小伙伴注册好了账号。\n1: 今天教你们如何充值。\n2: 好的感谢。"
    assert strip(multi) == "有很多小伙伴注册好了账号。\n今天教你们如何充值。\n好的感谢。"
    # 单行巧合（如时间「1: 30 开始」）不剥
    single = "1: 30 开始就行"
    assert strip(single) == single
    # 无前缀多行不动
    plain = "第一句话。\n第二句话。"
    assert strip(plain) == plain
    # 无换行直接返回
    assert strip("普通文本") == "普通文本"


def test_settings_key_accepts_chain(client):
    """asr_engine_chain 进 KEYS 白名单——PUT /settings 可保存。"""
    r = client.put("/api/settings", json={"asr_engine_chain": "local_first"})
    assert r.get_json()["code"] == 0
    from app.services import settings_service, asr
    assert settings_service.get("asr_engine_chain") == "local_first"
    assert asr.status()["chain"] == "local_first"


def test_cloud_config_blank_model_preserved(client):
    """B1：cloud-config 空 model/base_url=保留已存（切档等开关动作不再静默清空模型名）。"""
    from app.services import settings_service

    settings_service.save({"asr_cloud_model": "XingChenAGI/XingChenASR-V3.2-Ultra",
                           "asr_cloud_base_url": "https://api.siliconflow.cn/v1",
                           "asr_cloud_api_key": "sk-test-blank-preserve"})
    # 开关动作（不传 model/base_url）→ 原值保留
    r = client.post("/api/settings/asr/cloud-config", json={
        "enabled": True, "provider": "openai_compat", "privacy_ack": True})
    assert r.get_json()["code"] == 0
    assert settings_service.get("asr_cloud_model") == "XingChenAGI/XingChenASR-V3.2-Ultra"
    assert settings_service.get("asr_cloud_base_url") == "https://api.siliconflow.cn/v1"
    # 显式传新值 → 更新
    r = client.post("/api/settings/asr/cloud-config", json={
        "enabled": True, "provider": "openai_compat", "privacy_ack": True,
        "model": "XingChenAGI/XingChenGSR-V1.0"})
    assert r.get_json()["code"] == 0
    assert settings_service.get("asr_cloud_model") == "XingChenAGI/XingChenGSR-V1.0"
    st = client.get("/api/settings/asr/status").get_json()["data"]
    assert st["active_model"] == "XingChenAGI/XingChenGSR-V1.0"
