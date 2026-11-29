# -*- coding: utf-8 -*-
"""
上下文工具

职责：安全获取当前 user_id —— 请求上下文内取 session，
     后台线程（仅 app_context）fallback 到默认用户 1（单用户模式语义一致）。
为什么：采集线程/定时任务没有 HTTP 请求，直接访问 flask.session 会抛
     "Working outside of request context"，必须统一走本函数。
"""
from __future__ import annotations

from flask import has_request_context, session

DEFAULT_USER_ID = 1  # 单用户模式：admin 恒为 1


def current_uid() -> int:
    """当前用户 id（线程安全）。"""
    if has_request_context():
        try:
            uid = session.get("user_id")
            return int(uid) if uid else DEFAULT_USER_ID
        except RuntimeError:
            return DEFAULT_USER_ID
    return DEFAULT_USER_ID
