"""
本地 Embedding 推理（第一轮 B 组：本地轻量模型档）

职责：onnxruntime + tokenizers 跑本地量化 onnx 向量模型（models/embedding/<name>/），
     pooling + L2 归一化（按模型自动选策略，双向兼容）：
     - Harrier 系（harrier-oss-v1-270m 等）：last-token pooling + query 侧官方指令前缀
       （官方 FAQ：query 不加 instruction 会显著掉分；document 侧原样）
     - 其他（bge-small-zh 等）：mean pooling、无指令（Xenova/transformers.js 同口径）

依赖：onnxruntime、tokenizers——faster-whisper 的传递依赖已在 venv（install.bat 显式补装保险）。
模型：*.onnx + tokenizer.json（config.json 可选，维度读取见 model_scan.read_model_dims）。
缓存：会话/分词器按模型目录缓存（单机常驻一个模型，换模型时旧会话释放）。
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def _gpu_enabled() -> bool:
    """本地 GPU 开关读取（BUG-3 重定义 20261129）：只管 Embedding 的 DirectML 加速。

    默认开（未设置视为 1——DirectML 随包内置任意 DX12 显卡可用，拍板批一①）；
    前置=检测到 DX12 显卡（gpu_ready_for_local）。"""
    try:
        from app.services import gpu_info, settings_service

        if (settings_service.get("local_gpu_enabled", "1") or "1") != "1":
            return False
        ok, _ = gpu_info.gpu_ready_for_local()
        return ok
    except Exception:
        return False

_lock = threading.Lock()
_cache: dict[str, dict] = {}  # model_dir → {"session", "tokenizer", "dims", "style"}

# Harrier 系查询侧指令前缀（官方 embedding 用法；document 侧不加）
HARRIER_QUERY_TEMPLATE = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\n"
    "Query: {text}"
)


def _resolve_style(model_dir: Path) -> dict:
    """按模型目录/名字推断 pooling 与指令风格（双向兼容）。

    - 名字或 config.json 含 "harrier" → last-token pooling + query 指令 + max_length 2048
      （Harrier 32K 上下文，2048 是 CPU 语义检索的折中）
    - 其他（bge 等）→ mean pooling、无指令 + max_length 512（位置编码上限，勿放宽）

    返回 {"pooling": "last_token"|"mean", "instruct_query": bool, "max_length": int}。
    """
    import json as _json
    import re as _re
    # 词边界匹配（评审：防 "better-than-harrier-v2" 等子串误判）；命中来源记日志
    _pat = r"(^|[^a-z0-9])harrier([^a-z0-9]|$)"
    if _re.search(_pat, model_dir.name.lower()):
        logger.debug("模型风格判定 harrier（目录名）：%s", model_dir.name)
        return {"pooling": "last_token", "instruct_query": True, "max_length": 2048}
    cfg_file = model_dir / "config.json"
    try:
        if cfg_file.exists():
            data = _json.loads(cfg_file.read_text(encoding="utf-8", errors="ignore"))
            fields = " ".join(str(data.get(k, "")) for k in
                              ("model_type", "architectures", "_name_or_path")).lower()
            # 字段是结构化标识（HarrierOss/harrier_oss 等形态都合法），子串匹配即可；
            # 真 harrier onnx 的 config 无 harrier 字样（model_type=gemma3_text）——
            # 改名目录场景用 Gemma3+640 指纹兜底（Harrier=Gemma3 蒸馏 640 维）
            if "harrier" in fields or ("gemma3" in fields and data.get("hidden_size") == 640):
                logger.debug("模型风格判定 harrier（config 字段）：%s", model_dir.name)
                return {"pooling": "last_token", "instruct_query": True, "max_length": 2048}
    except (OSError, ValueError) as exc:
        logger.debug("读取 config.json 推断模型风格失败：%s", exc)
    return {"pooling": "mean", "instruct_query": False, "max_length": 512}


def _apply_query_instruction(texts: list[str], style: dict, is_query: bool) -> list[str]:
    """查询侧指令前缀：仅 Harrier 系 + is_query=True 时加；document 侧原样。

    （bge 等 mean 模型无指令概念，is_query 与否都不加。）
    """
    if is_query and style.get("instruct_query"):
        return [HARRIER_QUERY_TEMPLATE.replace("{text}", t) for t in texts]
    return texts


class LocalModelError(RuntimeError):
    """本地模型相关错误（message 已是中文可展示文案）。"""


class LocalModelMissingError(LocalModelError):
    """模型未安装（目录/文件缺失）。"""


def _classify_load_error(exc: Exception) -> str:
    """模型加载错误 → 人话分类（R6：不再直出 INVALID_PROTOBUF 等英文尾巴）。

    9.3 铁律「说人话+给动作」：技术细节进日志，用户见中文分类+补救指引。
    """
    logger.warning("本地模型加载失败原文：%s", exc)
    text = str(exc)
    low = text.lower()
    if "invalid_protobuf" in low or "protobuf" in low or "onnx" in low:
        return "本地模型加载失败：模型文件损坏或不兼容（ONNX 解析失败）——请重新下载模型文件"
    if "tokenizer" in low or "expected value" in low or "json" in low:
        return "本地模型加载失败：tokenizer.json 分词器文件损坏——请重新下载模型文件"
    return f"本地模型加载失败：{text[:80]}"


def _load(model_dir: Path) -> dict:
    """加载（或复用缓存的）onnx 会话与分词器。"""
    key = str(model_dir)
    with _lock:
        cached = _cache.get(key)
        if cached is not None:
            return cached
        onnx_name = None
        for cand in ("model.onnx", "model_quantized.onnx", "model_int8.onnx",
                     "model_uint8.onnx", "model_fp16.onnx"):
            if (model_dir / cand).exists():
                onnx_name = cand
                break
        if onnx_name is None:
            found = next(iter(sorted(model_dir.glob("*.onnx"))), None)
            onnx_name = found.name if found else None
        if not onnx_name:
            raise LocalModelMissingError("模型未安装：目录中没有 .onnx 模型文件")
        tok_path = model_dir / "tokenizer.json"
        if not tok_path.exists():
            raise LocalModelMissingError("模型未安装：缺少 tokenizer.json 分词器文件")
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise LocalModelError(
                "本地推理组件缺失（onnxruntime/tokenizers 未安装），请重新运行安装脚本") from exc
        try:
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            # P0-②（20261117）：图优化全开（常量折叠/算子融合等）——免费性能，
            # 语义不变；默认 BASIC 只开基础优化
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            # v1.8.0 GPU 加速（建议 1）：开关开启且 DirectML 可用 → DML 打头、CPU 兜底；
            # DML 会话创建失败自动回退纯 CPU（个别算子不兼容的兜底）
            providers = ["CPUExecutionProvider"]
            if _gpu_enabled():
                try:
                    avail = ort.get_available_providers()
                    if "DmlExecutionProvider" in avail:
                        providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
                except Exception:
                    providers = ["CPUExecutionProvider"]
            try:
                sess = ort.InferenceSession(str(model_dir / onnx_name), opts, providers=providers)
            except Exception:
                if "DmlExecutionProvider" in providers:
                    logger.warning("DML 会话创建失败，回退 CPU 推理")
                    sess = ort.InferenceSession(str(model_dir / onnx_name), opts,
                                                providers=["CPUExecutionProvider"])
                else:
                    raise
            tokenizer = Tokenizer.from_file(str(tok_path))
        except Exception as exc:
            raise LocalModelError(_classify_load_error(exc)) from exc
        # 输出维度：优先取 last_hidden_state/词向量输出的最后一维
        dims = None
        try:
            out_shape = sess.get_outputs()[0].shape
            if out_shape and isinstance(out_shape[-1], int):
                dims = int(out_shape[-1])
        except Exception as exc:
            logger.debug("读取 onnx 输出维度失败，回退 config.json：%s", exc)
            dims = None
        if dims is None:
            from app.services.model_scan import read_model_dims

            dims = read_model_dims(model_dir)
        entry = {"session": sess, "tokenizer": tokenizer, "dims": dims, "onnx": onnx_name,
                 "style": _resolve_style(model_dir)}
        # 换模型场景：只留当前会话（防多模型常驻占内存）
        _cache.clear()
        _cache[key] = entry
        return entry


def resolve_model_dir(name_or_path: str | Path) -> Path:
    """解析模型目录；缺失抛 LocalModelMissingError（中文）。"""
    from app.services.model_scan import resolve_local_model

    raw = str(name_or_path or "").strip()
    if not raw:
        raise LocalModelMissingError("模型未安装：未指定本地模型")
    p = resolve_local_model(raw)
    if p is None:
        raise LocalModelMissingError(
            f"模型未安装：未找到本地模型「{raw[:60]}」（应在 models/embedding/ 下）")
    return p


def embed_texts(texts: list[str], model_dir: str | Path, is_query: bool = False) -> list[list[float]]:
    """本地批量向量化。返回与 texts 等长同序的向量（L2 归一化）。

    pooling/指令按模型自动选择（见 _resolve_style）：
    - Harrier 系：last-token pooling（每序列最后一个非 padding token 的 hidden state），
      query 侧（is_query=True）加官方指令前缀，document 侧原样；max_length 2048
    - 其他（bge 等）：mean pooling、无指令；max_length 512（位置编码上限）

    参数：is_query — True=查询侧（检索问句）；False=文档侧（入库切块）。
    异常：LocalModelMissingError — 模型未安装；LocalModelError — 推理失败。
    """
    if not texts:
        return []
    mdir = resolve_model_dir(model_dir)
    entry = _load(mdir)
    tokenizer = entry["tokenizer"]
    style = entry["style"]
    raw_texts = [t if isinstance(t, str) else str(t) for t in texts]
    raw_texts = _apply_query_instruction(raw_texts, style, is_query)
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=style["max_length"])
    encs = [tokenizer.encode(t) for t in raw_texts]
    import numpy as np

    max_len = max(len(e.ids) for e in encs)
    input_ids = np.zeros((len(encs), max_len), dtype=np.int64)
    attention = np.zeros((len(encs), max_len), dtype=np.int64)
    type_ids = np.zeros((len(encs), max_len), dtype=np.int64)
    for i, e in enumerate(encs):
        n = len(e.ids)
        input_ids[i, :n] = e.ids
        attention[i, :n] = 1
        if e.type_ids:
            type_ids[i, :n] = e.type_ids
    sess = entry["session"]
    feeds = {}
    for inp in sess.get_inputs():
        if inp.name == "input_ids":
            feeds[inp.name] = input_ids
        elif inp.name == "attention_mask":
            feeds[inp.name] = attention
        elif inp.name == "token_type_ids":
            feeds[inp.name] = type_ids
    try:
        outputs = sess.run(None, feeds)
    except Exception as exc:
        raise LocalModelError(f"本地模型推理失败：{str(exc)[:120]}") from exc
    hidden = np.asarray(outputs[0], dtype=np.float32)  # (batch, seq, dims) 或已池化 (batch, dims)
    if hidden.ndim == 2:
        # 模型图内已带 pooling（onnx-community 的 harrier 直接输出 sentence_embedding），
        # 不再二次池化；L2 归一仍在下方统一做（图内已归一则重归一无害）
        pooled = hidden
    elif style["pooling"] == "last_token":
        # 每序列最后一个非 padding token（数组右侧 padding：末位 = 有效长度 - 1）
        last_idx = np.maximum(attention.astype(np.int64).sum(axis=1) - 1, 0)
        pooled = hidden[np.arange(len(encs)), last_idx]
    else:
        mask = attention.astype(np.float32)[:, :, None]
        summed = (hidden * mask).sum(axis=1)
        counts = np.maximum(mask.sum(axis=1), 1e-9)
        pooled = summed / counts
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-9)
    normalized = pooled / norms
    return [row.tolist() for row in normalized]


def probe(model_dir: str | Path) -> dict:
    """本地模型体检：真跑一条短文本。返回 {"ok","dims","latency_ms","message"}（test-embedding 用）。"""
    started = time.time()
    try:
        vecs = embed_texts(["连接测试文本"], model_dir)
        dims = len(vecs[0]) if vecs else 0
        return {"ok": True, "dims": dims,
                "latency_ms": int((time.time() - started) * 1000),
                "message": f"本地模型可用，向量化成功，维度 {dims}"}
    except LocalModelMissingError as exc:
        return {"ok": False, "dims": 0,
                "latency_ms": int((time.time() - started) * 1000),
                "message": f"{exc}——可在设置页下载内置模型"}
    except LocalModelError as exc:
        return {"ok": False, "dims": 0,
                "latency_ms": int((time.time() - started) * 1000),
                "message": str(exc)}
    except Exception as exc:  # 兜底分类
        return {"ok": False, "dims": 0,
                "latency_ms": int((time.time() - started) * 1000),
                "message": f"本地模型测试失败：{str(exc)[:120]}"}


def release() -> None:
    """释放本地模型会话（内存敏感场景手动调用）。"""
    with _lock:
        _cache.clear()
