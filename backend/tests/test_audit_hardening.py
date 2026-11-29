# -*- coding: utf-8 -*-
"""20261111 健壮性/安全审计回归（资源泄漏 + 逻辑健壮性修复固化）。

覆盖：
- TtlCache：过期即删 + 写入清过期 + 上限 FIFO 淘汰（原裸 dict 无界增长）
- int_param：非法入参 ApiError(400)/默认回落/钳位（原裸 int() 炸 500）
- _prune_login_state：登录失败状态上限淘汰（原无界增长）
"""
from __future__ import annotations

import time


def test_ttl_cache_expiry_and_maxsize():
    from app.utils.cache import TtlCache

    c = TtlCache(ttl=0.05, maxsize=3)
    c.set("a", 1)
    c.set("b", 2)
    assert c.get("a") == 1
    time.sleep(0.06)
    assert c.get("a") is None  # 过期即删
    assert len(c) == 1  # a 已删，b 未 get 仍在
    c.set("c", 3)  # 写入顺带清过期（b 此时已过期）
    assert len(c) == 1
    assert c.get("b") is None
    for i in range(5):
        c.set(f"k{i}", i)
    assert len(c) == 3  # 上限 3
    assert c.get("k0") is None  # 最老 FIFO 被淘汰
    assert c.get("k4") == 4


def test_int_param_contract():
    from app.api.common import int_param
    from app.utils.result import ApiError

    assert int_param("42") == 42
    assert int_param(7.0) == 7
    assert int_param("abc", 7) == 7  # 默认回落（配置读取场景）
    assert int_param(None, 5) == 5
    assert int_param("99", 0, lo=1, hi=50) == 50  # 钳位
    assert int_param("-3", 0, lo=1, hi=50) == 1
    try:
        int_param("abc")  # 无默认：必须 400（原裸 int() 全局兜成 500）
        raise AssertionError("应抛 ApiError")
    except ApiError as exc:
        assert exc.code == 400


def test_login_state_prune():
    from app.api import auth as auth_mod

    old = dict(auth_mod._login_state)
    try:
        auth_mod._login_state.clear()
        now = time.time()
        for i in range(600):
            auth_mod._login_state[f"u{i}"] = {"fails": 1, "locked_until": now - 100}
        auth_mod._prune_login_state()
        assert len(auth_mod._login_state) <= 512
        # 锁定中的条目必须保留（维持锁定强度）
        auth_mod._login_state.clear()
        for i in range(600):
            auth_mod._login_state[f"u{i}"] = {"fails": 1, "locked_until": now - 100}
        auth_mod._login_state["keeper"] = {"fails": 9, "locked_until": now + 300}
        auth_mod._prune_login_state()
        assert "keeper" in auth_mod._login_state
    finally:
        auth_mod._login_state.clear()
        auth_mod._login_state.update(old)
