# -*- coding: utf-8 -*-
"""媒体音频抽取（1.1 ASR 换型配套）：视频 → 16k 单声道 wav。

用 av（PyAV）解码音频轨——无需 ffmpeg 可执行文件（与 asr 抽转写素材同一口径）。
抽不出音轨抛 RuntimeError（调用方按转写失败降级）。
"""
from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def extract_wav_16k(video_path: Path, out_wav: Path) -> Path:
    """从视频/音频文件抽取 16kHz mono PCM wav。

    参数：video_path — 源媒体（mp4/mkv/wav 等 av 可解的容器）
          out_wav — 输出 wav 路径
    返回：out_wav；无音轨/解码失败抛 RuntimeError
    """
    import av
    import numpy as np
    import soundfile as sf

    try:
        with av.open(str(video_path)) as container:
            if not container.streams.audio:
                raise RuntimeError("文件无音频轨")
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
            chunks: list = []
            for frame in container.decode(stream):
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray()  # (1, n) int16
                    chunks.append(arr.reshape(-1))
            for rf in resampler.resample(None):  # 冲刷缓冲
                arr = rf.to_ndarray()
                chunks.append(arr.reshape(-1))
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"音频解码失败：{exc}") from exc

    if not chunks:
        raise RuntimeError("未解码出音频数据")
    pcm = np.concatenate(chunks).astype("float32") / 32768.0
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), pcm, 16000)
    return out_wav
