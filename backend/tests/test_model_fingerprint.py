# -*- coding: utf-8 -*-
"""P0-① embedding_fingerprint + 家族四级判别（20261117 热切换通用性）。

覆盖：指纹计算稳定性/敏感性、vector_meta 指纹字段、need_rebuild 指纹错乱拦截、
旧 meta 无指纹向后兼容、detect_sherpa_family 四级判别、whisper 任意布局识别。
不触网、不跑真 onnx 推理、不碰 backend/data/。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture()
def app_ctx(client):
    """service 层直调需要 app context（库=client 的独立临时库）。"""
    with client.application.app_context():
        yield


def _models_dir() -> Path:
    from app.services import model_scan

    return model_scan.models_root()


def _make_emb_model(name: str = "fake-emb", dims: int = 512) -> Path:
    d = _models_dir() / "embedding" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.onnx").write_bytes(b"\x08\x07fake")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"hidden_size": dims}), encoding="utf-8")
    return d


# ---- 指纹计算 ----


def test_fingerprint_stable_and_sensitive():
    from app.services.model_scan import embedding_fingerprint as fp

    a = fp("m1", "mean", False, 512)
    assert a == fp("m1", "mean", False, 512), "同参数指纹应稳定"
    assert a != fp("m2", "mean", False, 512), "目录名变化应变指纹"
    assert a != fp("m1", "last_token", False, 512), "pooling 变化应变指纹"
    assert a != fp("m1", "mean", True, 512), "instruct_query 变化应变指纹"
    assert a != fp("m1", "mean", False, 640), "dims 变化应变指纹"


def test_current_fingerprint_local(app_ctx):
    _make_emb_model("fp-emb", dims=512)
    from app.services import model_scan, settings_service

    settings_service.save({"emb_model_path": str(_models_dir() / "embedding" / "fp-emb"),
                           "local_embed_enabled": "1"})
    fp1 = model_scan.current_embedding_fingerprint()
    assert fp1, "本地模型指纹应可计算"
    # 同配置重算稳定
    assert model_scan.current_embedding_fingerprint() == fp1


# ---- vector_meta 指纹字段 ----


def test_write_meta_records_fingerprint(app_ctx):
    from app.services import model_scan

    model_scan.write_vector_meta("fake-emb", 512, "lite", 10, 0, fingerprint="abc123")
    meta = model_scan.read_vector_meta()
    assert meta.get("fingerprint") == "abc123"


def test_need_rebuild_blocks_on_fingerprint_mismatch(app_ctx):
    """指纹错乱（换模型/换池化）→ need_rebuild 拦截。"""
    _make_emb_model("fp-emb2", dims=1536)  # 与 init_vector_tables 默认表维度一致
    from app.services import model_scan, settings_service

    settings_service.save({"emb_model_path": str(_models_dir() / "embedding" / "fp-emb2"),
                           "local_embed_enabled": "1"})
    from app.services import vector_store

    assert vector_store.upsert(1, [0.1] * 1536), "假向量行插入失败"
    # meta 指纹写死错值（model 名/维度与目标一致——只靠指纹拦截）
    model_scan.write_vector_meta("fp-emb2", 1536, "lite", 1, 0, fingerprint="deadbeefdeadbeef")
    info = model_scan.need_rebuild_info()
    assert info["need_rebuild"] is True
    assert "指纹" in info["reason"]
    # 指纹修正后放行
    model_scan.write_vector_meta("fp-emb2", 1536, "lite", 1, 0,
                                 fingerprint=model_scan.current_embedding_fingerprint())
    info2 = model_scan.need_rebuild_info()
    assert info2["need_rebuild"] is False


def test_need_rebuild_skips_legacy_meta_without_fingerprint(app_ctx):
    """旧 meta 无指纹字段 → 跳过指纹比对（向后兼容）。"""
    _make_emb_model("fp-emb3", dims=1536)
    from app.services import model_scan, settings_service

    settings_service.save({"emb_model_path": str(_models_dir() / "embedding" / "fp-emb3"),
                           "local_embed_enabled": "1"})
    from app.services import vector_store

    vector_store.upsert(1, [0.1] * 1536)
    model_scan.write_vector_meta("fp-emb3", 1536, "lite", 1, 0, fingerprint="")  # 空指纹=legacy
    info = model_scan.need_rebuild_info()
    assert info["need_rebuild"] is False


# ---- detect_sherpa_family 四级判别 ----


def _make_sherpa_dir(name: str, onnx_files: list[str], with_tokens: bool = True,
                     config_text: str | None = None) -> Path:
    d = _models_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    for f in onnx_files:
        (d / f).write_bytes(b"\x08\x07fake")
    if with_tokens:
        (d / "tokens.txt").write_text("<blk> 0\n", encoding="utf-8")
    if config_text:
        (d / "config.yaml").write_text(config_text, encoding="utf-8")
    return d


def test_detect_family_by_structure(app_ctx):
    from app.services.model_scan import detect_sherpa_family as det

    trans = _make_sherpa_dir("m-transducer", ["encoder.onnx", "decoder.onnx", "joiner.onnx"])
    assert det(trans) == "transducer", "三件套→transducer"

    moon = _make_sherpa_dir("m-moon", ["preprocessor.onnx", "encoder.onnx",
                                       "uncached_decoder.onnx", "cached_decoder.onnx"])
    assert det(moon) == "moonshine", "四件套→moonshine"

    wh = _make_sherpa_dir("m-whisper", ["encoder.onnx", "decoder.onnx"])
    assert det(wh) == "whisper", "双件默认 whisper"

    moon2 = _make_sherpa_dir("m-moon2", ["encoder.onnx", "decoder.onnx"])  # 双件 moonshine_v2
    (moon2 / "config.yaml").write_text("model_type: moonshine", encoding="utf-8")
    assert det(moon2) == "moonshine", "双件+config→moonshine"


def test_detect_family_single_by_keyword_and_config(app_ctx):
    from app.services.model_scan import detect_sherpa_family as det

    para = _make_sherpa_dir("m-para", ["model.int8.onnx"])
    (para / "config.yaml").write_text("model_type: paraformer", encoding="utf-8")
    assert det(para) == "paraformer", "config 判 paraformer"

    sv = _make_sherpa_dir("sensevoice-clone", ["model.onnx"])
    assert det(sv) == "sense_voice", "目录名判 sense_voice"

    tdnn = _make_sherpa_dir("m-tdnn-x", ["am.onnx"], config_text="tdnn model")
    assert det(tdnn) == "tdnn_ctc", "关键字判 tdnn_ctc"

    none_dir = _make_sherpa_dir("m-unknown-x", ["am.onnx"], config_text="whatever")
    assert det(none_dir) is None, "识别不了→None（调用方给中文引导）"

    no_onnx = _models_dir() / "m-empty"
    no_onnx.mkdir(exist_ok=True)
    assert det(no_onnx) is None


# ---- whisper 任意布局识别 ----


def test_whisper_layouts(app_ctx):
    from app.services.model_scan import (list_whisper_models, whisper_snapshot_dir,
                                         _whisper_dir_complete)

    # 平铺布局
    flat = _models_dir() / "faster-whisper-small"
    flat.mkdir(parents=True, exist_ok=True)
    (flat / "model.bin").write_bytes(b"\x08\x07fake")
    # HF 快照布局（非 Systran 前缀——第三方转换版）
    snap = (_models_dir() / "models--deepdml--faster-whisper-large-v3-turbo-ct2"
            / "snapshots" / "abc123")
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "model.bin").write_bytes(b"\x08\x07fake")
    # 残尸布局（不完整）
    zombie = _models_dir() / "faster-whisper-zombie"
    zombie.mkdir(parents=True, exist_ok=True)
    (zombie / "model.bin.incomplete").write_bytes(b"x")

    assert whisper_snapshot_dir("faster-whisper-small") == flat, "平铺直解析"
    assert whisper_snapshot_dir(str(flat)) == flat, "直接路径解析"
    large = whisper_snapshot_dir("faster-whisper-large-v3-turbo")
    assert large == snap, f"非 Systran 前缀快照应识别，got {large}"
    assert not _whisper_dir_complete(zombie), "残尸不完整"

    names = {m["name"] for m in list_whisper_models()}
    assert "faster-whisper-small" in names
    assert "faster-whisper-large-v3-turbo" in names
    assert "faster-whisper-zombie" not in names, "残尸不进下拉"
