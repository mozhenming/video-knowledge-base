# -*- coding: utf-8 -*-
"""第一轮 G 组：双模型替换（ASR 下载源修复 + 找料模型换 Harrier-OSS-v1-270m）。

覆盖：
- pooling 选择逻辑（harrier 目录/config → last-token + instruction；bge → mean 无指令）
- instruction 前缀只加 query 侧（含 last-token pooling 数学正确性，假 onnx 会话）
- SHA256 校验函数（坏文件拒绝 / 好文件通过 / 未给校验和跳过）
- 下载清单 URL 形态正确（hf-mirror 主源 + huggingface.co 备源，不真下载）
- asr_installer 新源落盘命名逻辑（model.int8.onnx → model.onnx，.part 校验通过才转正）
不触网（urlopen 走替身）、不跑真 onnx 推理、不碰 backend/data/。
"""
from __future__ import annotations

import hashlib
import re
import threading

import pytest


# ---- 公共替身（假分词器 / 假 onnx 会话 / 假网络响应）----


class _FakeEnc:
    def __init__(self, ids):
        self.ids = list(ids)
        self.type_ids = [0] * len(ids)


class _FakeTok:
    """假分词器：记录收到的文本与截断上限，按序返回不同长度序列。"""

    def __init__(self, seq_lens=(3, 4, 3, 4)):
        self.seen: list[str] = []
        self.trunc = None
        self._lens = list(seq_lens)

    def enable_padding(self):
        pass

    def enable_truncation(self, max_length=None):
        self.trunc = max_length

    def encode(self, t):
        self.seen.append(t)
        n = self._lens[len(self.seen) - 1] if len(self.seen) <= len(self._lens) else 3
        return _FakeEnc([101 + i for i in range(n)])


class _FakeIO:
    def __init__(self, name, shape=None):
        self.name = name
        self.shape = shape


class _FakeSess:
    """假 onnx 会话：返回预设 hidden（batch, seq, dims）。"""

    def __init__(self, hidden):
        self._hidden = hidden

    def get_inputs(self):
        return [_FakeIO("input_ids"), _FakeIO("attention_mask"), _FakeIO("token_type_ids")]

    def get_outputs(self):
        return [_FakeIO("last_hidden_state", [None, None, int(self._hidden.shape[-1])])]

    def run(self, _out, _feeds):
        return [self._hidden]


class _FakeResp:
    def __init__(self, payload: bytes):
        self._payload = payload
        self._pos = 0
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n=-1):
        if self._pos >= len(self._payload):
            return b""
        chunk = self._payload[self._pos:self._pos + (n if n and n > 0 else None)]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _install_fake_network(monkeypatch, payloads: dict[str, bytes]) -> list[str]:
    """把 urllib.request.urlopen 换成按 URL 尾段返回假内容的替身。返回已请求 URL 列表。"""
    seen: list[str] = []

    def _fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen.append(url)
        for suffix, payload in payloads.items():
            if url.endswith(suffix):
                return _FakeResp(payload)
        raise RuntimeError(f"测试替身未覆盖的 URL：{url}")

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    return seen


def _make_model_dir(root, name: str, config: dict | None = None):
    """造假模型目录（model.onnx + tokenizer.json [+ config.json]）。"""
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.onnx").write_bytes(b"fake-onnx")
    (d / "tokenizer.json").write_text('{"version":"1.0"}', encoding="utf-8")
    if config is not None:
        import json

        (d / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return d


# ---- pooling / instruction 选择逻辑 ----


def test_style_harrier_by_dirname(tmp_path):
    """目录名含 harrier → last-token pooling + query 指令 + max_length 2048。"""
    from app.services.local_embedding import _resolve_style

    d = _make_model_dir(tmp_path, "harrier-oss-v1-270m")
    style = _resolve_style(d)
    assert style["pooling"] == "last_token"
    assert style["instruct_query"] is True
    assert style["max_length"] == 2048


def test_style_harrier_by_config_json(tmp_path):
    """目录名不含 harrier 但 config.json 命中 → 同样按 Harrier 风格。"""
    from app.services.local_embedding import _resolve_style

    d = _make_model_dir(tmp_path, "my-emb", config={"model_type": "HarrierOss",
                                                    "hidden_size": 640})
    style = _resolve_style(d)
    assert style["pooling"] == "last_token"
    assert style["instruct_query"] is True
    assert style["max_length"] == 2048


def test_style_bge_default_mean(tmp_path):
    """bge 等其他模型 → mean pooling、无指令、max_length 512（位置编码上限）。"""
    from app.services.local_embedding import _resolve_style

    d = _make_model_dir(tmp_path, "bge-small-zh-v1.5",
                        config={"hidden_size": 512, "model_type": "bert"})
    style = _resolve_style(d)
    assert style["pooling"] == "mean"
    assert style["instruct_query"] is False
    assert style["max_length"] == 512


def test_instruction_only_on_query_side(tmp_path):
    """指令前缀只加 query 侧：harrier+query 加；harrier+document、bge+query 均不加。"""
    from app.services.local_embedding import (
        HARRIER_QUERY_TEMPLATE,
        _apply_query_instruction,
        _resolve_style,
    )

    harrier = _resolve_style(_make_model_dir(tmp_path, "harrier-oss-v1-270m"))
    bge = _resolve_style(_make_model_dir(tmp_path, "bge-small-zh-v1.5"))
    texts = ["如何做红烧肉"]

    q = _apply_query_instruction(texts, harrier, is_query=True)
    assert q[0] == HARRIER_QUERY_TEMPLATE.replace("{text}", "如何做红烧肉")
    assert q[0].startswith("Instruct: ") and "\nQuery: 如何做红烧肉" in q[0]

    doc = _apply_query_instruction(texts, harrier, is_query=False)
    assert doc == texts  # document 侧原样

    assert _apply_query_instruction(texts, bge, is_query=True) == texts  # bge 无指令概念


def test_embed_texts_last_token_pooling_math(monkeypatch, tmp_path):
    """last-token pooling 数学正确性：取每序列最后一个非 padding token 的 hidden state + L2 归一。"""
    import numpy as np

    from app.services import local_embedding

    d = _make_model_dir(tmp_path, "harrier-oss-v1-270m")
    tok = _FakeTok(seq_lens=(3, 4))  # 序列 1 只有 3 个有效 token（右侧 padding 1 位）
    hidden = np.zeros((2, 4, 4), dtype=np.float32)
    hidden[0] = [[1, 1, 1, 1], [9, 9, 9, 9], [3, 0, 0, 0], [8, 8, 8, 8]]  # 末位是 padding
    hidden[1] = [[2, 2, 2, 2], [7, 7, 7, 7], [6, 6, 6, 6], [0, 5, 0, 0]]
    monkeypatch.setattr(local_embedding, "_load", lambda _m: {
        "session": _FakeSess(hidden), "tokenizer": tok, "dims": 4,
        "onnx": "model.onnx", "style": local_embedding._resolve_style(d),
    })
    vecs = local_embedding.embed_texts(["甲", "乙"], d)
    # 序列 1 取 index 2（[3,0,0,0]）→ 归一 [1,0,0,0]；序列 2 取 index 3（[0,5,0,0]）→ [0,1,0,0]
    assert np.allclose(vecs[0], [1.0, 0.0, 0.0, 0.0], atol=1e-6)
    assert np.allclose(vecs[1], [0.0, 1.0, 0.0, 0.0], atol=1e-6)
    assert tok.trunc == 2048  # Harrier 放宽到 2048


def test_embed_texts_mean_pooling_for_bge(monkeypatch, tmp_path):
    """bge 仍走 mean pooling（双向兼容：旧模型行为不变）。"""
    import numpy as np

    from app.services import local_embedding

    d = _make_model_dir(tmp_path, "bge-small-zh-v1.5", config={"hidden_size": 4})
    tok = _FakeTok(seq_lens=(3, 4))
    hidden = np.zeros((2, 4, 4), dtype=np.float32)
    hidden[0] = [[1, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0], [9, 9, 9, 9]]  # 末位 padding
    hidden[1] = [[2, 0, 0, 0], [2, 0, 0, 0], [2, 0, 0, 0], [0, 5, 0, 0]]
    monkeypatch.setattr(local_embedding, "_load", lambda _m: {
        "session": _FakeSess(hidden), "tokenizer": tok, "dims": 4,
        "onnx": "model.onnx", "style": local_embedding._resolve_style(d),
    })
    vecs = local_embedding.embed_texts(["甲", "乙"], d)
    expect0 = np.array([1, 0, 0, 0], dtype=np.float32)  # 3 个有效 token 均值方向 [1,0,0,0]
    expect1 = np.array([6, 5, 0, 0], dtype=np.float32)  # (2+2+2, 5)/4 → [1.5,1.25,0,0] 同向 [6,5,0,0]
    expect0 = expect0 / np.linalg.norm(expect0)
    expect1 = expect1 / np.linalg.norm(expect1)
    assert np.allclose(vecs[0], expect0, atol=1e-6)
    assert np.allclose(vecs[1], expect1, atol=1e-6)
    assert tok.trunc == 512  # 旧模型截断上限不变


def test_embed_texts_query_instruction_end_to_end(monkeypatch, tmp_path):
    """embed_texts 全链路：is_query=True 分词器收到带指令文本，False 收到原文。"""
    import numpy as np

    from app.services import local_embedding

    d = _make_model_dir(tmp_path, "harrier-oss-v1-270m")
    hidden = np.zeros((1, 3, 4), dtype=np.float32)
    hidden[0, 2] = [1, 0, 0, 0]

    def _entry():
        return {"session": _FakeSess(hidden), "tokenizer": _FakeTok(seq_lens=(3,)),
                "dims": 4, "onnx": "model.onnx",
                "style": local_embedding._resolve_style(d)}

    tok_q = _FakeTok(seq_lens=(3,))
    monkeypatch.setattr(local_embedding, "_load", lambda _m: {
        **_entry(), "tokenizer": tok_q})
    local_embedding.embed_texts(["红烧肉做法"], d, is_query=True)
    assert tok_q.seen[0].startswith("Instruct: Given a web search query")
    assert tok_q.seen[0].endswith("红烧肉做法")

    tok_doc = _FakeTok(seq_lens=(3,))
    monkeypatch.setattr(local_embedding, "_load", lambda _m: {
        **_entry(), "tokenizer": tok_doc})
    local_embedding.embed_texts(["红烧肉做法"], d, is_query=False)
    assert tok_doc.seen == ["红烧肉做法"]  # document 侧不加指令


# ---- SHA256 校验 ----


def test_verify_sha256_rejects_bad_file(tmp_path):
    """坏文件（校验和不匹配）必须拒绝。"""
    from app.services.model_scan import verify_sha256

    f = tmp_path / "model.onnx"
    f.write_bytes(b"half-download")
    good = hashlib.sha256(b"full-content").hexdigest()
    with pytest.raises(ValueError, match="校验失败"):
        verify_sha256(f, good)


def test_verify_sha256_pass_and_skip(tmp_path):
    """好文件通过；未给校验和（None/空）跳过。"""
    from app.services.model_scan import verify_sha256

    f = tmp_path / "tokens.txt"
    f.write_bytes(b"full-content")
    verify_sha256(f, hashlib.sha256(b"full-content").hexdigest())  # 不抛即通过
    verify_sha256(f, None)  # 清单未给校验和 → 跳过
    verify_sha256(f, "")


# ---- 下载清单 URL 形态（不真下载）----


def test_download_manifest_shape():
    """清单形态：SenseVoice 直下两文件改名落盘；主备源 resolve 直链。

    随包内置策略适配：Embedding 下载清单/下载函数已移除（模型随安装包自带，
    缺失只提示重新解压或自放），仅保留 SenseVoice 误删补救清单。
    """
    from app.services import model_scan as ms

    # SenseVoice：model.int8.onnx 落盘改名 model.onnx（asr.is_sensevoice_ready 口径）
    assert ms.SENSEVOICE_FILES["model.int8.onnx"][0] == "model.onnx"
    assert ms.SENSEVOICE_FILES["tokens.txt"][0] == "tokens.txt"
    assert ms.SENSEVOICE_FILES["model.int8.onnx"][1] == 239233841
    assert ms.SENSEVOICE_FILES["tokens.txt"][1] == 315894

    # 随包内置策略：Embedding 下载清单与下载函数不留死代码
    assert not hasattr(ms, "BUILTIN_EMBEDDING_FILES")
    assert not hasattr(ms, "EMBEDDING_REPO")
    assert not hasattr(ms, "download_builtin_embedding")
    # 内置找料模型目录约定保留（就位检测/扫描用）
    assert ms.BUILTIN_EMBEDDING_NAME == "harrier-oss-v1-270m"

    # URL 形态：hf-mirror 主源 + huggingface.co 备源，resolve/main/ 直链
    for rel in ("model.int8.onnx", "tokens.txt"):
        main, backup = ms._repo_urls(ms.SENSEVOICE_REPO, rel)
        assert main == f"https://hf-mirror.com/{ms.SENSEVOICE_REPO}/resolve/main/{rel}"
        assert backup == f"https://huggingface.co/{ms.SENSEVOICE_REPO}/resolve/main/{rel}"

    # 校验和形态：64 位小写 hex（防半截文件）
    for _landed, _size, sha in ms.SENSEVOICE_FILES.values():
        if sha:
            assert re.fullmatch(r"[0-9a-f]{64}", sha), f"校验和形态不对：{sha}"


# ---- SenseVoice 新源落盘命名（model.int8.onnx → model.onnx）----


MODEL_BYTES = b"fake-int8-onnx"
TOKENS_BYTES = b"tok1\ntok2\n"


def _patch_small_sensevoice_manifest(monkeypatch, sha_ok: bool = True):
    """把 SenseVoice 清单换成测试小文件（含真实校验和，走完整校验闸门）。"""
    from app.services import model_scan as ms

    sha = hashlib.sha256(MODEL_BYTES).hexdigest()
    if not sha_ok:
        sha = "0" * 64  # 故意错误的校验和
    monkeypatch.setattr(ms, "SENSEVOICE_FILES", {
        "model.int8.onnx": ("model.onnx", len(MODEL_BYTES), sha),
        "tokens.txt": ("tokens.txt", len(TOKENS_BYTES), None),
    })


def test_sensevoice_download_lands_model_onnx(monkeypatch, tmp_path):
    """下载两文件后落盘命名：model.int8.onnx → model.onnx + tokens.txt；无 .part 残留。"""
    from app.services import model_scan as ms

    _patch_small_sensevoice_manifest(monkeypatch)
    urls = _install_fake_network(monkeypatch, {
        "model.int8.onnx": MODEL_BYTES,
        "tokens.txt": TOKENS_BYTES,
    })
    result = ms.download_sensevoice(tmp_path, log=None)
    sv = tmp_path / "sensevoice"
    assert "安装完成" in result
    assert (sv / "model.onnx").read_bytes() == MODEL_BYTES  # 改名落盘（is_sensevoice_ready 口径）
    assert (sv / "tokens.txt").read_bytes() == TOKENS_BYTES
    assert not (sv / "model.int8.onnx").exists()  # 原名不落盘
    assert not list(sv.glob("*.part"))  # .part 校验通过才转正，无残留
    # 两文件都走了 hf-mirror 主源直链
    assert any(u.startswith("https://hf-mirror.com/") for u in urls)
    # 就位后重跑跳过（不触网）
    assert "跳过" in ms.download_sensevoice(tmp_path, log=None)


def test_sensevoice_download_bad_sha_rejected(monkeypatch, tmp_path):
    """SHA256 不匹配（半截/篡改文件）→ 拒绝落盘并清理 .part。"""
    from app.services import model_scan as ms

    _patch_small_sensevoice_manifest(monkeypatch, sha_ok=False)
    _install_fake_network(monkeypatch, {
        "model.int8.onnx": MODEL_BYTES,
        "tokens.txt": TOKENS_BYTES,
    })
    with pytest.raises(ValueError, match="校验失败"):
        ms.download_sensevoice(tmp_path, log=None)
    sv = tmp_path / "sensevoice"
    assert not (sv / "model.onnx").exists()
    assert not (sv / "model.int8.onnx").exists()
    assert not list(sv.glob("*.part"))


def test_sensevoice_download_fallback_to_backup_host(monkeypatch, tmp_path):
    """主源失败自动切备源（huggingface.co），仍能落盘。"""
    from app.services import model_scan as ms

    _patch_small_sensevoice_manifest(monkeypatch)
    requested: list[str] = []

    def _fake_urlopen(req, timeout=None):
        url = req.full_url
        requested.append(url)
        if url.startswith("https://hf-mirror.com/"):
            raise RuntimeError("主源不可达")
        for suffix, payload in (("model.int8.onnx", MODEL_BYTES),
                                ("tokens.txt", TOKENS_BYTES)):
            if url.endswith(suffix):
                return _FakeResp(payload)
        raise RuntimeError(f"未覆盖 URL：{url}")

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    ms.download_sensevoice(tmp_path, log=None)
    assert (tmp_path / "sensevoice" / "model.onnx").exists()
    assert any(u.startswith("https://huggingface.co/") for u in requested)


def test_asr_installer_lands_model_onnx(client, monkeypatch, tmp_path):
    """asr_installer 后台线程走新源清单：model.int8.onnx 落盘改名 model.onnx，状态 done。"""
    from app.services import asr as asr_mod
    from app.services import asr_installer, model_scan as ms

    sv_dir = tmp_path / "sensevoice"
    monkeypatch.setattr(asr_mod, "sensevoice_model_dir", lambda: sv_dir)
    _patch_small_sensevoice_manifest(monkeypatch)
    _install_fake_network(monkeypatch, {
        "model.int8.onnx": MODEL_BYTES,
        "tokens.txt": TOKENS_BYTES,
    })
    monkeypatch.setattr(asr_installer, "_state",
                        {"state": "idle", "msg": "", "bytes": 0})
    with client.application.app_context():
        st = asr_installer.start_download()
        # 假网络下载极快：启动瞬间可能已完成，两态都算启动成功
        assert st["state"] in ("downloading", "done")
        for t in threading.enumerate():
            if t.name == "asr-model-dl":
                t.join(timeout=10)
        st = asr_installer.get_state()
    assert st["state"] == "done", st
    assert (sv_dir / "model.onnx").exists()
    assert (sv_dir / "tokens.txt").exists()
    assert not (sv_dir / "model.int8.onnx").exists()
    assert ms.SENSEVOICE_FILES["model.int8.onnx"][0] == "model.onnx"  # 清单口径同源
