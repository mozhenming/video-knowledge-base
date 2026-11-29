# -*- coding: utf-8 -*-
"""v1.8.7 修复轮批 D 回归（BUG-1~5 设置页批）——20261129。

BUG-3 GPU 开关重定义：只管 Embedding DirectML（默认开/前置 DX12）；ASR 恒 CPU
BUG-5  找料四档（emb_chain）：云优先回本地/本地优先回云/仅云/仅本地
BUG-2  Embedding 云配置库 CRUD（照抄云 ASR 形态）
"""
from __future__ import annotations

import pytest

import app as app_pkg
from app.utils.result import LLMNotConfiguredError


# ---- BUG-3：GPU 开关重定义 ----


def test_whisper_device_always_cpu(client):
    """BUG-3：转写恒 CPU——开关不再关联 ASR（CUDA 组件未随包）。"""
    from app.services import asr, settings_service

    settings_service.save({"local_gpu_enabled": "1"})
    assert asr._whisper_device() == ("cpu", "int8"), "开关开也必须恒 CPU（拍板：开关不管 ASR）"
    settings_service.save({"local_gpu_enabled": "0"})
    assert asr._whisper_device() == ("cpu", "int8")


def test_gpu_enabled_defaults_on_and_dx12_gate(client, monkeypatch):
    """BUG-3：local_embedding GPU 默认开（未设置视为 1）；前置=DX12 卡检测。"""
    from app.services import local_embedding

    # 未设置 → 默认开；GPU 检测失败（无卡环境/测试桩）→ False
    monkeypatch.setattr("app.services.gpu_info.gpu_ready_for_local",
                        lambda: (True, "检测到 DX12 显卡 测试卡（显存 4096MB）——DirectML 加速可用"))
    assert local_embedding._gpu_enabled() is True, "未设置时必须默认开（拍板批一①）"
    # 显式关 → False
    from app.services import settings_service

    settings_service.save({"local_gpu_enabled": "0"})
    assert local_embedding._gpu_enabled() is False
    settings_service.save({"local_gpu_enabled": "1"})
    # DX12 不满足 → False
    monkeypatch.setattr("app.services.gpu_info.gpu_ready_for_local",
                        lambda: (False, "未检测到独立显卡"))
    assert local_embedding._gpu_enabled() is False


def test_gpu_ready_uses_dx12_not_cuda(client, monkeypatch):
    """BUG-3：前置校验改 DX12 口径——CUDA 组件缺失不再误报不可用（A 卡/核显可开）。"""
    from app.services import gpu_info

    g = {"name": "AMD 测试卡", "vram_mb": 8192, "vendor": "amd", "cuda": False, "dml": True}
    monkeypatch.setattr(gpu_info, "best_gpu", lambda: g)
    ok, msg = gpu_info.gpu_ready_for_local()
    assert ok is True, f"DX12 卡（无 CUDA）必须可用：{msg}"
    assert "DX12" in msg
    # 非 DX12 卡拒绝
    g2 = dict(g, dml=False)
    monkeypatch.setattr(gpu_info, "best_gpu", lambda: g2)
    ok2, _msg2 = gpu_info.gpu_ready_for_local()
    assert ok2 is False


# ---- BUG-5：找料四档 ----


class _FakeResp:
    def __init__(self, dims=1024):
        self._dims = dims

    def raise_for_status(self):
        return None

    def json(self):
        return {"data": [{"index": 0, "embedding": [0.1] * self._dims}]}


class _FakeClient:
    """httpx.Client 桩：POST embeddings 成功返回假向量。"""

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, *a, **k):
        return _FakeResp()


def test_embed_chain_cloud_only_uses_cloud(client, monkeypatch):
    """cloud_only：本地模型可用也不走本地（恒云）。"""
    import app.services.llm_client as lc
    from app.services import model_scan, settings_service

    settings_service.save({"emb_chain": "cloud_only",
                           "emb_base_url": "https://api.example.com/v1",
                           "emb_model": "test-emb", "emb_dims": "1024"})
    monkeypatch.setattr(model_scan, "current_embedding_target",
                        lambda: {"kind": "local", "name": "x", "dims": 640, "path": "/tmp"})
    monkeypatch.setattr(lc.httpx, "Client", _FakeClient)
    called = {"local": 0}

    import app.services.local_embedding as le

    monkeypatch.setattr(le, "embed_texts",
                        lambda *a, **k: called.update(local=1) or [[0.0] * 640])
    vecs = lc.embed(["文本"], is_query=False)
    assert len(vecs[0]) == 1024, "cloud_only 必须走云端（维度=云输出）"
    assert called["local"] == 0, "cloud_only 不得回本地"


def test_embed_chain_cloud_first_falls_back_to_local(client, monkeypatch):
    """cloud_first：云失败自动回本地（BUG-5 核心降级链）。"""
    import app.services.llm_client as lc
    from app.services import model_scan, settings_service

    settings_service.save({"emb_chain": "cloud_first",
                           "emb_base_url": "https://api.example.com/v1",
                           "emb_model": "test-emb"})

    class _BoomClient(_FakeClient):
        def post(self, *a, **k):
            raise RuntimeError("网络不通")

    monkeypatch.setattr(model_scan, "current_embedding_target",
                        lambda: {"kind": "local", "name": "x", "dims": 640, "path": "/tmp"})
    monkeypatch.setattr(lc.httpx, "Client", _BoomClient)
    import app.services.local_embedding as le

    monkeypatch.setattr(le, "embed_texts", lambda texts, path, is_query=False: [[0.2] * 640])
    vecs = lc.embed(["文本"])
    assert len(vecs[0]) == 640, "云失败必须回本地（维度=本地输出）"


def test_embed_chain_local_first_prefers_local(client, monkeypatch):
    """local_first：本地可用走本地，云不被调用（旧口径反转验证）。"""
    import app.services.llm_client as lc
    from app.services import model_scan, settings_service

    settings_service.save({"emb_chain": "local_first"})
    monkeypatch.setattr(model_scan, "current_embedding_target",
                        lambda: {"kind": "local", "name": "x", "dims": 640, "path": "/tmp"})
    import app.services.local_embedding as le

    monkeypatch.setattr(le, "embed_texts", lambda texts, path, is_query=False: [[0.3] * 640])
    vecs = lc.embed(["文本"])
    assert len(vecs[0]) == 640, "local_first 本地可用必须走本地"


def test_embed_local_only_without_model_raises(client, monkeypatch):
    """local_only：无本地模型必须报 LLMNotConfiguredError（不静默回云）。"""
    import app.services.llm_client as lc
    from app.services import model_scan, settings_service

    settings_service.save({"emb_chain": "local_only"})
    monkeypatch.setattr(model_scan, "current_embedding_target",
                        lambda: {"kind": "none", "name": "", "dims": None, "path": None})
    with pytest.raises(LLMNotConfiguredError):
        lc.embed(["文本"])


# ---- BUG-2：Embedding 云配置库 ----


def test_emb_profiles_crud_and_activate(client):
    """配置库保存→列表脱敏→激活写三键→删除（端到端）。"""
    r = client.post("/api/settings/emb/cloud-profiles", json={
        "name": "硅基测试", "base_url": "https://api.siliconflow.cn/v1",
        "model": "BAAI/bge-m3", "api_key": "sk-test-123456", "dims": "1024",
    }).get_json()
    assert r["code"] == 0, r
    assert r["data"]["active"] == "硅基测试"
    p = next(x for x in r["data"]["profiles"] if x["name"] == "硅基测试")
    assert p["has_key"] is True and "sk-test-123456" not in p["api_key_masked"], "Key 必须脱敏"
    # 激活写三键（emb_base_url/emb_model/emb_api_key）
    client.post("/api/settings/emb/cloud-profiles", json={
        "name": "另一套", "base_url": "https://api.other.com/v1", "model": "other-emb",
        "api_key": "sk-other", "dims": "768",
    }).get_json()
    r2 = client.post("/api/settings/emb/cloud-profiles/activate",
                     json={"name": "硅基测试"}).get_json()
    assert r2["code"] == 0
    st = client.get("/api/settings").get_json()["data"]
    assert st["emb_base_url"] == "https://api.siliconflow.cn/v1"
    assert st["emb_model"] == "BAAI/bge-m3"
    assert st["emb_profiles_active"] == "硅基测试"
    # 删除
    r3 = client.delete("/api/settings/emb/cloud-profiles?name=另一套").get_json()
    assert r3["code"] == 0
    assert len(r3["data"]["profiles"]) == 1


def test_emb_chain_in_whitelist(client):
    """emb_chain/emb_profiles 键入白名单（设置页可写）。"""
    from app.models import AppSetting

    for k in ("emb_chain", "emb_profiles", "emb_profiles_active"):
        assert k in AppSetting.KEYS, f"{k} 必须入白名单"
