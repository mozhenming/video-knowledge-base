# -*- coding: utf-8 -*-
"""SenseVoice 模型包安装器（1.1）：误删补救下载 SenseVoice 模型到 models/sensevoice/。

- 模型已随安装包内置（models/sensevoice/）；本安装器仅供用户误删后重新下载补救
- 下载源：HuggingFace 仓库直下两文件（hf-mirror 主源 / huggingface.co 备源）——
  model.int8.onnx 约 239MB + tokens.txt 约 0.3MB；旧 sherpa-onnx release 的
  tar.bz2 已 404（2026-11 实测），连同解压逻辑一并弃用
- 落盘口径：model.int8.onnx 下载后**改名 model.onnx**（services/asr.py 的
  is_sensevoice_ready 只认 model.onnx + tokens.txt）；与 model_scan.download_sensevoice
  同一清单
- 后台线程下载；状态内存字典（设置页轮询）
- 失败保留重试入口（不清旧文件——部分下载放 .part 临时名，大小/SHA256 校验通过才转正）

R3-B 转写进度可见（bug#1）：状态字典透出下载进度契约
{"state": "idle|downloading|done|error", "received": N, "total": M, "source": "..."}
——received=已下载字节、total=清单总字节、source=实际命中下载来源 URL，
下载中前端可显示「已下载 xMB / 共 yMB」+ 下载来源（状态查询见 GET 端点契约）。
"""
from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

_state: dict = {"state": "idle", "msg": "", "bytes": 0,
                "received": 0, "total": 0, "source": ""}
_lock = threading.Lock()


def start_download() -> dict:
    """启动模型包下载（幂等：下载中不重复启动）。返回当前状态。"""
    with _lock:
        if _state["state"] == "downloading":
            return dict(_state, msg="模型包下载中，请稍候")
        from app.services.asr import is_sensevoice_ready

        if is_sensevoice_ready():
            _state.update(state="done", msg="模型已随包内置；误删可点此重新下载")
            return dict(_state)
        _state.update(state="downloading", msg="开始重新下载 SenseVoice 模型（约 239MB，误删补救）",
                      bytes=0, received=0)
    threading.Thread(target=_worker, daemon=True, name="asr-model-dl").start()
    return dict(_state)


def get_state() -> dict:
    """下载状态（R3-B 契约：state/received/total/source + msg/bytes 向后兼容）。

    state ∈ idle | downloading | done | error；
    received/total 字节（total=0 表示总量未知或未开始）；
    source = 实际命中下载来源 URL（未开始为空）。
    """
    with _lock:
        return dict(_state)  # P3 修（20261119）：读持锁（与 _worker 写互斥）


def _worker() -> None:
    from app.services.asr import is_sensevoice_ready, sensevoice_model_dir
    from app.services.model_scan import SENSEVOICE_FILES, download_sensevoice

    # download_sensevoice 收 models 根目录（内部拼 sensevoice/ 子目录）
    models_root = sensevoice_model_dir().parent
    try:
        total = sum(v[1] or 0 for v in SENSEVOICE_FILES.values())

        def _on_progress(msg: str, received: int, total_bytes: int, source: str) -> None:
            with _lock:  # P3 修（20261119）：写持锁
                _state["bytes"] = received
                _state["received"] = received
                _state["total"] = total_bytes or total
                _state["source"] = source or _state.get("source", "")
                _state["msg"] = msg

        download_sensevoice(models_root, log=None, progress=_on_progress)
        with _lock:  # P3 修（20261119）：写持锁
            if is_sensevoice_ready():
                _state.update(state="done", msg="重新下载完成，SenseVoice 引擎已可用")
            else:
                _state.update(state="error", msg="下载后未找到 model.onnx/tokens.txt，请重试")
        logger.info("SenseVoice 模型安装：%s", _state["msg"])
    except Exception as exc:
        with _lock:  # P3 修（20261119）：写持锁
            _state.update(state="error", msg=f"下载失败：{str(exc)[:120]}——可重试")
        logger.warning("SenseVoice 模型下载失败：%s", exc)
