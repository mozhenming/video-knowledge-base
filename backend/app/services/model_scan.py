"""
模型扫描与内置模型就位检测（第一轮 B 组：双模型内置 + 配置链路）

职责：
1. 扫描 models/ 目录识别 ASR 与本地 Embedding 模型 → GET /api/settings/models 契约数据
   （C 组前端下拉框数据源；维度自动读取：config.json hidden_size 或手工 .meta.json，读不出返回 null）
2. 检索档位明示 retrieval_tier：vector=云端向量 / lite=本地轻量模型 / keyword=仅关键词
   （旧称不再使用；哈希占位向量归 keyword 档）
3. 维度联动：对比向量表实际维度/建档模型与当前配置，给出 need_rebuild 提示
4. 内置模型就位检测入口（install.bat 调用：模型文件随安装包自带，缺失只提示
   「重新解压安装包或自放模型文件」，不再内置下载；SenseVoice 误删补救下载见
   asr_installer / download_sensevoice）

模型目录约定（与 asr_installer 落位一致，ASR 走 settings 的 path_asr_models）：
- models/sensevoice/            SenseVoice ASR（model.onnx + tokens.txt）
- models/models--Systran--*     faster-whisper 缓存
- models/embedding/<name>/      本地 Embedding（*.onnx + tokenizer.json [+ config.json]）

GET /api/settings/models 响应契约（C 组按此实现，勿单方改动）：
{
  "asr":       [{"name": str, "path": str, "dims": null, "ready": bool}],
  "embedding": [{"name": str, "path": str, "dims": int|null, "onnx": str}],
  "retrieval_tier": "vector"|"lite"|"keyword",
  "tier_label": str,          # 中文档位名
  "tier_hint":  str,          # 档位说明
  "target_model": str,        # 当前生效 embedding 模型名（无则空串）
  "target_dims": int|null,    # 当前配置目标维度
  "vector_dims": int|null,    # vec_chunks 表实际维度（无表返回 null）
  "need_rebuild": bool,
  "rebuild_reason": str,      # 需重建原因（无需重建为空串）
  "format_warnings": [str]    # 不支持格式的中文提示（GGUF/PyTorch 等，T48.5 配套修①）
}
"""
from __future__ import annotations

import hashlib
import json
import logging
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

# ---- 内置模型就位检测 + SenseVoice 误删补救下载清单 ----
# （模型文件随安装包自带 models/ 目录，不再内置下载功能；Embedding 模型缺失只提示
#   「重新解压安装包或自放模型文件」，SenseVoice 误删可走 asr_installer 补救下载）

# 下载源：hf-mirror.com（HuggingFace 国内镜像，resolve 直链稳定）主源 / huggingface.co 备源
_HF_MIRROR = "https://hf-mirror.com"
_HF_OFFICIAL = "https://huggingface.co"

# SenseVoice ASR（仅误删补救用）：sherpa-onnx 官方 release 的 tar.bz2 已 404（2026-11 实测）——
# 直下两文件。model.int8.onnx 落盘后改名 model.onnx（services/asr.py 的 is_sensevoice_ready
# 只认 model.onnx + tokens.txt）。清单项：仓库内文件名 → (落盘名, 字节数, sha256 或 None)。
SENSEVOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSEVOICE_FILES = {
    "model.int8.onnx": (
        "model.onnx", 239233841,
        "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    ),
    "tokens.txt": ("tokens.txt", 315894,
                   "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
}

# 内置找料模型目录名（随包自带于 models/embedding/ 下；就位检测与目录约定用）：
# Harrier-OSS-v1-270m int8 ONNX，640 维 / MIT / 32K 上下文，含外部权重分体
# model_quantized.onnx_data（与 model_quantized.onnx 同目录，onnxruntime 自动加载）。
BUILTIN_EMBEDDING_NAME = "harrier-oss-v1-270m"
# 本地 onnx 文件候选名（按优先级；Xenova/手工放置的变体都能识别）
EMBEDDING_ONNX_CANDIDATES = ("model.onnx", "model_quantized.onnx", "model_int8.onnx",
                             "model_uint8.onnx", "model_fp16.onnx")


def _cfg():
    """动态取 config（测试可 patch；禁止模块级绑定）。"""
    from app import config as cfg

    return cfg


def _settings_get(key: str, default: str = "") -> str:
    from app.services import settings_service

    return settings_service.get(key, default)


# ---- 目录约定 ----


def models_root() -> Path:
    """模型根目录（运行时读设置键 path_asr_models，默认 {BASE_DIR}/models）。"""
    from app.services.storage_service import asr_models_dir

    return asr_models_dir()


def embedding_models_dir() -> Path:
    """本地 Embedding 模型根：models/embedding/<name>/。"""
    return models_root() / "embedding"


def sensevoice_dir() -> Path:
    """SenseVoice 模型目录（与 asr.sensevoice_model_dir 同约定）。"""
    return models_root() / "sensevoice"


# ---- 维度读取 ----


def read_model_dims(model_dir: Path) -> int | None:
    """读本地 Embedding 模型向量维度。

    优先 config.json 的 hidden_size（BGE/BERT 系输出维=hidden_size），
    次之手工 .meta.json 的 {"dims": n}；读不出返回 null（契约允许）。
    """
    try:
        cfg_file = model_dir / "config.json"
        if cfg_file.exists():
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            hs = data.get("hidden_size")
            if isinstance(hs, int) and hs > 0:
                return hs
        meta_file = model_dir / ".meta.json"
        if meta_file.exists():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            d = meta.get("dims")
            if isinstance(d, int) and d > 0:
                return d
    except (OSError, ValueError) as exc:
        logger.debug("读取模型维度配置失败：%s", exc)
    return None


# ---- 扫描 ----


def _find_onnx(model_dir: Path) -> str | None:
    """按候选名优先级找 onnx 文件；都没有则取第一个 *.onnx。返回文件名（无则 None）。"""
    for name in EMBEDDING_ONNX_CANDIDATES:
        if (model_dir / name).exists():
            return name
    first = next(iter(sorted(model_dir.glob("*.onnx"))), None)
    return first.name if first else None


# ---- sherpa-onnx 模型族四级判别（20261117 热切换通用性：去硬编码家族名）----


def _model_dir_text(model_dir: Path) -> str:
    """目录的可搜索文本：目录名 + config/meta 文件内容（截断防巨文件）。"""
    parts = [model_dir.name.lower()]
    for cfg_name in ("config.yaml", "config.yml", "config.json", "conf.json",
                     "meta.json", "configuration.json", "preprocessor_config.json"):
        f = model_dir / cfg_name
        if f.is_file():
            try:
                parts.append(f.read_text(encoding="utf-8", errors="ignore")[:4000].lower())
            except OSError:
                pass
    return " ".join(parts)


# 单件模型族识别关键字（②config/③目录名 共用；顺序即优先级——先专有后宽泛）
_SHERPA_SINGLE_KEYWORDS = [
    ("sense_voice", ("sense_voice", "sensevoice", "sense-voice")),
    ("paraformer", ("paraformer",)),
    ("zipformer_ctc", ("zipformer",)),
    ("nemo_ctc", ("nemo", "quartznet", "citri", "stt_en", "stt_zh")),
    ("wenet_ctc", ("wenet",)),
    ("tdnn_ctc", ("tdnn",)),
    ("telespeech_ctc", ("telespeech",)),
    ("dolphin_ctc", ("dolphin",)),
]


def detect_sherpa_family(model_dir: Path) -> str | None:
    """sherpa-onnx 模型族四级判别（任意模型即插即用，不再硬编码 SenseVoice）。

    ① 文件结构（最可靠）→ ② config 内容 → ③ 目录名关键字 → ④ None（调用方报中文错误）。
    返回族名（对应 sherpa_onnx.OfflineRecognizer.from_*）：
    sense_voice / paraformer / transducer / whisper / moonshine /
    nemo_ctc / zipformer_ctc / wenet_ctc / tdnn_ctc / telespeech_ctc / dolphin_ctc
    """
    names = [p.name.lower() for p in model_dir.glob("*.onnx")]
    if not names:
        return None

    def has(kw: str) -> bool:
        return any(kw in n for n in names)

    # ① 文件结构（关键字用词干 encod/decod/preprocess——moonshine 官方包是
    #    encode.int8.onnx/uncached_decode.int8.onnx/preprocess.onnx，非 encoder/decoder）
    if has("encod") and has("decod") and has("joiner"):
        return "transducer"
    if has("encod") and has("decod") and (has("preprocess") or has("uncached")):
        return "moonshine"  # moonshine 四件套（preprocess/encode/uncached_decode/cached_decode）
    if has("encod") and has("decod"):
        # encoder+decoder 双件：whisper vs moonshine_v2 → ②③ 区分
        text = _model_dir_text(model_dir)
        return "moonshine" if "moonshine" in text else "whisper"

    # 单件模型：② config 内容 → ③ 目录名（_model_dir_text 同时含两者，关键字命中即认）
    text = _model_dir_text(model_dir)
    for fam, kws in _SHERPA_SINGLE_KEYWORDS:
        if any(k in text for k in kws):
            return fam
    return None  # ④ 识别不了（调用方给中文引导）


def list_embedding_models() -> list[dict]:
    """扫描本地 Embedding 模型目录。返回 [{name, path, dims, onnx, selected}]。"""
    root = embedding_models_dir()
    out: list[dict] = []
    if not root.is_dir():
        return out
    # selected：设置页下拉选中回填（emb_model_path 优先，兼容旧键 emb_model；收轮协调）
    sel = (_settings_get("emb_model_path", "").strip()
           or _settings_get("emb_model", "").strip())
    for sub in sorted(root.iterdir()):
        if not sub.is_dir():
            continue
        onnx = _find_onnx(sub)
        if not onnx or not (sub / "tokenizer.json").exists():
            continue  # 非完整模型目录（缺 onnx 或分词器）跳过
        out.append({
            "name": sub.name,
            "path": str(sub),
            "dims": read_model_dims(sub),
            "onnx": onnx,
            "selected": bool(sel) and sel in (sub.name, str(sub)),
        })
    return out


def _whisper_dir_complete(sub: Path) -> bool:
    """faster-whisper 目录完整性校验（报告⑮：HF 下载中断残尸不再误列为可用）。

    残尸特征：含 *.incomplete blob（下载中断）或缺 model.bin（权重本体）。
    """
    if not sub.is_dir():
        return False
    if any(sub.rglob("*.incomplete")):
        return False
    return any(sub.rglob("model.bin"))


def whisper_snapshot_dir(name_or_path: str) -> Path | None:
    """把 faster-whisper 模型名/路径解析为实际权重目录（任意布局，20261117 泛化）。

    支持布局（只认含 model.bin 的完整目录，残尸跳过）：
    ① HF 缓存快照：models--*--faster-whisper-<size>*/snapshots/<hash>（不限 Systran 前缀，
      手动下载解压的第三方转换版同样识别）
    ② 平铺目录：models/<name>/model.bin（用户解压即用的放置方式）
    ③ 直接路径：asr_model_path 指了含 model.bin 的目录
    """
    raw = (name_or_path or "").strip()
    if not raw:
        return None
    # ③ 直接路径
    p = Path(raw).expanduser()
    if p.is_dir() and (p / "model.bin").is_file():
        return p
    cache = models_root()
    if not cache.is_dir():
        return None
    # 从名字提取规格（faster-whisper-<size> / models--Systran--faster-whisper-<size>）
    import re as _re

    m = _re.search(r"faster-whisper-([A-Za-z0-9.\-]+)", raw)
    size = m.group(1) if m else raw
    for suf in ("-int8", "-ct2"):  # 量化/转换后缀归并基础规格（deepdml 等命名习惯）
        if size.endswith(suf):
            size = size[: -len(suf)]
    # ① HF 缓存快照（任意前缀）
    for sub in cache.glob(f"models--*faster-whisper-{size}*"):
        snaps_dir = sub / "snapshots"
        if not snaps_dir.is_dir():
            continue
        for snap in sorted(snaps_dir.glob("*")):
            if (snap / "model.bin").is_file():
                return snap
    # ② 平铺目录（faster-whisper-<size> / faster-whisper-<size>-int8 等）
    for sub in sorted(cache.iterdir()):
        if not sub.is_dir() or sub.name.startswith("models--"):
            continue
        if f"faster-whisper-{size}" in sub.name and (sub / "model.bin").is_file():
            return sub
    return None


def list_whisper_models() -> list[dict]:
    """枚举 models/ 下所有可用的 faster-whisper 模型（任意布局，20261117 泛化）。

    返回 [{name, dir, label}]。name 为可存 asr_model_path 的模型名
    （faster-whisper-<size>，-int8 变体归并）；同一规格多个布局只记一次。
    """
    import re as _re

    cache = models_root()
    found: dict[str, Path] = {}
    if not cache.is_dir():
        return []
    # HF 快照布局
    for sub in sorted(cache.iterdir()):
        if not sub.is_dir() or not _whisper_dir_complete(sub):
            continue
        if sub.name.startswith("models--"):
            m = _re.search(r"faster-whisper-([A-Za-z0-9.\-]+?)(?:--.*)?$", sub.name)
            if not m:
                continue
            size = m.group(1)
            for suf in ("-int8", "-ct2"):
                if size.endswith(suf):
                    size = size[: -len(suf)]
            snap = whisper_snapshot_dir(f"faster-whisper-{size}")
            if snap is not None:
                found.setdefault(f"faster-whisper-{size}", snap)
        elif "faster-whisper" in sub.name.lower():
            # 平铺布局：目录名即规格
            name = sub.name
            for suf in ("-int8", "-ct2"):
                if name.endswith(suf):
                    name = name[: -len(suf)]
            found.setdefault(name, sub)
    out = []
    for name in sorted(found):
        out.append({"name": name, "dir": found[name], "label": name})
    return out


def list_asr_models() -> list[dict]:
    """扫描 ASR 模型（20261117 泛化：任意 sherpa-onnx 模型 + 任意 faster-whisper 布局）。

    返回 [{name, path, dims, ready, selected, family, label, hint}]：
    - name：可存 asr_model_path 的模型名（自定义模型=目录名）
    - family：sherpa 族名（sense_voice/paraformer/…）或 "whisper"
    - label：下拉展示文案（P2-8「谁带谁下」：自带/需手动下载 在此说清）
    - hint：补充提示（P0-③ tiny 中文警示等）
    """
    out: list[dict] = []
    sel = _settings_get("asr_model_path", "").strip()  # 设置页下拉选中回填（收轮协调）
    root = models_root()
    if root.is_dir():
        # sherpa 族：任何含 tokens.txt + *.onnx 的子目录（sensevoice 也走这里）
        for sub in sorted(root.iterdir()):
            if not sub.is_dir() or sub.name == "embedding" or sub.name.startswith("models--"):
                continue
            if not (sub / "tokens.txt").exists() or not any(sub.glob("*.onnx")):
                continue
            fam = detect_sherpa_family(sub) or "sense_voice"
            is_sv = sub.name.lower() in ("sensevoice", "sense_voice") or fam == "sense_voice"
            label = ("SenseVoice（安装包自带）" if is_sv
                     else f"{sub.name}（sherpa-onnx·{fam}）")
            hint = "" if is_sv else "第三方 sherpa-onnx 模型：放入即用，选中保存即生效"
            out.append({
                "name": sub.name, "path": str(sub), "dims": None,
                "ready": True, "selected": bool(sel) and sel in (sub.name, str(sub)),
                "family": fam, "label": label, "hint": hint,
            })
    # whisper 族：任意布局（name=faster-whisper-<size>）
    for wm in list_whisper_models():
        name = wm["name"]
        size = name.replace("faster-whisper-", "")
        hint = ("⚠ 中文准确率低（约 80%），仅建议英文短句；中文场景优先 SenseVoice"
                if size == "tiny" else "")
        out.append({
            "name": name, "path": str(wm["dir"]), "dims": None, "ready": True,
            "selected": bool(sel) and sel == name,
            "family": "whisper",
            "label": f"{name}（需手动下载）",
            "hint": hint,
        })
    return out


def resolve_local_model(name_or_path: str) -> Path | None:
    """把名称/路径解析为本地 Embedding 模型目录。

    规则：绝对/相对路径存在 → 直接用；否则按 models/embedding/<name> 匹配。
    解析不到返回 None（视为云端模型名）。
    """
    raw = (name_or_path or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if p.is_dir() and _find_onnx(p):
        return p
    cand = embedding_models_dir() / raw
    if cand.is_dir() and _find_onnx(cand):
        return cand
    return None


# ---- 检索档位（retrieval_tier）----


def current_embedding_target() -> dict:
    """解析当前生效的 Embedding 目标。

    返回 {"kind": "local"|"cloud"|"none", "name": str, "dims": int|None, "path": str|None}
    口径：
    - emb_model_path（设置页下拉）或 emb_model 能解析到本地模型目录 → local（本地优先）
    - local_embed_enabled=1 → 取扫描到的第一个本地模型；没有则 none（提示先装模型）
    - emb_base_url/llm_base_url + emb_model/llm_model 配置 → cloud（云端 API）
    - 其余 → none（检索退 keyword 档）
    """
    emb_model = (_settings_get("emb_model_path", "").strip()
                 or _settings_get("emb_model", "").strip())
    local = resolve_local_model(emb_model) if emb_model else None
    if local is not None:
        return {"kind": "local", "name": local.name, "dims": read_model_dims(local),
                "path": str(local)}
    if _settings_get("local_embed_enabled", "0") == "1":
        found = list_embedding_models()
        if found:
            m = found[0]
            return {"kind": "local", "name": m["name"], "dims": m["dims"], "path": m["path"]}
        return {"kind": "none", "name": "", "dims": None, "path": None}
    base = (_settings_get("emb_base_url", "").strip()
            or _settings_get("llm_base_url", "").strip())
    # 云端模型名只认 emb_model（emb_model_path 是本地路径键，不参与云端命名）
    model = _settings_get("emb_model", "").strip() or _settings_get("llm_model", "").strip()
    if base and model:
        try:
            dims = int(_settings_get("emb_dims", "") or 0) or None
        except ValueError as exc:
            logger.debug("emb_dims 非数字，置空：%s", exc)
            dims = None
        return {"kind": "cloud", "name": model, "dims": dims, "path": None}
    return {"kind": "none", "name": "", "dims": None, "path": None}


_TIER_LABELS = {
    "vector": "云端向量",
    "lite": "本地向量检索（轻量模型）",
    "keyword": "仅关键词",
}
_TIER_HINTS = {
    "vector": "已配置云端 Embedding API——语义向量检索 + 关键词双通道",
    # N22：本地 bge 同样产真实向量——「轻量」不等于非向量，口径明示防误导
    "lite": "已配置本地轻量 Embedding 模型——真实向量语义检索（lite=本地轻量向量档），离线语义检索，零外网、零费用",
    "keyword": "未配置向量模型——检索仅走关键词通道；可下载内置本地模型或配置云端 API",
}


def retrieval_tier() -> tuple[str, str, str]:
    """当前检索档位。返回 (tier, 中文档位名, 提示)。"""
    kind = current_embedding_target()["kind"]
    tier = {"local": "lite", "cloud": "vector"}.get(kind, "keyword")
    return tier, _TIER_LABELS[tier], _TIER_HINTS[tier]


# ---- 向量表维度 / 建档元数据 / 需重建检测 ----


def vector_table_dims() -> int | None:
    """读 vec_chunks 表实际向量维度（解析建表 SQL 的 float[N]）。无表/解析失败返回 None。"""
    from app.services.vector_store import vec_conn

    try:
        with vec_conn() as conn:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'").fetchone()
    except Exception as exc:  # 库未初始化等场景：按「无表」处理
        logger.debug("读取 vec_chunks 表结构失败：%s", exc)
        return None
    if not row or not row[0]:
        return None
    import re

    m = re.search(r"float\[(\d+)\]", row[0] or "")
    return int(m.group(1)) if m else None


def target_dims() -> int | None:
    """当前配置的目标向量维度（与 embedding 写入侧同口径）。"""
    from app.services import vector_store

    target = current_embedding_target()
    if target["kind"] == "local":
        return target["dims"]
    try:
        d = int(_settings_get("emb_dims", "") or 0)
        if d > 0:
            return d
    except ValueError as exc:
        logger.debug("emb_dims 非数字，回退默认维度：%s", exc)
    return vector_store.DEFAULT_DIMS


def vector_meta_path() -> Path:
    """向量建档元数据文件（记录建向量表用的模型/维度/时间，维度联动检测用）。"""
    return Path(_cfg().DATA_DIR) / "vector_meta.json"


def embedding_fingerprint(name: str, pooling: str, instruct_query: bool,
                          dims: int | None) -> str:
    """Embedding 模型身份指纹（P0-① 换模型静默错乱防线，20261117）。

    hash(目录名+pooling+instruct_query+dims)——同名目录换权重/换池化策略/
    换维度都会变指纹；向量库指纹与当前配置不一致 → 停用语义检索+提示重建。
    """
    raw = f"{name}|{pooling}|{int(bool(instruct_query))}|{dims}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def current_embedding_fingerprint() -> str | None:
    """当前生效 Embedding 配置的指纹（本地=目录名+风格+维度；云端=模型名+维度）。"""
    tgt = current_embedding_target()
    if tgt["kind"] == "local":
        try:
            from app.services.local_embedding import _resolve_style

            style = _resolve_style(Path(tgt["path"]))
            return embedding_fingerprint(tgt["name"], style["pooling"],
                                         style["instruct_query"], tgt["dims"])
        except Exception as exc:
            logger.debug("本地模型指纹计算失败：%s", exc)
            return None
    if tgt["kind"] == "cloud":
        return embedding_fingerprint(f"cloud:{tgt['name']}", "api", False, tgt["dims"])
    return None


def read_vector_meta() -> dict:
    try:
        p = vector_meta_path()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        logger.debug("向量建档元数据读取失败：%s", exc)
    return {}


def write_vector_meta(model: str, dims: int | None, tier: str, total: int,
                      failed: int, fingerprint: str | None = None) -> None:
    """全库重建完成后记录建档元数据（need_rebuild 检测的比对基准）。

    fingerprint 缺省时按当前配置自动算（重建收口时配置=建库配置）。
    """
    import time

    p = vector_meta_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({
            "model": model or "",
            "dims": dims,
            "tier": tier,
            "total": total,
            "failed": failed,
            "fingerprint": fingerprint or current_embedding_fingerprint() or "",
            "rebuilt_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("向量建档元数据写入失败：%s", exc)


def need_rebuild_info() -> dict:
    """维度联动：检测配置与已有向量表是否一致。返回 {"need_rebuild","reason"}。

    全新安装修复（20261118）：维度比对不再被「空表」短路——空表+维度不一致恰是
    首启种子向量写入全败后的现场，自动重建（迁移维度）在此时最需要触发；
    旧逻辑空表直接 False → G2 自动配置链写了模型配置却不重建 → 语义检索
    静默降级关键词。空表+维度一致仍然 False（不空转）。
    """
    vec_dims = vector_table_dims()
    tgt = current_embedding_target()
    tgt_dims = target_dims()
    if tgt_dims is not None and vec_dims is not None and tgt_dims != vec_dims:
        return {"need_rebuild": True,
                "reason": f"向量表维度 {vec_dims} 与当前配置 {tgt_dims} 不一致，请重建全库向量"}
    meta = read_vector_meta()
    meta_model = (meta.get("model") or "").strip()
    if meta_model and tgt.get("name") and meta_model != tgt["name"]:
        return {"need_rebuild": True,
                "reason": f"向量表由「{meta_model}」建立，当前配置为「{tgt['name']}」，请重建全库向量"}
    # P0-① 指纹比对（20261117）：模型名相同但权重/池化/指令风格变化（同名换文件、
    # 改目录内容等）——名字比对防不住的静默错乱在此拦截。旧 meta 无指纹字段跳过。
    meta_fp = (meta.get("fingerprint") or "").strip()
    cur_fp = current_embedding_fingerprint()
    if meta_fp and cur_fp and meta_fp != cur_fp:
        return {"need_rebuild": True,
                "reason": "向量库指纹与当前模型不一致（模型文件或池化策略已变化），"
                          "继续检索会命中错乱结果——请重建全库向量"}
    return {"need_rebuild": False, "reason": ""}


# 不支持格式识别（T48.5 配套修①）：产品口径=只支持 ONNX + CTranslate2。
# 检测到 GGUF/GGML/PyTorch/LiteRT 等给中文提示——此前静默跳过，用户对着
# 「不识别」发懵；文案按 9.3 铁律「说人话+给动作」。
_UNSUPPORTED_SUFFIX = {
    ".gguf": "GGUF", ".ggml": "GGML/whisper.cpp", ".tflite": "LiteRT",
    ".safetensors": "PyTorch/SafeTensors", ".pt": "PyTorch",
    ".pth": "PyTorch", ".ckpt": "PyTorch",
}


def _unsupported_label(p: Path) -> str | None:
    """识别不支持的模型格式 → 格式名；支持格式返回 None。"""
    n = p.name.lower()
    if n == "pytorch_model.bin":
        return "PyTorch"
    if n.startswith("ggml-") and n.endswith(".bin"):
        return "GGML/whisper.cpp"
    for suf, label in _UNSUPPORTED_SUFFIX.items():
        if n.endswith(suf):
            return label
    return None


def scan_unsupported_hints() -> list[str]:
    """扫描 models/ 下不支持格式的模型文件 → 中文提示列表（无则空）。"""
    root = models_root()
    if not root.is_dir():
        return []
    hints: list[str] = []
    seen: set[str] = set()

    def _add(f: Path, where: str) -> None:
        label = _unsupported_label(f)
        if label and f.name not in seen:
            seen.add(f.name)
            loc = f"（{where}）" if where else ""
            hints.append(
                f"检测到 {label} 格式模型「{f.name}」{loc}——暂不支持该格式，"
                "请换 ONNX（*.onnx + tokenizer.json）或 CTranslate2（faster-whisper）格式")

    for f in sorted(root.iterdir()):
        if f.is_dir():
            if f.name == "embedding":
                for sub in sorted(f.iterdir()):
                    if sub.is_dir():
                        for g in sorted(sub.iterdir()):
                            if g.is_file():
                                _add(g, f"embedding/{sub.name}")
                    elif sub.is_file():
                        _add(sub, "embedding")
            elif f.name == "sensevoice":
                for g in sorted(f.iterdir()):
                    if g.is_file():
                        _add(g, "sensevoice")
            continue
        _add(f, "")
    return hints


def scan_models() -> dict:
    """GET /api/settings/models 契约数据（字段见模块 docstring）。"""
    tier, label, hint = retrieval_tier()
    tgt = current_embedding_target()
    rebuild = need_rebuild_info()
    return {
        "asr": list_asr_models(),
        "embedding": list_embedding_models(),
        "retrieval_tier": tier,
        "tier_label": label,
        "tier_hint": hint,
        "target_model": tgt.get("name") or "",
        "target_dims": target_dims(),
        "vector_dims": vector_table_dims(),
        "need_rebuild": rebuild["need_rebuild"],
        "rebuild_reason": rebuild["reason"],
        "format_warnings": scan_unsupported_hints(),
        # v1.6.3：维度下拉枚举（512/3072 等按用户拍板补齐；自定义维度前端手输）
        "dims_options": [512, 640, 768, 1024, 1536, 3072],
    }


# ---- 内置模型就位检测（零 Flask 依赖：install.bat 调用）----
# （模型随安装包自带，不做内置下载；SenseVoice 误删补救下载见 download_sensevoice）


def _repo_urls(repo: str, rel: str) -> tuple[str, str]:
    """仓库内文件的下载直链：hf-mirror 主源 + huggingface.co 备源。"""
    return (f"{_HF_MIRROR}/{repo}/resolve/main/{rel}",
            f"{_HF_OFFICIAL}/{repo}/resolve/main/{rel}")


def _sha256_of(path: Path) -> str:
    """计算文件 SHA256（分块读，大文件不吃内存）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path: Path, expected: str | None) -> None:
    """校验文件 SHA256（防半截/篡改文件）；不匹配抛 ValueError（中文）。

    expected 为空（清单未给校验和）时跳过。测试口径：坏文件必须拒绝。
    """
    if not expected:
        return
    actual = _sha256_of(path)
    if actual.lower() != expected.lower():
        raise ValueError(
            f"文件校验失败：{path.name}（SHA256 不匹配，可能下载不完整，请重试）")


def _download_file(urls: str | tuple[str, ...], dest: Path, label: str, log=print,
                   sha256: str | None = None, expected_size: int | None = None,
                   on_bytes=None, on_source=None) -> None:
    """下载单文件到 dest（.part 临时名落盘，大小/SHA256 校验通过才归位；失败保留旧文件）。

    urls：str 或 (主源, 备源...)，依次尝试（主源失败换备源）；
    expected_size/sha256：防半截文件（None 跳过对应校验）；
    on_bytes：可选回调 on_bytes(done, total)（本文件进度，调用方自行累计）；
    on_source：可选回调 on_source(url)——实际命中的下载来源（R3-B 转写进度可见：
    下载来源 URL 透出，主源失败换备源时回调更新为备源）。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / (dest.name + ".part")  # 名称后缀拼接（勿用 with_suffix——多点后缀有坑）
    if isinstance(urls, str):
        urls = (urls,)
    last_exc: Exception | None = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "vkb/1.5"})
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
                if on_source:
                    on_source(url)  # 打通后即报来源（供状态查询透出）
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if on_bytes:
                        on_bytes(done, total)
                    if total and log:
                        log(f"      {label} 下载中 {done * 100 // total}%（{done // 1048576}MB）",
                            end="\r", flush=True)
            break
        except Exception as exc:  # 主源失败换备源（网络/404 均换）
            last_exc = exc
            tmp.unlink(missing_ok=True)
            logger.warning("%s 下载失败（%s）：%s", label, url, exc)
    else:
        raise RuntimeError(f"{label} 下载失败（主备源均不可用）：{str(last_exc)[:120]}")
    # 校验（防半截/篡改）：大小 → SHA256，全部通过才归位 .part → dest
    if expected_size is not None and tmp.stat().st_size != expected_size:
        size = tmp.stat().st_size
        tmp.unlink(missing_ok=True)
        raise ValueError(f"{label} 下载不完整：{size} 字节 ≠ 预期 {expected_size} 字节，请重试")
    try:
        verify_sha256(tmp, sha256)
    except ValueError:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    if log:
        log(f"      {label} 完成（{dest.stat().st_size // 1048576}MB）".ljust(60))


def download_sensevoice(models_dir: Path, log=print, progress=None) -> str:
    """下载并安装 SenseVoice 到 <models_dir>/sensevoice/（直下两文件，约 239MB）。

    与 asr_installer 同一清单/落位口径（model.int8.onnx 落盘改名 model.onnx）；
    已就位则跳过。返回中文结果描述。
    progress：可选回调 progress(msg, received, total, source)——R3-B 转写进度可见：
    received=已下载累计字节、total=清单总字节、source=实际命中下载来源 URL
    （主源失败换备源时更新为备源），设置页下载状态轮询用。
    """
    dest_dir = models_dir / "sensevoice"
    if (dest_dir / "model.onnx").exists() and (dest_dir / "tokens.txt").exists():
        return "SenseVoice 模型包已安装，跳过"
    dest_dir.mkdir(parents=True, exist_ok=True)
    if log:
        log("      开始下载 SenseVoice 模型（直下 model.int8.onnx + tokens.txt，约 239MB）...")
    base_done = 0
    total_known = sum(v[1] or 0 for v in SENSEVOICE_FILES.values())
    src_holder = {"url": ""}  # 实际命中来源（_download_file 的 on_source 回调更新）
    for remote, (dest_name, size, sha) in SENSEVOICE_FILES.items():
        def _on_bytes(done: int, _total: int, _base: int = base_done) -> None:
            if progress:
                msg = f"下载中（{(_base + done) // 1048576}MB / 约 {total_known // 1048576}MB）"
                progress(msg, _base + done, total_known, src_holder["url"])

        def _on_source(url: str) -> None:
            src_holder["url"] = url

        _download_file(_repo_urls(SENSEVOICE_REPO, remote), dest_dir / dest_name,
                       dest_name, log=log, sha256=sha, expected_size=size,
                       on_bytes=_on_bytes, on_source=_on_source)
        base_done += size or dest_dir.joinpath(dest_name).stat().st_size
    if not ((dest_dir / "model.onnx").exists() and (dest_dir / "tokens.txt").exists()):
        raise ValueError("下载后未找到 model.onnx/tokens.txt，请重试")
    return "SenseVoice 模型安装完成"


def _builtin_embedding_ready(models_dir: Path) -> bool:
    """内置找料模型是否就位：models/embedding/ 下存在完整模型目录（onnx + tokenizer.json）。"""
    emb = models_dir / "embedding"
    if not emb.is_dir():
        return False
    for sub in sorted(emb.iterdir()):
        if sub.is_dir() and _find_onnx(sub) and (sub / "tokenizer.json").exists():
            return True
    return False


def cli_check_models(kinds: str = "all", models_dir: str | None = None) -> int:
    """命令行检测入口（install.bat 调用）：检测内置模型是否随包就位，缺失只提示不下载。

    模型文件随安装包自带（models/ 目录）；缺失时提示用户重新解压安装包或自放模型文件。
    参数：kinds — "asr" / "embedding" / "all"
          models_dir — 模型根目录（默认 {BASE_DIR}/models，bat 安装阶段无 DB 用默认）
    返回：0 全部就位；1 有缺失（bat 只警告继续）。
    """
    root = Path(models_dir).expanduser() if models_dir else _cfg().BASE_DIR / "models"
    missing = 0
    kinds = (kinds or "all").strip().lower()
    if kinds in ("asr", "all"):
        sv = root / "sensevoice"
        if (sv / "model.onnx").exists() and (sv / "tokens.txt").exists():
            print("[模型检测] SenseVoice 转写模型已就位 ✓")
        else:
            missing += 1
            print("[模型检测] SenseVoice 转写模型缺失——模型已随包内置，请完整解压安装包"
                  "（models/ 目录随包自带）；误删也可在「设置 → 模型」页重新下载")
    if kinds in ("embedding", "all"):
        if _builtin_embedding_ready(root):
            print(f"[模型检测] 本地向量模型已就位 ✓（{BUILTIN_EMBEDDING_NAME}，640 维）")
        else:
            missing += 1
            print("[模型检测] 本地向量模型缺失——模型已随包内置，请完整解压安装包"
                  "（models/ 目录随包自带）；也可自行放置模型文件到 models/embedding/ 下")
    return 1 if missing else 0


if __name__ == "__main__":  # pragma: no cover - bat 入口
    import sys

    # install.bat 传 "check"（动词）；kinds 只认 asr/embedding/all——非枚举值按 all 处理
    #（评审实证：直接透传 "check" 会两边不命中→检测空转恒返回 0）
    arg = (sys.argv[1] if len(sys.argv) > 1 else "all").strip()
    raise SystemExit(cli_check_models(arg if arg in ("asr", "embedding", "all") else "all"))
