# -*- coding: utf-8 -*-
"""0.5 密码策略（登录递增锁定）测试。

规则：错 5 次锁 1 分钟；解锁后再错 2 次锁定翻倍（1→2→4→8 分钟封顶）；
响应附 lock 信息（剩余次数/锁定倒计时）；成功登录清零。
"""
from __future__ import annotations


class _FakeTime:
    """可推进的时间桩（auth 模块内 import time，整模块替换）。"""

    def __init__(self, holder: dict):
        self._h = holder

    def time(self) -> float:
        return self._h["t"]


def _login(client, password: str):
    return client.post("/api/auth/login",
                       json={"username": "admin", "password": password}).get_json()


def _fresh_state():
    import app.api.auth as auth_mod

    auth_mod._login_state.clear()


def test_fail_left_countdown(client):
    """前 4 次错不锁，响应提示剩余次数。"""
    _fresh_state()
    for i in range(4):
        r = _login(client, "wrong")
        assert r["code"] == 401, r
        assert r["data"]["locked"] is False
        assert r["data"]["fails_left"] == 4 - i
        assert f"再错 {4 - i} 次" in r["msg"]


def test_lock_at_5_and_correct_password_rejected(client, monkeypatch):
    """第 5 次错锁定 1 分钟；锁定期内正确密码也被拒（倒计时返回）。"""
    import app.api.auth as auth_mod

    _fresh_state()
    fake = {"t": 1_000_000.0}
    monkeypatch.setattr(auth_mod, "time", _FakeTime(fake))
    for _ in range(4):
        _login(client, "wrong")
    r = _login(client, "wrong")
    assert r["code"] == 403
    assert r["data"]["locked"] is True
    assert 55 <= r["data"]["remain"] <= 61, r["data"]
    # 锁定中：正确密码也被拒
    r2 = _login(client, "admin123")
    assert r2["code"] == 403
    assert r2["data"]["locked"] is True
    assert r2["data"]["remain"] > 0
    # 61 秒后解锁，正确密码可登
    fake["t"] += 61
    r3 = _login(client, "admin123")
    assert r3["code"] == 0, r3


def test_lock_doubles_every_2_extra_fails(client, monkeypatch):
    """解锁后再错 2 次锁定翻倍：60 → 120 → 240 → 480 封顶。"""
    import app.api.auth as auth_mod

    _fresh_state()
    fake = {"t": 2_000_000.0}
    monkeypatch.setattr(auth_mod, "time", _FakeTime(fake))

    def fail_n_then_lock(n: int) -> int:
        for _ in range(n - 1):
            _login(client, "wrong")
        return _login(client, "wrong")["data"]["remain"]

    # 第一轮：5 次错 → 60s
    remain = fail_n_then_lock(5)
    assert 55 <= remain <= 61
    fake["t"] += remain + 1
    # 第二轮：再错 2 次 → 120s
    remain = fail_n_then_lock(2)
    assert 115 <= remain <= 121
    fake["t"] += remain + 1
    # 第三轮：再错 2 次 → 240s
    remain = fail_n_then_lock(2)
    assert 235 <= remain <= 241
    fake["t"] += remain + 1
    # 第四轮：再错 2 次 → 480s 封顶
    remain = fail_n_then_lock(2)
    assert 475 <= remain <= 481
    fake["t"] += remain + 1
    # 第五轮：再错 2 次 → 仍 480 封顶（不无限翻倍）
    remain = fail_n_then_lock(2)
    assert 475 <= remain <= 481


def test_success_login_clears_state(client):
    """成功登录清零失败计数。"""
    _fresh_state()
    for _ in range(3):
        _login(client, "wrong")
    r = _login(client, "admin123")
    assert r["code"] == 0
    # 再错 4 次仍不锁（计数已清零）
    import app.api.auth as auth_mod

    assert "admin" not in auth_mod._login_state
    for _ in range(4):
        r2 = _login(client, "wrong")
        assert r2["code"] == 401
        assert r2["data"]["locked"] is False
