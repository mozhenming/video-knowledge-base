# -*- coding: utf-8 -*-
"""忘记密码（密保重置）回归测试。

背景：v1.4.0 的 `_reset_locked()` 引用了从未定义的 `_LOCK_WINDOW`/
`_LOCK_THRESHOLD`，任何重置请求都 NameError → 500（且零测试覆盖）。
本文件锁住三条：业务提示可达、正确重置可登录、5 次错误后锁定。
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _clear_reset_failures():
    """每个用例清空模块级失败窗口，避免用例间串味。"""
    from app.api import auth

    auth._reset_failures.clear()
    yield
    auth._reset_failures.clear()


def test_reset_password_reaches_business_logic(client):
    """未设置密保 → 返回业务提示（而非 NameError 500）。"""
    r = client.post(
        "/api/auth/reset-password",
        json={"answer": "任意", "new_password": "123456"},
    )
    body = r.get_json()
    assert body["code"] != 500, body
    assert "密保" in body["msg"], body


def test_reset_password_success_and_login(client):
    """正确答案 → 密码重置成功，新密码可登录。"""
    from app.services import settings_service

    settings_service.save({"security_question": "我的问题", "security_answer": "标准答案"})
    r = client.post(
        "/api/auth/reset-password",
        json={"answer": "标准答案", "new_password": "newpass123"},
    )
    assert r.get_json()["code"] == 0, r.get_json()

    fresh = client.application.test_client()
    r2 = fresh.post("/api/auth/login", json={"username": "admin", "password": "newpass123"})
    assert r2.get_json()["code"] == 0, r2.get_json()


def test_reset_password_locked_after_five_failures(client):
    """连续 5 次错误答案后进入 10 分钟锁定；第 6 次即使答案正确也拒绝。"""
    from app.services import settings_service

    settings_service.save({"security_question": "问题", "security_answer": "正确答案"})
    for i in range(5):
        r = client.post(
            "/api/auth/reset-password",
            json={"answer": "错误答案", "new_password": "123456"},
        )
        assert r.get_json()["code"] == 403, (i, r.get_json())

    r = client.post(
        "/api/auth/reset-password",
        json={"answer": "正确答案", "new_password": "123456"},
    )
    body = r.get_json()
    assert body["code"] == 403, body
    assert "次数过多" in body["msg"], body
