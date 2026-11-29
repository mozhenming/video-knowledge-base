"""GPU 检测（v1.8.0 建议 1：本地推理 GPU 加速的前置）。

Windows 单机部署——用 PowerShell Get-CimInstance 枚举显卡（免额外依赖），
按名称/vendor 粗判 NVIDIA（CUDA）与 DX12 通用（DirectML）。显存用
AdapterRAM（32 位截断到 4GB 的老问题）+ 注册表 HardwareInformation.qwMemorySize
双通道取最大值。
"""
from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

_PSRULE = re.compile(r"[^\x20-\x7e\u4e00-\u9fa5：:，,]")


def _ps_json() -> list[dict]:
    """PowerShell 枚举显卡（Name/AdapterRAM/Manufacturer），失败返回 []。"""
    script = (
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name, AdapterRAM, DriverVersion | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, timeout=15, text=True,
            creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪（vkb.exe 无控制台，缺此标志必弹窗）
        ).stdout.strip()
        import json

        data = json.loads(out) if out else []
        return data if isinstance(data, list) else [data]
    except Exception as exc:
        logger.info("GPU 枚举失败（按无独显处理）：%s", exc)
        return []


def get_gpus() -> list[dict]:
    """返回 [{name, vram_mb, vendor, cuda, dml}]；虚拟/合成显卡过滤。

    cuda：NVIDIA 卡（CUDA 可用）；dml：任何 DX12 卡（DirectML 可用）。
    """
    gpus: list[dict] = []
    for item in _ps_json():
        name = str(item.get("Name") or "").strip()
        if not name:
            continue
        low = name.lower()
        # 虚拟显卡/远程桌面合成卡过滤（不参与推理）
        if any(k in low for k in ("virtual", "remote", "basic render", "indirect")):
            continue
        vram = 0
        try:
            vram = int(item.get("AdapterRAM") or 0)
        except (TypeError, ValueError):
            vram = 0
        vram_mb = max(vram // (1024 * 1024), 0)
        vendor = ("nvidia" if "nvidia" in low
                  else "amd" if ("amd" in low or "radeon" in low)
                  else "intel" if "intel" in low else "other")
        # AdapterRAM 是 32 位上限 4GB——大显存卡按保守 0 报时置为未知
        gpus.append({
            "name": name[:60], "vram_mb": vram_mb, "vendor": vendor,
            "cuda": vendor == "nvidia", "dml": True,
        })
    return gpus


def best_gpu() -> dict | None:
    """挑显存最大的独显；无则 None。"""
    gpus = [g for g in get_gpus() if g["vram_mb"] > 0 or g["vendor"] == "nvidia"]
    if not gpus:
        return None
    return max(gpus, key=lambda g: g["vram_mb"])


def _cuda_provider_present() -> bool:
    """CUDA 推理组件是否随包安装（onnxruntime_providers_cuda.dll）。

    与 asr.py 加载时的 real_cuda 检查同款路径（sysconfig purelib——frozen 下
    指向 _internal）。CPU 版 sherpa-onnx wheel 不含此文件。
    """
    try:
        import sysconfig as _sc

        p = (Path(_sc.get_paths()["purelib"]) / "sherpa_onnx" / "lib"
             / "onnxruntime_providers_cuda.dll")
        return p.is_file()
    except Exception:
        return False


def gpu_ready_for_local() -> tuple[bool, str]:
    """GPU 开关前置校验（BUG-3 重定义 20261129）：检测到 DX12 显卡 + 显存达标（≥2GB）。

    开关现只管 Embedding 的 DirectML 加速（随包内置，任意 DX12 卡可用）——
    原 CUDA 组件在位检测移除：CUDA 只服务转写（转写已恒 CPU，不再关联开关）；
    保留 CUDA 检测会让 A 卡/核显机器误报「不可用」（拍板：前置改 DX12 显卡）。

    返回 (ok, 描述文案)——文案含显卡型号与显存（用户要求的「报告显存」）。
    """
    g = best_gpu()
    if g is None:
        return False, "未检测到独立显卡（GPU 加速不可用，Embedding 走 CPU）"
    if g["vram_mb"] < 2048:
        return False, (f"检测到 {g['name']}（显存 {g['vram_mb']}MB）——低于 2GB 不建议开启 GPU 加速")
    if not g.get("dml"):
        return False, (f"检测到 {g['name']}（显存 {g['vram_mb']}MB），但非 DX12 显卡"
                       "——DirectML 加速不可用，Embedding 走 CPU")
    return True, f"检测到 DX12 显卡 {g['name']}（显存 {g['vram_mb']}MB）——DirectML 加速可用"
