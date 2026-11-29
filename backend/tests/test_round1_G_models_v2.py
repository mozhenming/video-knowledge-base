# -*- coding: utf-8 -*-
"""第一轮 G 组 v2：随包内置策略回归（模型文件随安装包自带，下载链路简化）。

覆盖：
- read_model_dims 从 harrier config.json 的 hidden_size 读出 640
- model_scan 识别 models/embedding/harrier-oss-v1-270m 目录结构（临时目录夹具，
  含外部权重分体 model_quantized.onnx_data——onnxruntime 自动加载，无特殊处理）
- cli_check_models 就位检测：就位返回 0 显示 ✓ / 缺失返回 1 提示「重新解压安装包」
- 不完整目录（缺 tokenizer.json）不计入就位
不触网、不跑真 onnx 推理、不碰 backend/data/。
"""
from __future__ import annotations

import json
from pathlib import Path


def _make_harrier_dir(parent: Path, name: str = "harrier-oss-v1-270m", dims: int = 640) -> Path:
    """造随包内置的 harrier 模型目录结构（4 文件夹具，同安装包落位）。"""
    d = parent / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model_quantized.onnx").write_bytes(b"fake-onnx-graph")
    (d / "model_quantized.onnx_data").write_bytes(b"fake-external-weights")
    (d / "tokenizer.json").write_text('{"version":"1.0"}', encoding="utf-8")
    (d / "config.json").write_text(
        json.dumps({"model_type": "harrier_oss", "hidden_size": dims}),
        encoding="utf-8")
    return d


# ---- read_model_dims：harrier 640 维 ----


def test_read_model_dims_harrier_config_640(tmp_path):
    """harrier 的 config.json hidden_size=640 → read_model_dims 读出 640。"""
    from app.services.model_scan import read_model_dims

    d = _make_harrier_dir(tmp_path)
    assert read_model_dims(d) == 640


# ---- 目录结构识别（models/embedding/harrier-oss-v1-270m 四文件落位）----


def test_scan_recognizes_harrier_dir_layout(client):
    """扫描识别随包内置 harrier 目录：名称/dims/onnx 文件名/名称解析全链路。"""
    from app.services import model_scan

    _make_harrier_dir(model_scan.models_root() / "embedding")
    models = model_scan.list_embedding_models()
    item = next(m for m in models if m["name"] == "harrier-oss-v1-270m")
    assert item["dims"] == 640  # config.json hidden_size
    assert item["onnx"] == "model_quantized.onnx"  # 候选名优先级命中
    assert Path(item["path"]).is_dir()
    # 名称解析（设置页下拉按名称选中 → 目录）
    resolved = model_scan.resolve_local_model("harrier-oss-v1-270m")
    assert resolved is not None and resolved.name == "harrier-oss-v1-270m"
    assert (resolved / "model_quantized.onnx_data").exists()  # 外部权重分体同目录


# ---- cli_check_models 就位检测（install.bat 第 7 步口径）----


def test_cli_check_models_ready(tmp_path, capsys):
    """sensevoice 两文件 + embedding 完整目录就位 → 返回 0，显示 ✓。"""
    from app.services.model_scan import cli_check_models

    sv = tmp_path / "sensevoice"
    sv.mkdir(parents=True)
    (sv / "model.onnx").write_bytes(b"fake")
    (sv / "tokens.txt").write_text("tok", encoding="utf-8")
    _make_harrier_dir(tmp_path / "embedding")
    rc = cli_check_models("all", str(tmp_path))
    out = capsys.readouterr().out
    assert rc == 0
    assert "已就位 ✓" in out


def test_cli_check_models_missing_hints_reextract(tmp_path, capsys):
    """模型缺失 → 返回 1，提示「请完整解压安装包」（随包自带口径）。"""
    from app.services.model_scan import cli_check_models

    rc = cli_check_models("all", str(tmp_path))
    out = capsys.readouterr().out
    assert rc == 1
    assert "请完整解压安装包" in out
    assert "models/ 目录随包自带" in out


def test_builtin_embedding_ready_requires_tokenizer(tmp_path):
    """不完整目录（缺 tokenizer.json）不计入就位——只认完整模型目录。"""
    from app.services.model_scan import _builtin_embedding_ready

    emb = tmp_path / "embedding" / "harrier-oss-v1-270m"
    emb.mkdir(parents=True)
    (emb / "model_quantized.onnx").write_bytes(b"fake")
    assert _builtin_embedding_ready(tmp_path) is False  # 缺 tokenizer.json
    (emb / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert _builtin_embedding_ready(tmp_path) is True
    assert _builtin_embedding_ready(tmp_path / "no-such-dir") is False
