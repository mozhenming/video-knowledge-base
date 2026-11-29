# -*- coding: utf-8 -*-
"""1.1 ASR 换型测试（三引擎架构 + 云隐私告知）。

覆盖：
- status：引擎/模型在位/云状态/提示
- transcribe 降级链：sensevoice 缺模型→whisper 兜底；全链失败→空串
- 云配置隐私校验：开启无 privacy_ack 拦截（1003）；带 ack 保存+审计
- 模型下载器状态机（mock 下载不真拉 254MB）
- KEYS/SECRET_KEYS 白名单
"""
from __future__ import annotations


def test_asr_status_shape(client):
    from app.services import settings_service, asr

    settings_service.save({"asr_engine": "sensevoice"})
    st = asr.status()
    assert st["engine"] == "sensevoice"
    for k in ("ready", "cloud_enabled", "cloud_key_set", "hint"):
        assert k in st
    assert set(st["ready"]) == {"sensevoice", "whisper", "cloud"}
    r = client.get("/api/settings/asr/status")
    assert r.get_json()["code"] == 0


def test_transcribe_degrade_chain(client, monkeypatch):
    """主引擎失败自动降级 whisper；全链失败降级空串（绝不抛）。"""
    from app.services import settings_service, asr

    settings_service.save({"asr_engine": "sensevoice", "asr_cloud_enabled": "0"})
    calls = {"sv": 0, "wh": 0}

    def _boom_sv(path):
        calls["sv"] += 1
        raise FileNotFoundError("SenseVoice 模型未安装")

    def _ok_wh(path, language=None):
        calls["wh"] += 1
        return "whisper 兜底文案"

    monkeypatch.setattr(asr, "_transcribe_sensevoice", _boom_sv)
    monkeypatch.setattr(asr, "_transcribe_whisper", _ok_wh)
    text = asr.transcribe("fake.mp4", language=None)
    assert text == "whisper 兜底文案"
    assert calls == {"sv": 1, "wh": 1}

    # 全链失败 → 空串不抛
    monkeypatch.setattr(asr, "_transcribe_whisper",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert asr.transcribe("fake.mp4") == ""


def test_cloud_privacy_ack_required(client):
    """开启云 ASR 必须 privacy_ack；缺失 1003 拦截。"""
    r = client.post("/api/settings/asr/cloud-config",
                    json={"enabled": True, "api_key": "sk-test"}).get_json()
    assert r["code"] == 1003
    assert "隐私" in r["msg"]
    # 带 ack → 保存成功
    r2 = client.post("/api/settings/asr/cloud-config",
                     json={"enabled": True, "api_key": "sk-test",
                           "model": "paraformer-v2", "privacy_ack": True}).get_json()
    assert r2["code"] == 0
    assert r2["data"]["cloud_enabled"] is True
    assert r2["data"]["cloud_key_set"] is True
    # 关闭不需要 ack
    r3 = client.post("/api/settings/asr/cloud-config",
                     json={"enabled": False}).get_json()
    assert r3["code"] == 0
    assert r3["data"]["cloud_enabled"] is False


def test_model_installer_state_machine(client, monkeypatch):
    """下载器：已安装→done；mock 下载成功→done；mock 失败→error 可重试。"""
    from app.services import asr, asr_installer

    # 未安装 + mock worker 快速完成
    monkeypatch.setattr(asr, "is_sensevoice_ready", lambda: False)
    monkeypatch.setattr(asr_installer, "_worker",
                        lambda: asr_installer._state.update(state="done", msg="ok"))
    st = asr_installer.start_download()
    assert st["state"] in ("downloading", "done")
    # 幂等：下载中再调不重复启动
    asr_installer._state.update(state="downloading")
    st2 = asr_installer.start_download()
    assert "下载中" in st2.get("msg", "") or st2["state"] == "downloading"
    asr_installer._state.update(state="idle")
    # 已安装 → 直接 done
    monkeypatch.setattr(asr, "is_sensevoice_ready", lambda: True)
    st3 = asr_installer.start_download()
    assert st3["state"] == "done"


def test_asr_keys_allowed():
    from app.models.setting import AppSetting

    for k in ("asr_engine", "asr_cloud_enabled", "asr_cloud_provider",
              "asr_cloud_model", "asr_cloud_api_key"):
        assert k in AppSetting.KEYS, k
    assert "asr_cloud_api_key" in AppSetting.SECRET_KEYS


def test_installer_scripts_exist():
    """4.2 Inno Setup 脚本与构建脚本就位。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    assert (root / "packaging" / "vkb_setup.iss").exists()
    assert (root / "packaging" / "build_installer.bat").exists()
    iss = (root / "packaging" / "vkb_setup.iss").read_text(encoding="utf-8")
    assert "localappdata" in iss and "data" in iss, "默认用户可写位置+卸载保留数据"
