# -*- coding: utf-8 -*-
"""BUG-12 回归测试（20261129）：登录会话持久化。

背景：登录 Cookie 原为浏览器会话级（Set-Cookie 无 Expires），window.open 新标签
下载不带有效登录态 → 导出全线 401。修复 = session.permanent=True + 
PERMANENT_SESSION_LIFETIME(30d) 双保险（前端另改 fetch+blob）。

断言口径：
- 密码登录 / 免密登录成功后 Set-Cookie 带 Expires（permanent 的可观测特征）
- 未登录访问下载端点仍 401（鉴权不被本次改动削弱）
"""
from __future__ import annotations

import re

_PASSWORD = "admin123"


def _has_expires(resp) -> bool:
    """从 raw Set-Cookie 头判断是否带 Expires/Max-Age（permanent 特征）。"""
    raw = resp.headers.getlist("Set-Cookie") if hasattr(resp.headers, "getlist") else []
    return any(re.search(r"Expires=|Max-Age=", h) for h in raw)


def test_login_sets_persistent_cookie(client):
    """密码登录成功 → session.permanent=True → Set-Cookie 带 Expires。"""
    import app.api.auth as auth_mod

    auth_mod._login_state.clear()
    r = client.post("/api/auth/login",
                    json={"username": "admin", "password": _PASSWORD})
    assert r.status_code == 200, r.get_json()
    assert _has_expires(r), (
        "登录成功但 Set-Cookie 无 Expires——session.permanent 未生效，"
        "会话仍为浏览器级（BUG-12 复发特征）"
    )


def test_auto_login_sets_persistent_cookie(client):
    """免密登录（local_auto_login=1）→ 同款持久化。"""
    from app.services import settings_service

    settings_service.save({"local_auto_login": "1"})
    try:
        r = client.post("/api/auth/auto-login")
        assert r.status_code == 200, r.get_json()
        assert _has_expires(r), "免密登录未持久化会话（BUG-12 同型遗漏）"
    finally:
        settings_service.save({"local_auto_login": "0"})


def test_download_without_login_still_401(client):
    """未登录访问导出下载仍被拒——会话延长不得削弱鉴权。

    conftest client 默认已登录（fixture :102），先登出再访问；
    unauthorized_handler 返回 HTTP 401 + body code 401（JSON，非重定向 HTML）。
    """
    r = client.post("/api/auth/logout")
    assert r.status_code == 200, r.get_json()
    r = client.get("/api/export/download?path=vkb_20261129_test.zip")
    assert r.status_code == 401, (r.status_code, r.get_json())
    assert r.get_json()["msg"] == "请先登录"
