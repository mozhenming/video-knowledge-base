# -*- coding: utf-8 -*-
"""
视图模式服务（v4 条3+7：演示模式 / 正式模式）

职责：全局模式判定（**服务端权威**——前端 localStorage 只是显示同步，
     「演示模式不写磁盘」必须由后端保证）、演示记录识别（双保险）、
     查询过滤辅助。
为什么双保险识别：历史演示数据（seed 的 demo*/mock*）没有 is_demo 字段，
     靠前缀嗅探 + 字段标记并用，回填迁移后字段为主。
"""
from __future__ import annotations

from flask import has_request_context, request

from app.services import settings_service


def is_demo_mode() -> bool:
    """当前是否演示模式（设置键 ui_mode：demo/real）。

    后端权威判定——分类实体目录写盘防线、采集拦截都以此为准。
    """
    return settings_service.get("ui_mode", "demo") != "real"


def is_demo_record(obj) -> bool:
    """判定一条视频/项目是否演示资料（双保险）。

    条件：is_demo 字段=1 或 aweme_id/source_collects_id 前缀为 demo/mock
    （历史数据无字段时前缀嗅探兜底）。
    """
    is_demo = getattr(obj, "is_demo", 0)
    if is_demo:
        return True
    aweme_id = getattr(obj, "aweme_id", "") or ""
    if aweme_id.startswith(("demo", "mock")):
        return True
    collects_id = getattr(obj, "source_collects_id", "") or ""
    return collects_id.startswith("demo")


def want_include_demo() -> bool:
    """请求是否要求包含演示资料（query ?include_demo=1）。

    演示模式下恒包含（演示视图就是要看演示资料）；
    正式模式默认隐藏，显式参数才显示。
    """
    if is_demo_mode():
        return True
    return has_request_context() and request.args.get("include_demo") == "1"


def demo_filter(column):
    """构造演示过滤条件（SQLAlchemy 条件列）。

    用法：query.filter(*demo_filter(VideoCard.is_demo, VideoCard.aweme_id))
    —— 只返回 is_demo=0（正式模式）；演示模式返回空列表条件（全量）。
    """
    from sqlalchemy import or_

    is_demo_col, aweme_col = column
    if want_include_demo():
        return []  # 不过滤
    return [
        or_(
            is_demo_col.is_(None),
            is_demo_col == 0,
        )
        & ~aweme_col.like("demo%")
        & ~aweme_col.like("mock%")
    ]
