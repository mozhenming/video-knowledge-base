# -*- coding: utf-8 -*-
"""
封面本地化工具

职责：把远程封面下载到 uploads/covers/（PRD 4.5：避免外链失效）；
     mock/下载失败时用 PIL 生成确定性色块占位图（零外网，保证演示与断网可用）。
"""
from __future__ import annotations

import logging
import random

import httpx

from app.adapters.base import RawVideo
from app.utils.paths import cover_path

logger = logging.getLogger(__name__)

# 色块调色板（柔和背景 + 深色文字对比，占位图可读）
_PALETTE = [
    ((224, 242, 254), (30, 64, 175)),
    ((220, 252, 231), (22, 101, 52)),
    ((254, 243, 199), (146, 64, 14)),
    ((237, 233, 254), (91, 33, 182)),
    ((254, 226, 226), (153, 27, 27)),
    ((207, 250, 254), (21, 94, 117)),
]


def ensure_cover(raw: RawVideo) -> str:
    """确保视频有本地封面：优先下载远程图，失败/无源时生成色块占位。

    参数：raw — 原始视频 DTO
    返回：相对 uploads/ 的路径（如 covers/mock10010000.jpg），供前端 /api/files/covers/ 访问
    """
    target = cover_path(raw.aweme_id, "jpg")
    if target.exists():
        return f"covers/{target.name}"

    if raw.cover_remote_url and not raw.aweme_id.startswith("mock"):
        ok = _download(raw.cover_remote_url, target)
        if ok:
            return f"covers/{target.name}"

    _generate_placeholder(raw, target)
    return f"covers/{target.name}"


def _download(url: str, target) -> bool:
    """下载远程封面（只读 GET；超时 15s；失败返回 False 由调用方降级）。

    大小上限 5MB：URL 来自平台响应，防异常/恶意大响应写满磁盘。
    """
    try:
        resp = httpx.get(
            url,
            timeout=15,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        if resp.status_code == 200 and resp.content and len(resp.content) <= 5 * 1024 * 1024:
            target.write_bytes(resp.content)
            return True
    except Exception as exc:
        logger.info("封面下载失败（降级为占位图）：%s", exc)
    return False


def _generate_placeholder(raw: RawVideo, target) -> None:
    """PIL 生成色块占位封面：底色由 aweme_id 决定（确定性），叠加标题前 2 行文字。"""
    from PIL import Image, ImageDraw

    bg, fg = _PALETTE[hash(raw.aweme_id) % len(_PALETTE)]
    img = Image.new("RGB", (320, 180), bg)
    draw = ImageDraw.Draw(img)
    # 标题截两行绘制（系统字体：微软雅黑，Windows 自带）
    text = (raw.title or raw.aweme_id)[:30]
    line1, line2 = text[:14], text[14:28]
    try:
        from PIL import ImageFont

        font = ImageFont.truetype("msyh.ttc", 18)
    except Exception:
        font = ImageFont.load_default()
    draw.text((14, 50), line1, fill=fg, font=font)
    draw.text((14, 80), line2, fill=fg, font=font)
    draw.text((14, 140), raw.aweme_id[:16], fill=fg, font=font)
    img.save(target, "JPEG", quality=80)
