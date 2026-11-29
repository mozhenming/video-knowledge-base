# -*- coding: utf-8 -*-
"""回归轮配套修①②回归（T48.5/T48.4 配套，修复即用例铁律）：

① 不支持格式（GGUF/GGML/PyTorch/SafeTensors）中文拦截提示——此前静默跳过用户发懵；
② faster-whisper 规格按设置切换 + 扫描枚举各规格——原先写死 base，
   用户换 faster-whisper-small 识别了也不生效（「声明支持却不支持」缺陷）。
"""
from __future__ import annotations

from app.services import asr, model_scan


def _no_settings(_key, default=""):
    return default


def _mk_models_root(tmp_path, *whisper_sizes):
    """造完整 faster-whisper 缓存目录（v1.6.1 报告⑮：扫描只认含 model.bin 的完整目录，
    空壳/下载中断残尸会被过滤——本夹具同步补 snapshots/<h>/model.bin）。"""
    root = tmp_path / "models"
    root.mkdir(exist_ok=True)
    for s in whisper_sizes:
        snap = root / f"models--Systran--faster-whisper-{s}" / "snapshots" / "h0"
        snap.mkdir(parents=True)
        (snap / "model.bin").write_bytes(b"x")
    return root


class TestWhisperSizeSwitch:
    def test_size_from_model_name(self, monkeypatch):
        monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "faster-whisper-small")
        assert asr.whisper_model_size() == "small"

    def test_size_from_path(self, monkeypatch):
        monkeypatch.setattr(asr, "_settings_get",
                            lambda k, d="": r"E:\models\cache\faster-whisper-tiny")
        assert asr.whisper_model_size() == "tiny"

    def test_default_base_and_int8_merge(self, monkeypatch):
        monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "sensevoice")
        assert asr.whisper_model_size() == "base"  # 未指定/非 whisper → 默认 base
        monkeypatch.setattr(asr, "_settings_get", lambda k, d="": "faster-whisper-base-int8")
        assert asr.whisper_model_size() == "base"  # -int8 变体归并基础规格


class TestAsrScanPerSize:
    def test_lists_each_size(self, monkeypatch, tmp_path):
        root = _mk_models_root(tmp_path, "tiny", "small")
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        monkeypatch.setattr(model_scan, "_settings_get", _no_settings)
        names = [m["name"] for m in model_scan.list_asr_models()]
        assert "faster-whisper-tiny" in names
        assert "faster-whisper-small" in names
        assert "faster-whisper-base" not in names  # 修②：不再写死 base 一条

    def test_legacy_cache_name_maps_base(self, monkeypatch, tmp_path):
        root = _mk_models_root(tmp_path, "base")
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        monkeypatch.setattr(model_scan, "_settings_get", _no_settings)
        names = [m["name"] for m in model_scan.list_asr_models()]
        assert names == ["faster-whisper-base"]  # 基础规格命名向后兼容

    def test_selected_marks_only_one(self, monkeypatch, tmp_path):
        root = _mk_models_root(tmp_path, "tiny", "small")
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        monkeypatch.setattr(model_scan, "_settings_get", lambda k, d="": "faster-whisper-tiny")
        items = model_scan.list_asr_models()
        picked = [m["name"] for m in items if m["selected"]]
        assert picked == ["faster-whisper-tiny"]  # 各规格共享目录，只打勾选中项


class TestUnsupportedFormatHints:
    def test_gguf_pytorch_detected(self, monkeypatch, tmp_path):
        root = tmp_path / "models"
        emb = root / "embedding" / "my-gguf-model"
        emb.mkdir(parents=True)
        (emb / "model.gguf").write_bytes(b"x")
        pt = root / "embedding" / "my-pt-model"
        pt.mkdir()
        (pt / "pytorch_model.bin").write_bytes(b"x")
        (root / "ggml-tiny.bin").write_bytes(b"x")  # whisper.cpp 转写模型
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        hints = model_scan.scan_unsupported_hints()
        text = "\n".join(hints)
        assert len(hints) == 3
        assert "GGUF" in text and "model.gguf" in text
        assert "PyTorch" in text and "pytorch_model.bin" in text
        assert "whisper.cpp" in text and "ggml-tiny.bin" in text
        assert "暂不支持" in text and "ONNX" in text  # 中文可展示 + 给动作

    def test_clean_models_dir_no_hints(self, monkeypatch, tmp_path):
        root = tmp_path / "models"
        good = root / "embedding" / "harrier-oss-v1-270m"
        good.mkdir(parents=True)
        (good / "model_quantized.onnx").write_bytes(b"x")
        (good / "tokenizer.json").write_bytes(b"{}")
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        assert model_scan.scan_unsupported_hints() == []  # 合法 ONNX 不误报

    def test_scan_models_contract_has_field(self, monkeypatch, tmp_path):
        root = tmp_path / "models"
        root.mkdir()
        (root / "bad.safetensors").write_bytes(b"x")
        monkeypatch.setattr(model_scan, "models_root", lambda: root)
        monkeypatch.setattr(model_scan, "_settings_get", _no_settings)
        monkeypatch.setattr(model_scan, "vector_table_dims", lambda: None)
        monkeypatch.setattr(model_scan, "current_embedding_target",
                            lambda: {"kind": "none", "name": "", "dims": None, "path": None})
        monkeypatch.setattr(model_scan, "need_rebuild_info",
                            lambda: {"need_rebuild": False, "reason": ""})
        data = model_scan.scan_models()
        assert "format_warnings" in data  # 契约字段存在
        assert any("SafeTensors" in w or "PyTorch" in w for w in data["format_warnings"])
