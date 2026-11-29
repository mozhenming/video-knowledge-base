# -*- coding: utf-8 -*-
"""
本地语音转文字公共模块（1.1 ASR 换型：三引擎架构）

引擎分发（设置 asr_engine）：
- sensevoice（默认）—— sherpa-onnx + SenseVoice-Small（中文错字率显著低于 whisper；
  CPU 包约 254MB，设置页一键下载到 models/sensevoice/）
- whisper —— faster-whisper base int8（约 75MB 自动下载，多语言兜底）
- cloud —— 云 ASR（阿里云 Paraformer，dashscope；默认关、首次开启弹隐私告知）

降级链：主引擎失败/缺模型 → whisper（在位时）→ 云（开启时）→ 空串。
失败一律降级返回空串（调用方按「无文案」处理），绝不向上抛。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

ENGINE_KEY = "asr_engine"                 # sensevoice / whisper / cloud
CLOUD_ENABLED_KEY = "asr_cloud_enabled"   # 默认 0（云 ASR 默认关）
CLOUD_PROVIDER_KEY = "asr_cloud_provider"  # aliyun（dashscope 专用）/ openai_compat
CLOUD_API_KEY_KEY = "asr_cloud_api_key"   # SECRET_KEYS（Fernet）
CLOUD_MODEL_KEY = "asr_cloud_model"       # paraformer-realtime-v2 / SenseVoiceSmall / whisper-large-v3 等
CLOUD_BASE_URL_KEY = "asr_cloud_base_url"  # openai_compat 族的接口根（如 https://api.siliconflow.cn/v1）

ENGINES = ("sensevoice", "whisper", "cloud")
DEFAULT_ENGINE = "sensevoice"

# v1.7.1：转写引擎顺序（用户可调「哪个优先 + 失败降级顺序」）——
# cloud_first=云优先失败回本地（默认：配了云 key 就云打头）；local_first=本地优先失败回云；
# cloud_only/local_only=二选一（等价旧 radio 语义）。官方字幕永远在 ASR 之前（采集层口径）。
CHAIN_KEY = "asr_engine_chain"
CHAIN_DEFAULT = "cloud_first"
CHAIN_CHOICES = ("cloud_first", "local_first", "cloud_only", "local_only")
CHAIN_LABELS = {
    "cloud_first": "云优先（失败回本地）",
    "local_first": "本地优先（失败回云）",
    "cloud_only": "仅云 ASR",
    "local_only": "仅本地模型",
}

WHISPER_LANGS = {"zh", "en", "ja", "ko", "yue"}  # SenseVoice 原生五语种（提示用）

# 云 ASR 厂商模板（v1.7.0 J1：多厂商预制模板+一句话定位——防小白用户无所适从）
CLOUD_TEMPLATES = [
    {
        "name": "阿里云 Paraformer",
        "provider": "aliyun",
        "base_url": "",
        "model": "paraformer-realtime-v2",
        "hint": "中文识别准、带时间轴（dashscope 专用协议）；国内直连，按量计费",
    },
    {
        "name": "硅基流动 SenseVoice",
        "provider": "openai_compat",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "FunAudioLLM/SenseVoiceSmall",
        "hint": "OpenAI 兼容接口、价格低、中文准；无时间轴（整段输出）",
    },
    {
        "name": "Groq Whisper",
        "provider": "openai_compat",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "whisper-large-v3",
        "hint": "速度极快、有免费额度；多语言；无时间轴（整段输出）",
    },
    {
        "name": "OpenAI Whisper",
        "provider": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "model": "whisper-1",
        "hint": "多语言稳定、生态最成熟；需代理；无时间轴（整段输出）",
    },
]

_whisper_model = None
_whisper_model_size = None  # 当前加载的 faster-whisper 缓存键（快照路径@规格@设备）
_sense_model = None
_sense_model_key = None  # sherpa 识别器缓存键（模型路径@族@语种@设备——热切换换载）


class Transcript(str):
    """转写结果（str 子类，附带时间轴 segments）。

    为什么用 str 子类：既有调用点/测试都把返回值当纯文本用（拼接/比较/切片），
    加字段不破坏兼容；需要时间轴时用 getattr(text, "segments", [])。
    segments: [{"text","start_ms","end_ms"}]
    """

    segments: list[dict]

    def __new__(cls, text: str, segments: list[dict] | None = None):
        obj = super().__new__(cls, text or "")
        obj.segments = segments or []
        return obj


def segments_of(text) -> list[dict]:
    """从 transcribe 返回值取时间轴（普通 str/被 mock 的返回值 → 空列表）。"""
    return list(getattr(text, "segments", []) or [])

# 即用即卸：转写结束 _KEEP_WARM 秒后自动释放模型（批量转写期间每次调用重置计时，
# 不反复加载；空闲后卸载——用户红线：ASR 模型不许常驻占内存/CPU）。
_KEEP_WARM_SECONDS = 180
_release_timer = None


def release_models() -> None:
    """释放已加载的 ASR 模型内存（幂等；手动/定时调用）。"""
    global _whisper_model, _whisper_model_size, _sense_model, _sense_model_key, _release_timer
    if _release_timer is not None:
        try:
            _release_timer.cancel()
        except Exception:
            pass
        _release_timer = None
    _whisper_model = None
    _whisper_model_size = None
    _sense_model = None
    _sense_model_key = None
    import gc

    gc.collect()


def _schedule_release() -> None:
    """转写结束后安排延迟卸载（新调用会重置计时——批量场景不反复加载）。"""
    global _release_timer
    import threading

    if _release_timer is not None:
        try:
            _release_timer.cancel()
        except Exception:
            pass
    _release_timer = threading.Timer(_KEEP_WARM_SECONDS, release_models)
    _release_timer.daemon = True
    _release_timer.start()


def _settings_get(key: str, default: str = "") -> str:
    from app.services import settings_service

    return settings_service.get(key, default)


def _asr_models_dir() -> Path:
    from app.services.storage_service import asr_models_dir

    d = asr_models_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- 状态（设置页展示：引擎/模型在位/云 key 在位/提示）----


def sensevoice_model_dir() -> Path:
    return _asr_models_dir() / "sensevoice"


def is_sensevoice_ready() -> bool:
    d = sensevoice_model_dir()
    return (d / "model.onnx").exists() and (d / "tokens.txt").exists()


def is_whisper_ready() -> bool:
    """faster-whisper 就位检测（20261117 泛化：任意布局，不限 Systran/base）。"""
    try:
        from app.services.model_scan import list_whisper_models

        return bool(list_whisper_models())
    except Exception:
        cache = _asr_models_dir()
        return any(cache.glob("*faster-whisper*"))


def active_model_name() -> str:
    """当前应用的本地 ASR 模型名（v1.6.3 设置页「当前应用 <模型名>」状态行）。

    口径：asr_model_path 指名优先（sensevoice / faster-whisper-<size>）；
    未指名按「SenseVoice 就位用 SenseVoice，否则 faster-whisper（默认 base）」。
    """
    raw = (_settings_get("asr_model_path", "") or "").strip()
    if raw:
        if raw.lower() in ("sensevoice", "sense_voice"):
            return "SenseVoice"
        import re as _re

        m = _re.search(r"faster-whisper-([A-Za-z0-9.\-]+)", raw)
        if m:
            size = m.group(1)
            return f"faster-whisper-{size[:-5] if size.endswith('-int8') else size}"
        return raw  # 自定义路径：原样显示（前端可截断）
    if is_sensevoice_ready():
        return "SenseVoice"
    if is_whisper_ready():
        return f"faster-whisper-{whisper_model_size()}"
    return ""


def status() -> dict:
    """ASR 引擎状态（设置页/体检用）。v1.6.3 增强：asr_mode/active_model 供 radio 二选一。"""
    sv = is_sensevoice_ready()
    wh = is_whisper_ready()
    cloud_on = _settings_get(CLOUD_ENABLED_KEY, "0") == "1"
    cloud_key = bool(_settings_get(CLOUD_API_KEY_KEY, ""))
    engine = (_settings_get(ENGINE_KEY, DEFAULT_ENGINE) or DEFAULT_ENGINE).strip()
    if engine not in ENGINES:
        engine = DEFAULT_ENGINE
    ready = {"sensevoice": sv, "whisper": wh,
             "cloud": cloud_on and cloud_key}
    # v1.6.3：ASR 三态——local（本地模型转写）/ cloud（云 ASR）/ off（不转写，未检测到）
    if cloud_on and cloud_key:
        asr_mode = "cloud"
        active = _settings_get(CLOUD_MODEL_KEY, "") or "云 ASR"
    elif sv or wh:
        asr_mode = "local"
        active = active_model_name()
    else:
        asr_mode = "off"
        active = ""
    hint = ""
    if asr_mode == "off":
        hint = ("不转写（未检测到可用引擎）——视频将只入库不生成文案。"
                "可下载 SenseVoice 模型包（约 254MB，CPU 可跑）或配置云 ASR")
    elif not ready.get(engine) and engine != "cloud":
        hint = f"当前引擎（{engine}）不可用，转写时将自动降级到可用引擎"
    elif cloud_on and not cloud_key:
        hint = "云 ASR 已开启但未填 API Key——转写将走本地模型"
    # v1.7.1：当前转写顺序（设置页展示/前端回显）
    mode = (_settings_get(CHAIN_KEY, CHAIN_DEFAULT) or CHAIN_DEFAULT).strip()
    if mode not in CHAIN_CHOICES:
        mode = CHAIN_DEFAULT
    # v1.8.0 补丁（条4/条8）：本地/云双模型名——「当前应用」行同时显示两侧，
    # 按 chain 标注谁先谁后（此前 cloud key 一旦存在 active 恒为云模型名，
    # local_first 档下用户看不到本地在用什么）
    local_name = active_model_name() if (sv or wh) else ""
    cloud_name = _settings_get(CLOUD_MODEL_KEY, "") or "云 ASR"
    # P0-③（20261117）：faster-whisper-tiny 中文警示（英文短句可用，中文错字率高）
    if local_name.startswith("faster-whisper-tiny"):
        warn = "注意：faster-whisper-tiny 中文准确率低（约 80%），仅建议英文短句——中文场景请换 SenseVoice 或更大规格"
        hint = f"{hint}；{warn}" if hint else warn
    return {"engine": engine, "ready": ready, "cloud_enabled": cloud_on,
            "cloud_key_set": cloud_key, "asr_mode": asr_mode,
            "chain": mode, "chain_label": CHAIN_LABELS[mode],
            "active_model": active, "hint": hint,
            "local_model": local_name, "cloud_model": cloud_name}


def test_local_ready() -> dict:
    """本地 ASR 就绪检查（条6 测试连接·本地侧）：不发音频零费用。"""
    sv = is_sensevoice_ready()
    wh = is_whisper_ready()
    if sv or wh:
        name = active_model_name()
        return {"ok": True, "msg": f"本地模型就绪：{name}", "model": name}
    return {"ok": False, "msg": "未检测到本地模型——请在「本地模型管理」确认已安装，或配置云 ASR"}


def test_cloud_connection(profile: dict | None = None) -> dict:
    """云 ASR 测试连接（条6）：生成 1 秒测试音频真转写一次，返回识别文本与耗时。

    与真实转写同协议（aliyun=dashscope 专用 / openai_compat=POST audio/transcriptions），
    能真实验证 Key/模型名/URL 是否可用。测试音频为 1 秒 440Hz 正弦（约 64KB，
    按量计费下费用可忽略）。不抛异常——结果走 {ok, msg} 结构。
    O1：传 profile（{provider,base_url,model,api_key}，api_key 为明文）可测候选配置
    ——配置库行内「测试」按钮用（当前配置 vs 候选配置切之前都能验证）。
    """
    import math
    import struct
    import tempfile
    import time as _t
    import wave as _wave

    if profile:
        api_key = (profile.get("api_key") or "").strip()
        provider = (profile.get("provider") or "aliyun").strip()
        model = profile.get("model") or "paraformer-realtime-v2"
        base_url = (profile.get("base_url") or "").strip().rstrip("/")
    else:
        api_key = _settings_get(CLOUD_API_KEY_KEY, "")
        provider = (_settings_get(CLOUD_PROVIDER_KEY, "aliyun") or "aliyun").strip()
        model = _settings_get(CLOUD_MODEL_KEY, "") or "paraformer-realtime-v2"
        base_url = (_settings_get(CLOUD_BASE_URL_KEY, "") or "").strip().rstrip("/")
    if not api_key:
        return {"ok": False, "msg": "未配置 API Key——请先填写并保存云 ASR 配置"}

    # 1 秒 16kHz 单声道 16bit 正弦 wav（无需 ffmpeg，标准库生成）
    with tempfile.TemporaryDirectory(prefix="vkb_asr_test_") as td:
        wav = Path(td) / "test.wav"
        with _wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 16000)))
                for i in range(16000)))
        t0 = _t.time()
        try:
            if provider == "openai_compat":
                if not base_url:
                    return {"ok": False, "msg": "OpenAI 兼容族需填写 API 地址（Base URL）——请选择厂商模板"}
                import httpx as _hx

                resp = _hx.post(
                    f"{base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": model, "response_format": "json"},
                    files={"file": ("test.wav", wav.read_bytes(), "audio/wav")},
                    timeout=60, trust_env=False)
                if resp.status_code != 200:
                    return {"ok": False, "msg": f"HTTP {resp.status_code}：{resp.text[:160]}"}
                text = (resp.json().get("text") or "").strip()
            else:
                import dashscope

                dashscope.api_key = api_key
                rec = _make_recognition(model, "zh")
                result = rec.call(str(wav))
                if result.status_code != 200:
                    return {"ok": False, "msg": f"调用失败：{getattr(result, 'message', '')[:160]}"}
                text = " ".join((getattr(s, "text", "") or "").strip()
                                for s in getattr(result, "sentence", []) or []).strip()
        except Exception as exc:  # 网络错误/Key 无效等——如实回给用户
            return {"ok": False, "msg": f"测试失败：{exc}"[:200]}
        elapsed = int((_t.time() - t0) * 1000)
        label = "阿里云 Paraformer" if provider == "aliyun" else model
        return {"ok": True, "msg": f"测试通过：{label} 正常响应（{elapsed}ms）",
                "text": text or "（返回空文本——音频为无声正弦波属正常）",
                "elapsed_ms": elapsed}


# ---- 引擎实现 ----


def whisper_model_size() -> str:
    """解析当前应使用的 faster-whisper 规格（tiny/base/small/…，配套修②）。

    取设置 asr_model_path（模型名或路径均可）提取 faster-whisper-<size>；
    未指定/无法识别默认 base（向后兼容）。原先写死 base——用户换
    faster-whisper-small 识别了也不生效，属「声明支持却不支持」缺陷。
    """
    import re

    raw = _settings_get("asr_model_path", "").strip()
    m = re.search(r"faster-whisper-([A-Za-z0-9.\-]+)", raw)
    size = m.group(1) if m else "base"
    for suf in ("-int8", "-ct2"):  # 量化/转换后缀归并基础规格
        if size.endswith(suf):
            size = size[: -len(suf)]
    return size


def _whisper_device() -> tuple[str, str]:
    """faster-whisper 运行设备：恒 cpu/int8。

    BUG-3 修（20261129 拍板）：GPU 开关重定义为「Embedding 模型 GPU 加速（DirectML）」，
    不再关联 ASR——CUDA 组件未随包分发（Windows 源码编译成本），转写 GPU 加速
    暂不提供，长视频用云 ASR（实测 98 分钟约 2 分钟出稿）。"""
    return "cpu", "int8"


def _find_whisper_snapshot(cache: Path, size: str) -> Path | None:
    """找本地 faster-whisper 权重目录（20261117 泛化：任意布局，不限 Systran 前缀）。

    布局支持见 model_scan.whisper_snapshot_dir（HF 快照/平铺/直接路径）；
    只认含 model.bin 的完整目录（残尸跳过）。
    """
    from app.services.model_scan import whisper_snapshot_dir

    return whisper_snapshot_dir(f"faster-whisper-{size}")


def _get_whisper_model():
    """惰性加载 whisper 模型（模块级单例；按 asr_model_path 选模型+GPU 开关选设备，切换换载）。

    产品决策（20261117 用户拍板）：**禁止自动下载**——只认本地已有模型。
    faster-whisper 收到规格名（如 "small"）会从 HF 自动拉（download_root）——
    本函数改为本地快照路径直载，不存在则明确报错引导手动下载（单机应用不联网拉取）。
    """
    global _whisper_model, _whisper_model_size
    from app.services.model_scan import whisper_snapshot_dir

    size = whisper_model_size()
    device, compute = _whisper_device()
    cache_dir = _asr_models_dir()
    raw = (_settings_get("asr_model_path", "") or "").strip()
    # 直接路径/任意布局优先（20261117 泛化），解析不到再按规格名找
    snap = (whisper_snapshot_dir(raw) if raw else None) or _find_whisper_snapshot(cache_dir, size)
    # 缓存键含权重路径（热切换：同名规格换目录/换布局即换载）
    key = f"{snap}@{size}@{device}" if snap else f"missing:{size}@{device}"
    if _whisper_model is None or _whisper_model_size != key:
        # P3 修（20261119）：加载双检锁——并发首载曾各自加载模型双份占存
        import threading

        lock = getattr(_get_whisper_model, "_lock", None)
        if lock is None:
            lock = _get_whisper_model._lock = threading.Lock()
        with lock:
            return _get_whisper_model_locked(key, snap, device, compute, cache_dir, size)
    return _whisper_model


def _get_whisper_model_locked(key, snap, device, compute, cache_dir, size):
    """持锁加载分支（_get_whisper_model 双检锁的内层）。"""
    global _whisper_model, _whisper_model_size
    if _whisper_model is not None and _whisper_model_size == key:
        return _whisper_model
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
            raise RuntimeError(
                "转写引擎未安装（faster-whisper，约 20MB）。请重新运行安装脚本"
                "（install.bat）后即可使用 Whisper 系列模型。") from exc
    if snap is None:
        raise RuntimeError(
            f"faster-whisper-{size} 模型未安装（本产品不自动下载）。"
            f"请手动下载后放入 {cache_dir}（HF 仓库 Systran/faster-whisper-{size}，"
            f"目录含 model.bin）；或在设置页改用已内置的 SenseVoice。"
        )
    # 传本地路径=只加载不下载（faster-whisper 识别目录即直载）
    _whisper_model = WhisperModel(str(snap), device=device, compute_type=compute)
    _whisper_model_size = key
    return _whisper_model


# 长音频分段上限（20261117 实测 bug：24 分钟整段喂 whisper 特征矩阵 178MB OOM、
# SenseVoice 超训练长度空产出）——5 分钟/段逐段转写拼接，段内时间轴加 offset。
_CHUNK_SECONDS = 300


def _read_wav_chunks(wav: Path, seg_seconds: int = _CHUNK_SECONDS):
    """wav → [(offset_ms, ndarray 段)]（末段可短）。"""
    import soundfile as sf

    data, sr = sf.read(str(wav), dtype="float32")
    if getattr(data, "ndim", 1) > 1:
        data = data.mean(axis=1)
    seg_len = sr * seg_seconds
    for start in range(0, len(data), seg_len):
        yield int(start / sr * 1000), data[start:start + seg_len]


def _transcribe_whisper(video_path, language: str | None = None) -> Transcript:
    """faster-whisper 转写（20261117：长音频分段防 OOM，时间轴按段 offset 拼接）。"""
    import tempfile

    from app.services.media_audio import extract_wav_16k

    model = _get_whisper_model()
    out: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="vkb_asr_wav_") as td:
        wav = Path(td) / "a.wav"
        extract_wav_16k(Path(video_path), wav)
        import soundfile as sf

        for offset_ms, chunk in _read_wav_chunks(wav):
            seg_wav = Path(td) / f"s{offset_ms}.wav"
            sf.write(str(seg_wav), chunk, 16000)
            segments, _info = model.transcribe(str(seg_wav), language=language, vad_filter=True)
            for seg in segments:
                text = (seg.text or "").strip()
                if not text:
                    continue
                out.append({
                    "text": text,
                    "start_ms": int(float(seg.start or 0) * 1000) + offset_ms,
                    "end_ms": int(float(seg.end or 0) * 1000) + offset_ms,
                })
    return Transcript("\n".join(x["text"] for x in out), out)


def resolve_local_asr_target() -> tuple[str, object] | None:
    """解析当前本地 ASR 目标（热切换核心：按设置现算，不缓存）。

    返回 ("sherpa", Path) / ("whisper", Path) / None（无可用模型）。
    asr_model_path 指名优先（模型名或路径均可，任意布局）；未指名按
    SenseVoice → whisper 兜底。20261117 泛化：任意 sherpa/faster-whisper 模型即插即用。
    """
    from app.services.model_scan import whisper_snapshot_dir

    raw = (_settings_get("asr_model_path", "") or "").strip()
    root = _asr_models_dir()

    def _sherpa_hit(p: Path) -> bool:
        return p.is_dir() and (p / "tokens.txt").exists() and any(p.glob("*.onnx"))

    if raw:
        p = Path(raw).expanduser()
        if _sherpa_hit(p):
            return ("sherpa", p)
        cand = root / raw
        if _sherpa_hit(cand):
            return ("sherpa", cand)
        snap = whisper_snapshot_dir(raw)
        if snap is not None:
            return ("whisper", snap)
        return None  # 指名但解析不到（模型缺失——调用方给中文引导）
    sv = sensevoice_model_dir()
    if _sherpa_hit(sv):
        return ("sherpa", sv)
    snap = whisper_snapshot_dir("faster-whisper-base")
    if snap is not None:
        return ("whisper", snap)
    return None


def _sherpa_pick_onnx(model_dir: Path, keyword: str | None = None,
                      exclude: tuple[str, ...] = ()) -> str | None:
    """按关键字挑 onnx 文件（encoder/decoder/joiner/preprocessor 等）。

    无关键字取单件优先级（model.onnx > model.int8.onnx > 量化变体 > 第一个）。
    """
    files = sorted(model_dir.glob("*.onnx"))
    if keyword:
        hits = [f for f in files
                if keyword in f.name.lower()
                and not any(e in f.name.lower() for e in exclude)]
        return str(hits[0]) if hits else None
    for cand in ("model.onnx", "model.int8.onnx", "model_quantized.onnx",
                 "model_int8.onnx", "model_uint8.onnx", "model_fp16.onnx"):
        if (model_dir / cand).exists():
            return str(model_dir / cand)
    return str(files[0]) if files else None


def _prepare_cuda_dlls() -> None:
    """CUDA 依赖 dll 搜索路径注册（Windows，20261117 三引擎调试实测）。

    sherpa CUDA 版 onnxruntime_providers_cuda.dll 依赖 nvidia pip 包的
    cublas/cudart 等 dll；onnxruntime 内部 LoadLibrary 走默认搜索=PATH——
    nvidia 的 dll 散在 site-packages/nvidia/*/bin 不在 PATH，不追加则
    Error 126 回退 CPU（实测 add_dll_directory 对其无效，PATH 追加有效）。
    """
    import os
    import sysconfig

    try:
        sp = Path(sysconfig.get_paths()["purelib"])
        bins = [str(sub) for sub in sorted((sp / "nvidia").glob("*/bin")) if sub.is_dir()]
        if bins:
            os.environ["PATH"] = os.pathsep.join([*bins, os.environ.get("PATH", "")])
    except Exception:
        pass


def _probe_feature_dim(onnx_path: str | None) -> int | None:
    """从 onnx 输入 shape 探测 fbank 特征维（20261117 泛化：zh-14M 等是 40 维非默认 80）。

    找输入 shape 里落在 [20,128] 的静态整数维；探测不到返回 None（用 sherpa 默认）。
    """
    if not onnx_path:
        return None
    try:
        import onnxruntime as ort

        sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
        for inp in sess.get_inputs():
            for v in (inp.shape or [])[1:]:
                if isinstance(v, int) and 20 <= v <= 128:
                    return v
    except Exception:
        return None
    return None


def _get_sense_model():
    """惰性加载本地 sherpa-onnx 识别器（20261117 泛化：任意模型按族构造）。

    缓存键=模型路径+族+GPU 态（+whisper 族的语种）——热切换换载无重启。
    模型缺失抛 FileNotFoundError；引擎缺失 RuntimeError（均为中文可展示文案）。
    v1.8.0 GPU：开关开+检测到 N 卡时尝试 provider="cuda"（sherpa 仅 CUDA 路线、
    需 GPU 版 wheel——普通 wheel 传 cuda 会报错，捕获后回退 CPU 构建）。
    """
    global _sense_model, _sense_model_key
    target = resolve_local_asr_target()
    if target is None or target[0] != "sherpa":
        raise FileNotFoundError("本地 ASR 模型未安装")
    d: Path = target[1]
    from app.services.model_scan import detect_sherpa_family

    fam = detect_sherpa_family(d)
    if fam is None:
        raise RuntimeError(
            f"无法识别模型「{d.name}」的类型——支持 sherpa-onnx 系列"
            "（SenseVoice/Paraformer/Zipformer/Whisper/Moonshine/NeMo 等，"
            "目录含 tokens.txt 与 .onnx）；请更换模型或改用 SenseVoice")
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise RuntimeError(
            "转写引擎未安装（sherpa-onnx，约 20MB）。请重新运行安装脚本"
            "（install.bat）后即可使用本地语音识别模型。") from exc
    # BUG-3 修（20261129）：转写恒 CPU——GPU 开关重定义为 Embedding 专用（不再关联 ASR）
    gpu_try = False
    lang = (_settings_get("asr_whisper_language", "") or "zh") if fam == "whisper" else ""
    key = f"{d}@{fam}@{lang}@{'cuda' if gpu_try else 'cpu'}"
    if _sense_model is not None and _sense_model_key == key:
        return _sense_model

    def _build(provider: str):
        tokens = str(d / "tokens.txt")
        common = {"num_threads": 2, "provider": provider}
        # fbank 特征维自动探测（transducer/CTC 族有 feature_dim 参数——
        # zh-14M 等 40 维模型用默认 80 会「invalid dimensions for input: x」）
        fdim = _probe_feature_dim(_sherpa_pick_onnx(d, "encod") or _sherpa_pick_onnx(d))
        if fam == "sense_voice":
            return sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=_sherpa_pick_onnx(d), tokens=tokens,
                use_itn=True, language="auto", **common)
        if fam == "paraformer":
            return sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=_sherpa_pick_onnx(d), tokens=tokens, **common)
        if fam == "transducer":
            kw = dict(common)
            if fdim:
                kw["feature_dim"] = fdim
            return sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=_sherpa_pick_onnx(d, "encod"),
                decoder=_sherpa_pick_onnx(d, "decod", exclude=("uncached",)),
                joiner=_sherpa_pick_onnx(d, "joiner"),
                tokens=tokens, **kw)
        if fam == "whisper":
            return sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=_sherpa_pick_onnx(d, "encod"),
                decoder=_sherpa_pick_onnx(d, "decod"),
                tokens=tokens, language=lang or "zh", task="transcribe", **common)
        if fam == "moonshine":
            return sherpa_onnx.OfflineRecognizer.from_moonshine(
                preprocessor=_sherpa_pick_onnx(d, "preprocess"),
                encoder=_sherpa_pick_onnx(d, "encod", exclude=("uncached",)),
                uncached_decoder=_sherpa_pick_onnx(d, "uncached"),
                cached_decoder=_sherpa_pick_onnx(d, "cached", exclude=("uncached",)),
                tokens=tokens, **common)
        fn = {"nemo_ctc": "from_nemo_ctc", "zipformer_ctc": "from_zipformer_ctc",
              "wenet_ctc": "from_wenet_ctc", "tdnn_ctc": "from_tdnn_ctc",
              "telespeech_ctc": "from_telespeech_ctc",
              "dolphin_ctc": "from_dolphin_ctc"}[fam]
        kw = dict(common)
        if fdim:
            kw["feature_dim"] = fdim
        return getattr(sherpa_onnx.OfflineRecognizer, fn)(
            model=_sherpa_pick_onnx(d), tokens=tokens, **kw)

    if gpu_try:
        try:
            _prepare_cuda_dlls()
            _sense_model = _build("cuda")
            _sense_model_key = key
            # 误报防线（20261117 实测）：CPU 版 onnxruntime 收 provider=cuda 会静默
            # fallback——providers_cuda.dll 不在时不报「已启用 CUDA」
            try:
                import sysconfig as _sc

                cuda_dll = (Path(_sc.get_paths()["purelib"])
                            / "sherpa_onnx" / "lib" / "onnxruntime_providers_cuda.dll")
                real_cuda = cuda_dll.is_file()
            except Exception:
                real_cuda = False
            if real_cuda:
                logger.info("本地 ASR 模型 %s（%s）已启用 CUDA 推理", d.name, fam)
            else:
                logger.info("本地 ASR 模型 %s（%s）已加载（GPU 组件未就位，CPU 推理）",
                            d.name, fam)
            return _sense_model
        except Exception as exc:
            logger.warning("sherpa CUDA 不可用（需 GPU 版 wheel），回退 CPU：%s", str(exc)[:80])
    try:
        _sense_model = _build("cpu")
    except Exception as exc:
        _sense_model = None
        _sense_model_key = None
        raise RuntimeError(
            f"模型「{d.name}」（{fam}）加载失败：{str(exc)[:100]}——"
            "请确认文件完整（未下载中断），或换用 SenseVoice") from exc
    _sense_model_key = key.replace("cuda", "cpu") if gpu_try else key
    logger.info("本地 ASR 模型 %s（%s）已加载", d.name, fam)
    return _sense_model


def _transcribe_sensevoice(video_path) -> Transcript:
    """本地模型转写（20261117 泛化：任意 sherpa 族模型；旧名保留兼容既有调用/测试）。

    sherpa 的 OfflineRecognizer 需要音频文件；视频先抽 16k wav（av 解码，无需 ffmpeg）。
    单段输出不带时间轴 → segments 为空（0.5 已知边界）。
    """
    import tempfile

    from app.services.media_audio import extract_wav_16k

    target = resolve_local_asr_target()
    if target is None:
        raise FileNotFoundError("本地 ASR 模型未安装")
    if target[0] == "whisper":
        return _transcribe_whisper(video_path)
    rec = _get_sense_model()
    with tempfile.TemporaryDirectory(prefix="vkb_asr_wav_") as td:
        wav = Path(td) / "a.wav"
        extract_wav_16k(Path(video_path), wav)
        texts: list[str] = []
        for _offset_ms, chunk in _read_wav_chunks(wav):
            s = rec.create_stream()
            s.accept_waveform(16000, chunk.tolist())
            try:
                rec.decode_stream(s)
            except Exception as exc:
                # R6 说人话：流式模型喂整段会「invalid dimensions」等 onnx 报错——
                # 分类成中文边界提示（技术尾巴进日志）
                logger.warning("sherpa 解码失败原文：%s", exc)
                text = str(exc)
                if "dimension" in text.lower() or "invalid" in text.lower():
                    raise RuntimeError(
                        "该模型为流式模型（按小块实时转写设计），暂不支持离线整段转写——"
                        "请换用离线模型（SenseVoice/Paraformer/Zipformer 非流式版）") from exc
                raise RuntimeError(f"模型转写失败：{text[:100]}") from exc
            t = (s.result.text or "").strip()
            if t:
                texts.append(t)
        return Transcript("".join(texts), [])


def _read_pcm16(wav: Path) -> list[float]:
    """wav → float32 采样列表（sherpa accept_waveform 接口）。"""
    import soundfile as sf

    data, _sr = sf.read(str(wav), dtype="float32")
    if getattr(data, "ndim", 1) > 1:
        data = data.mean(axis=1)
    return data.tolist()


def punctuate_text(text):
    """转写文本 LLM 标点提纯（v1.7.0 I5/I8）：sherpa-onnx 裸推理无标点——LLM 加标点分段。

    开关 asr_llm_punctuate（默认开）；LLM 未配置/失败/超长（>8000 字跳过防 token 爆）
    返回原文不阻断。铁律：只加标点与分段，绝不改写内容（prompt 硬约束+结果长度校验）。
    P1 修（20261118）：同型返回——Transcript 进 Transcript 出，segments 时间轴保留
    （此前 str(text) 降型，单条采集 subtitle_segments 恒空、问答跳时间点全断）。
    """
    _segments = list(getattr(text, "segments", []) or [])
    t = str(text or "").strip()
    if not t or len(t) > 8000:
        return text
    from app.services import settings_service

    if settings_service.get("asr_llm_punctuate", "1") != "1":
        return text
    try:
        from app.services import llm_client

        if not llm_client.is_configured():
            return text
        result = llm_client.chat([{"role": "user", "content":
            "给下面的语音转写文本加标点符号并按语义分段（每段一行）。"
            "铁律：只加标点和换行，一个字都不能增删改写；不要回答、不要解释，只输出处理后的文本。\n\n"
            f"{t}"}], temperature=settings_service.get_float("punc_temperature", 0.1))  # N14：温度分键（默认 0.1 保守不改写）
        out = (result.get("content") or "").strip()
        # B-17 加固（20261125）：铁律=只加标点——清洗标点空白后须与原文一致；
        # 仅查长度下限会被 prompt 回显绕过（回显含原文，长度必然≥原文）。
        # id=140 实锤：LLM 返回「The user wants me to add punctuation…」元描述入库。
        def _norm(s: str) -> str:
            return re.sub(r"[\s，。！？、；：‘’“”（）【】《》,.!?;:\"'()\[\]<>·—…-]", "", s)
        if out and _norm(out) == _norm(t):
            return Transcript(out, segments=_segments) if _segments else out
        # 20261125 二审补：容差分支必须有**上限**——回显注入（英文元描述+原文）长度
        # 远超原文，只查下限会放行（第一分支拒绝后落进来）。0.9~1.1 带宽=仅容忍
        # 全半角/异体字级差异，任何大段附加内容直接拒绝用原文。
        if (out and len(out) >= len(t) * 0.7
                and len(_norm(t)) * 0.9 <= len(_norm(out)) <= len(_norm(t)) * 1.1):
            return Transcript(out, segments=_segments) if _segments else out
        logger.info("标点提纯结果与原文不一致（%s→%s），保留原文", len(t), len(out))
    except Exception as exc:
        logger.info("LLM 标点提纯失败（保留原文）：%s", str(exc)[:80])
    return text


def _strip_speaker_prefix(text: str) -> str:
    """剥离 Diarize 类模型的说话人前缀（v1.7.1）。

    说话人分离模型的 text 形如「1: 你好\\n2: 请讲」——前缀入库会污染文案。
    判据：≥2 行匹配「行首 数字: 空白」才整体剥离（单行「1: 30 开始」这类
    时间/序号巧合不动）；前缀统一替换为空（当前产品不消费 speaker 维度）。
    """
    if not text or "\n" not in text:
        return text
    lines = text.splitlines()
    pat = re.compile(r"^\s*\d{1,3}\s*:\s+")
    hits = sum(1 for ln in lines if pat.match(ln))
    if hits < 2:
        return text
    return "\n".join(pat.sub("", ln) for ln in lines)


def _transcribe_cloud_openai_compat(video_path, language: str | None = None) -> Transcript:
    """云 ASR·OpenAI 兼容族（v1.7.0 J1）：POST /audio/transcriptions multipart。

    覆盖硅基流动/Groq/OpenAI/任意兼容网关。响应优先 verbose_json（带 segments
    时间轴），厂商不支持时降级 json（整段文本无时间轴）。key 缺失/失败抛异常
    （调用方降级链处理）。
    """
    import httpx as _hx

    api_key = _settings_get(CLOUD_API_KEY_KEY, "")
    if not api_key:
        raise RuntimeError("云 ASR 未配置 API Key")
    base_url = (_settings_get(CLOUD_BASE_URL_KEY, "") or "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError("OpenAI 兼容族需填写 API 地址（Base URL）——请在云 ASR 厂商模板中选择")
    model = _settings_get(CLOUD_MODEL_KEY, "") or "whisper-1"

    from app.services.media_audio import extract_wav_16k
    import tempfile

    with tempfile.TemporaryDirectory(prefix="vkb_asr_cloud_") as td:
        wav = Path(td) / "a.wav"
        extract_wav_16k(Path(video_path), wav)
        headers = {"Authorization": f"Bearer {api_key}"}
        last_err = ""
        for resp_fmt in ("verbose_json", "json"):
            try:
                with open(wav, "rb") as f:
                    resp = _hx.post(
                        f"{base_url}/audio/transcriptions",
                        headers=headers,
                        data={"model": model, "response_format": resp_fmt,
                              "language": language} if language else {"model": model,
                                                                     "response_format": resp_fmt},
                        files={"file": ("audio.wav", f, "audio/wav")},
                        timeout=300, trust_env=False)
                if resp.status_code == 400 and "response_format" in resp.text:
                    continue  # 厂商不支持该格式 → 降级下一形态
                if resp.status_code != 200:
                    raise RuntimeError(f"云 ASR HTTP {resp.status_code}：{resp.text[:120]}")
                data = resp.json()
                segs: list[dict] = []
                for seg in data.get("segments") or []:
                    t = (seg.get("text") or "").strip()
                    if not t:
                        continue
                    segs.append({
                        "text": t,
                        "start_ms": int(float(seg.get("start") or 0) * 1000) if seg.get("start") is not None else None,
                        "end_ms": int(float(seg.get("end") or 0) * 1000) if seg.get("end") is not None else None,
                    })
                text = "\n".join(x["text"] for x in segs) if segs else (data.get("text") or "").strip()
                if not text:
                    raise RuntimeError("云 ASR 未产出文案")
                # 审核修（🟡）：segs 各段同步剥离前缀——旧版只清整段 text，
                # 前缀随 segs 入库（subtitle_segments/切块）污染字幕=清洗只做了一半
                pat = re.compile(r"^\s*\d{1,3}\s*:\s+")
                if text.count("\n") >= 1 and sum(1 for ln in text.splitlines() if pat.match(ln)) >= 2:
                    for seg in segs:
                        seg["text"] = pat.sub("", seg["text"] or "")
                return Transcript(_strip_speaker_prefix(text), segs)
            except _hx.HTTPError as exc:
                last_err = f"网络错误：{str(exc)[:100]}"
                continue
        raise RuntimeError(last_err or "云 ASR 调用失败（verbose_json/json 均不支持？）")


def _make_recognition(model: str, language: str = "zh"):
    """构造 DashScope Recognition（1.x/2.x 兼容，20261117 三引擎调试）。

    dashscope 2.x 的 __init__ 强制 callback 参数（1.x 无此参数）——
    此前 2.x 下构造必炸 TypeError，云 ASR（阿里 Paraformer）整体不可用。
    call(file) 同步转写两版都有；2.x 内部流式推帧，无 16MB 单文件限制。
    """
    from dashscope.audio.asr import Recognition, RecognitionCallback

    kwargs = {"model": model, "format": "wav", "sample_rate": 16000,
              "language_hints": (language or "zh",)}
    try:
        return Recognition(callback=RecognitionCallback(), **kwargs)
    except TypeError:  # 1.x 无 callback 参数
        return Recognition(**kwargs)


def _transcribe_cloud(video_path, language: str | None = None) -> Transcript:
    """云 ASR 分发（v1.7.0 J1）：按 provider 路由 aliyun（dashscope）/ openai_compat。

    aliyun：Paraformer 的 sentence 带 begin_time/end_time（毫秒）→ 保留时间轴。
    key 缺失/失败抛异常（调用方降级）。
    """
    provider = (_settings_get(CLOUD_PROVIDER_KEY, "aliyun") or "aliyun").strip()
    if provider == "openai_compat":
        return _transcribe_cloud_openai_compat(video_path, language)
    api_key = _settings_get(CLOUD_API_KEY_KEY, "")
    if not api_key:
        raise RuntimeError("云 ASR 未配置 API Key")
    import dashscope

    dashscope.api_key = api_key
    model = _settings_get(CLOUD_MODEL_KEY, "") or "paraformer-realtime-v2"
    rec = _make_recognition(model, language or "zh")
    from app.services.media_audio import extract_wav_16k

    import tempfile

    with tempfile.TemporaryDirectory(prefix="vkb_asr_cloud_") as td:
        wav = Path(td) / "a.wav"
        extract_wav_16k(Path(video_path), wav)
        result = rec.call(str(wav))
        if result.status_code != 200:
            raise RuntimeError(f"云 ASR 调用失败：{result.message}")
        segs: list[dict] = []
        for sentence in getattr(result, "sentence", []) or []:
            t = (getattr(sentence, "text", "") or "").strip()
            if not t:
                continue
            begin = getattr(sentence, "begin_time", None)
            if begin is None:
                begin = getattr(sentence, "start_time", None)
            end = getattr(sentence, "end_time", None)
            segs.append({
                "text": t,
                "start_ms": int(begin) if begin is not None else None,
                "end_ms": int(end) if end is not None else None,
            })
        return Transcript("\n".join(x["text"] for x in segs), segs)


# ---- 统一入口（带降级链）----


def _engine_chain() -> list[str]:
    """v1.7.1：按 asr_engine_chain 设置计算引擎尝试顺序（用户可调优先+降级）。

    cloud_first=云→本地主引擎→whisper；local_first=本地主引擎→whisper→云；
    cloud_only/local_only=二选一。云未启用时 cloud 一律剔除；cloud_only 但云
    未启用→防呆回退本地链（顺序内剔除后仍会得到本地链）。
    """
    cloud_on = _settings_get(CLOUD_ENABLED_KEY, "0") == "1"
    engine = (_settings_get(ENGINE_KEY, DEFAULT_ENGINE) or DEFAULT_ENGINE).strip()
    if engine not in ENGINES or engine == "cloud":
        # 本地主引擎必须是本地引擎（cloud 作为主引擎的旧口径由 chain 接管）
        engine = DEFAULT_ENGINE
    mode = (_settings_get(CHAIN_KEY, CHAIN_DEFAULT) or CHAIN_DEFAULT).strip()
    if mode not in CHAIN_CHOICES:
        mode = CHAIN_DEFAULT
    if mode == "cloud_first":
        order = ["cloud", engine, "whisper"]
    elif mode == "local_first":
        order = [engine, "whisper", "cloud"]
    elif mode == "cloud_only":
        order = ["cloud"] if cloud_on else [engine, "whisper"]
    else:  # local_only
        order = [engine, "whisper"]
    # 审核修（🟢）：engine=whisper 时链为 ["cloud","whisper","whisper"]——去重防白试两次
    return [e for e in dict.fromkeys(order) if e != "cloud" or cloud_on]


def transcribe(video_path, language: str | None = None, force: str | None = None) -> Transcript:
    """视频语音转文字（按 asr_engine_chain 顺序分发 + 自动降级）。

    v1.7.1：顺序用户可调（云优先/本地优先/仅云/仅本地），默认云优先——
    配了云 key 就云打头，失败逐级降级；官方字幕永远在 ASR 之前（采集层口径）。
    参数：language — 语种提示；None=自动检测（SenseVoice 用 auto）；
          force — B-20（20261125）重转写指定引擎：None=按链路 / "local"=只走本地
                  （sensevoice→whisper）/ "cloud"=只走云——用户要绕过垃圾字幕/指定引擎。
    返回：Transcript（str 子类，纯文本 + .segments 时间轴）；全链失败降级空串。
    """
    chain = _engine_chain()
    if force == "local":
        chain = [e for e in chain if e != "cloud"]
    elif force == "cloud":
        # 20261125 二审修：用户显式指定云——云未启用/失败就报错走空，**绝不静默
        # 回落本地链**（选云得本地=违背意图，E5 静默降级同型）。未启用场景由
        # _transcribe_for_card 先行拦截给中文引导。
        chain = ["cloud"]
    for e in chain:
        try:
            if e == "sensevoice":
                text = _transcribe_sensevoice(video_path)
            elif e == "cloud":
                text = _transcribe_cloud(video_path, language)
            else:
                text = _transcribe_whisper(video_path, language)
            if str(text).strip():
                _schedule_release()  # 即用即卸：空闲后释放模型，不常驻占内存
                # 测试/第三方替身可能返回普通 str → 统一包成 Transcript
                return text if isinstance(text, Transcript) else Transcript(str(text), [])
            logger.info("引擎 %s 无产出，尝试下一引擎", e)
        except Exception as exc:
            logger.info("引擎 %s 失败（降级下一引擎）：%s", e, str(exc)[:120])
    _schedule_release()
    return Transcript("", [])
