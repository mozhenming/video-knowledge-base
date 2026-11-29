# -*- coding: utf-8 -*-
"""
路径工具模块

职责：提供项目内各类文件路径的统一构造函数（封面/导出/数据），并做安全校验。
上下游：被 services/export_service、adapters 采集封面下载、api/files 调用。

安全要点：
- 导出文件下载接口必须经 safe_export_path 校验前缀，防目录穿越（PRD：导出文件仅本人可下载）
- 全程 pathlib + UTF-8，兼容中文路径与含空格路径
"""
from __future__ import annotations

import re
from pathlib import Path

from app.config import COVERS_DIR, DATA_DIR, EXPORTS_DIR


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """清洗用户可控文本，使其可安全用作导出文件名。

    为什么需要：项目名/笔记名等用户输入会被拼进导出文件名，若含
    「..」或 \\ / : 等字符，导出文件会写到 exports/ 目录之外（路径注入）。
    非法字符与「..」统一替换为下划线，并去除首尾的点和空格（Windows 语义）。
    """
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", str(name or ""))
    cleaned = cleaned.replace("..", "_")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned or "未命名"


def cover_path(aweme_id: str, ext: str = "jpg") -> Path:
    """构造本地封面文件路径 uploads/covers/{aweme_id}.{ext}。

    参数：aweme_id — 视频唯一 ID（用作文件名）。理论上仅数字，但字段来自
          平台接口响应，做防御性清洗：非法字符替换，杜绝路径注入
    参数：ext — 图片扩展名
    返回：Path 绝对路径
    """
    # 清洗扩展名，只允许常见图片格式（防路径注入）
    safe_ext = ext.lower().lstrip(".") if ext.lower() in ("jpg", "jpeg", "png", "webp") else "jpg"
    safe_id = re.sub(r"[^A-Za-z0-9_\-]", "_", str(aweme_id or ""))[:64] or "unknown"
    return COVERS_DIR / f"{safe_id}.{safe_ext}"


def export_path(filename: str) -> Path:
    """构造导出文件路径 exports/{filename}（文件名由服务层生成，含时间戳）。"""
    return EXPORTS_DIR / filename


def safe_export_path(user_supplied: str) -> Path | None:
    """校验用户传入的导出文件相对路径是否真实位于 exports/ 目录内。

    防御目录穿越攻击（如 ../../etc/passwd）——下载接口唯一入口校验。
    返回：合法则返回绝对 Path；非法返回 None
    """
    try:
        p = (EXPORTS_DIR / user_supplied).resolve()
        # resolve 后必须仍在 EXPORTS_DIR 之下
        if p.is_relative_to(EXPORTS_DIR.resolve()):
            return p
    except (OSError, ValueError):
        pass
    return None


def data_file(name: str) -> Path:
    """构造数据目录下的文件路径（如 m0_result.json、port 端口文件）。"""
    return DATA_DIR / name
