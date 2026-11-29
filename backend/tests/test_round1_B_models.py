# -*- coding: utf-8 -*-
"""第一轮 B 组：双模型内置 + 配置链路（model_scan / local_embedding / rebuild_service）。

覆盖：GET /api/settings/models 契约、检索档位三档推导、test-embedding 本地形态与
失败分类中文、一键重建防抖/进度/维度迁移/建档元数据、需重建提示、内置下载跳过逻辑。
不触网、不跑真 onnx 推理（probe/embed 走替身）、不碰 backend/data/。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _reset_rebuild_state():
    """重建服务是模块级状态——每例前重置，防跨例泄漏。"""
    from app.services import rebuild_service

    with rebuild_service._state_lock:
        rebuild_service._state.update(
            running=False, total=0, done=0, failed=0, skipped=0,
            current_id=None, current_title="", message="",
            started_at="", finished_at="", errors=[],
        )
    yield
    with rebuild_service._state_lock:
        rebuild_service._state["running"] = False


def _models_dir() -> Path:
    """测试用模型根（conftest 已把 cfg.BASE_DIR patch 到临时根）。"""
    from app.services import model_scan

    return model_scan.models_root()


def _make_local_embedding_model(name: str = "fake-emb", dims: int = 512) -> Path:
    """造假的本地 Embedding 模型目录（只验扫描/维度读取，不跑推理）。"""
    d = _models_dir() / "embedding" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.onnx").write_bytes(b"\x08\x07fake-onnx")
    (d / "tokenizer.json").write_text('{"version":"1.0"}', encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"hidden_size": dims}), encoding="utf-8")
    return d


# ---- GET /api/settings/models 契约 ----


def test_models_contract_empty(client):
    """空库/未装模型：契约字段齐全，keyword 档，无需重建。"""
    r = client.get("/api/settings/models")
    assert r.status_code == 200
    data = r.get_json()["data"]
    for key in ("asr", "embedding", "retrieval_tier", "tier_label", "tier_hint",
                "target_model", "target_dims", "vector_dims", "need_rebuild",
                "rebuild_reason"):
        assert key in data, f"契约缺字段 {key}"
    assert data["asr"] == []
    assert data["embedding"] == []
    assert data["retrieval_tier"] == "keyword"
    assert data["need_rebuild"] is False


def test_models_scan_local_embedding(client):
    """扫描识别本地 Embedding 模型：名称/路径/dims（config.json hidden_size）自动读取。"""
    _make_local_embedding_model("fake-emb", dims=512)
    data = client.get("/api/settings/models").get_json()["data"]
    names = [m["name"] for m in data["embedding"]]
    assert "fake-emb" in names
    item = next(m for m in data["embedding"] if m["name"] == "fake-emb")
    assert item["dims"] == 512
    assert item["onnx"] == "model.onnx"
    assert Path(item["path"]).is_dir()


def test_models_dims_unreadable_returns_null(client):
    """读不出维度返回 null（契约允许），不报错。"""
    d = _models_dir() / "embedding" / "no-cfg"
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.onnx").write_bytes(b"fake")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    data = client.get("/api/settings/models").get_json()["data"]
    item = next(m for m in data["embedding"] if m["name"] == "no-cfg")
    assert item["dims"] is None


# ---- 检索档位 retrieval_tier ----


def test_retrieval_tier_cloud(client):
    """配置云端 Embedding API → vector 档。"""
    client.put("/api/settings", json={"emb_base_url": "https://api.example.com/v1",
                                      "emb_model": "text-embedding-3-small",
                                      "emb_dims": "1536"})
    data = client.get("/api/settings/models").get_json()["data"]
    assert data["retrieval_tier"] == "vector"
    assert data["tier_label"] == "云端向量"
    assert data["target_model"] == "text-embedding-3-small"


def test_retrieval_tier_lite(client):
    """emb_model 指向本地模型名 → lite 档（N22：标签明示真实向量）。"""
    _make_local_embedding_model("fake-emb", dims=512)
    client.put("/api/settings", json={"emb_model": "fake-emb"})
    data = client.get("/api/settings/models").get_json()["data"]
    assert data["retrieval_tier"] == "lite"
    assert data["tier_label"] == "本地向量检索（轻量模型）"  # N22 口径：lite=本地轻量向量档（真实向量）
    assert data["target_model"] == "fake-emb"
    assert data["target_dims"] == 512


def test_retrieval_tier_local_switch_without_model(client):
    """开关打开但模型未装 → keyword 档（诚实不冒充 lite）。"""
    client.put("/api/settings", json={"local_embed_enabled": "1"})
    data = client.get("/api/settings/models").get_json()["data"]
    assert data["retrieval_tier"] == "keyword"


# ---- test-embedding 本地形态与失败分类 ----


def test_test_embedding_local_missing(client):
    """本地模型路径不存在：失败分类中文「模型未安装」+ latency_ms 字段。"""
    r = client.post("/api/settings/test-embedding",
                    json={"model": "D:/not-exist/models/xx"})
    body = r.get_json()
    assert body["code"] == 1001
    assert body["data"]["ok"] is False
    assert "模型未安装" in body["data"]["message"]
    assert "latency_ms" in body["data"]


def test_test_embedding_local_probe(client, monkeypatch):
    """本地形态成功：dims+耗时返回（probe 走替身，不跑真推理）。"""
    from app.services import local_embedding

    _make_local_embedding_model("fake-emb", dims=512)
    monkeypatch.setattr(local_embedding, "embed_texts",
                        lambda texts, model_dir: [[0.1, 0.2, 0.3]])
    r = client.post("/api/settings/test-embedding", json={"model": "fake-emb"})
    data = r.get_json()["data"]
    assert data["ok"] is True
    assert data["dims"] == 3
    assert data["latency_ms"] >= 0
    assert data["model"] == "fake-emb"


def test_test_embedding_cloud_key_error(client, monkeypatch):
    """云端失败分类：401 → Key 错（中文）。"""
    from app.services import llm_client

    class _Resp:
        status_code = 401
        text = "unauthorized"

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return _Resp()

    import httpx as _hx

    monkeypatch.setattr(_hx, "Client", lambda **k: _Client())
    r = client.post("/api/settings/test-embedding",
                    json={"base_url": "https://api.example.com/v1", "model": "emb-x"})
    data = r.get_json()["data"]
    assert data["ok"] is False
    assert "Key" in data["message"]


# ---- 一键重建：防抖 / 进度 / 维度迁移 / 建档元数据 ----


def test_rebuild_debounce(client):
    """同时间只允许一个重建任务（防抖）。"""
    from app.services import rebuild_service

    with rebuild_service._state_lock:
        rebuild_service._state["running"] = True
    r = client.post("/api/settings/rebuild-vectors")
    data = r.get_json()["data"]
    assert "进行中" in data["msg"]
    st = client.get("/api/settings/rebuild-progress").get_json()["data"]
    assert st["running"] is True


def test_rebuild_progress_contract(client):
    """进度端点契约字段。"""
    st = client.get("/api/settings/rebuild-progress").get_json()["data"]
    for key in ("running", "total", "done", "failed", "skipped",
                "message", "errors", "started_at", "finished_at"):
        assert key in st


def test_rebuild_end_to_end(client, monkeypatch):
    """端到端：造 2 视频（含 1 junk 跳过）→ 后台重建 → 进度/建档元数据落盘。"""
    from app.services import model_scan, rebuild_service, video_service

    app = client.application
    with app.app_context():
        from app.extensions import db
        from app.models import VideoCard

        db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="rb1",
                                 title="重建测1", kb_status="included"))
        v2 = VideoCard(user_id=1, platform="douyin", aweme_id="rb2",
                       title="junk跳过", kb_status="included")
        v2.knowledge_state = "junk"
        db.session.add(v2)
        db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="rb3",
                                 title="excluded跳过", kb_status="excluded"))
        db.session.commit()

    calls: list[int] = []
    monkeypatch.setattr(video_service, "rebuild_vectors",
                        lambda vid: (calls.append(vid), {"chunks": 1, "vector_failed": 0})[1])

    r = client.post("/api/settings/rebuild-vectors")
    assert r.get_json()["code"] == 0
    deadline = time.time() + 15
    while time.time() < deadline:
        st = client.get("/api/settings/rebuild-progress").get_json()["data"]
        if not st["running"]:
            break
        time.sleep(0.05)
    assert st["running"] is False
    assert st["total"] == 1  # junk + excluded 均跳过
    assert st["skipped"] == 2
    assert st["done"] == 1
    assert st["failed"] == 0
    assert len(calls) == 1
    meta = model_scan.read_vector_meta()
    assert meta.get("total") == 1
    assert "rebuilt_at" in meta


def test_vector_dims_migration(client):
    """换维度重建：vec_chunks 维度不一致时自动清表迁移（8 → 16）。"""
    import app as app_pkg

    from app.services import model_scan, rebuild_service, vector_store

    with app_pkg._current_app.app_context():
        with vector_store.vec_conn() as conn:
            conn.execute("DROP TABLE IF EXISTS vec_chunks")
            conn.commit()
        vector_store.init_vector_tables(8)
        assert model_scan.vector_table_dims() == 8
    client.put("/api/settings", json={"emb_dims": "16"})
    with app_pkg._current_app.app_context():
        msg = rebuild_service._ensure_vector_table(model_scan.target_dims())
        assert "迁移" in msg
        assert model_scan.vector_table_dims() == 16


def test_need_rebuild_dims_and_model(client):
    """维度联动：维度不一致 / 建档模型与当前配置不同 → need_rebuild=true 带原因。"""
    import app as app_pkg

    from app.services import model_scan, vector_store

    with app_pkg._current_app.app_context():
        with vector_store.vec_conn() as conn:
            conn.execute("DROP TABLE IF EXISTS vec_chunks")
            conn.commit()
        vector_store.init_vector_tables(8)
        assert vector_store.upsert(1, [0.1] * 8)  # 有向量行才算「已有向量表」
    client.put("/api/settings", json={"emb_dims": "16"})
    with app_pkg._current_app.app_context():
        info = model_scan.need_rebuild_info()
        assert info["need_rebuild"] is True
        assert "不一致" in info["reason"]

        # 维度一致但建档模型不同 → 同样提示重建
        model_scan.write_vector_meta(model="old-model", dims=8, tier="lite",
                                     total=1, failed=0)
    _make_local_embedding_model("new-model", dims=8)
    client.put("/api/settings", json={"emb_dims": "8", "emb_model": "new-model"})
    with app_pkg._current_app.app_context():
        info = model_scan.need_rebuild_info()
        assert info["need_rebuild"] is True
        assert "old-model" in info["reason"]
    data = client.get("/api/settings/models").get_json()["data"]
    assert data["need_rebuild"] is True
    assert data["rebuild_reason"]


# ---- 内置模型下载：已就位跳过（不触网）----


def test_cli_download_skip_existing(client, tmp_path):
    """SenseVoice 补救下载就位跳过 + 随包内置就位检测（均不触网）。

    随包内置策略适配：Embedding 不再内置下载（download_builtin_embedding 已移除）——
    就位判定改走 cli_check_models 检测（模型随安装包自带，缺失只提示）。
    """
    from app.services import model_scan

    sv = tmp_path / "sensevoice"
    sv.mkdir(parents=True)
    (sv / "model.onnx").write_bytes(b"fake")
    (sv / "tokens.txt").write_text("tok", encoding="utf-8")
    assert "跳过" in model_scan.download_sensevoice(tmp_path, log=None)

    d = tmp_path / "embedding" / model_scan.BUILTIN_EMBEDDING_NAME
    d.mkdir(parents=True, exist_ok=True)
    (d / "model_quantized.onnx").write_bytes(b"fake")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert model_scan.cli_check_models("all", str(tmp_path)) == 0
