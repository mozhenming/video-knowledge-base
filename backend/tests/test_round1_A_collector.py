# -*- coding: utf-8 -*-
"""第一轮 A 组回归：采集状态机（D3 报错三分类 / D4 完成判定+续采 / 13 指数退避）。

覆盖：
- D3：validate_cookie_detail 的 reason 分类（missing_auth_keys/rejected=真失效、
  risk_control=风控、network=网络、浏览器占用=占用）——绝不再谎报「登录已失效」
- D4：progress>=total_count 才 success，否则 partial；resume 游标续采补齐缺口；
  完成汇总（成功/失败数+错误分类）
- 13：采集失败重试 30s→60s→120s 指数退避；登录成功后冷却 N 秒再采
"""
from __future__ import annotations

import asyncio
import json

import app as app_pkg
import pytest
from app.extensions import db
from app.models import CollectTask, DouyinAccount


# ---- D3 报错三分类 ----


def test_d3_risk_control_never_reported_as_cookie_lost():
    """D3：风控必须报「风控拦截」，绝不谎报登录失效（文案分类=risk）。"""
    from app.adapters.douyin.collector import Collector
    from app.utils.errors import classify_error

    msg = Collector._classify_validate_failure(
        {"reason": "risk_control", "message": "请求被风控拦截", "suggestion": "稍后重试"}
    )
    assert "风控" in msg
    assert "登录失效" not in msg and "重新扫码" not in msg
    assert classify_error(msg) == "risk"


def test_d3_rejected_reports_cookie_lost():
    """D3：missing_auth_keys/rejected 是真失效——报登录失效引导重登（分类=cookie）。"""
    from app.adapters.douyin.collector import Collector
    from app.utils.errors import classify_error

    for reason in ("missing_auth_keys", "rejected"):
        msg = Collector._classify_validate_failure(
            {"reason": reason, "message": "登录态已过期", "suggestion": "重新登录"}
        )
        assert "登录失效" in msg
        assert classify_error(msg) == "cookie"


def test_d3_network_reported_as_network():
    """D3：network 报网络问题且注明登录态未失效（分类=network）。"""
    from app.adapters.douyin.collector import Collector
    from app.utils.errors import classify_error

    msg = Collector._classify_validate_failure(
        {"reason": "network", "message": "网络请求失败（timeout）", "suggestion": "检查网络"}
    )
    assert "网络" in msg and "登录失效" not in msg
    assert classify_error(msg) == "network"


def test_d3_browser_busy_reported_as_busy():
    """D3：浏览器占用（_ProfileLock/browser_busy）报「浏览器被占用」，不是登录失效。"""
    from app.adapters.douyin.collector import Collector

    msg = Collector._classify_validate_failure(
        {"reason": "risk_control", "message": "请求被风控拦截", "suggestion": ""},
        fallback_error="抖音浏览器 profile 正被另一个采集/登录窗口占用，请先关闭后重试",
    )
    assert "占用" in msg
    assert "登录失效" not in msg


def test_d3_run_pauses_with_classified_risk_error(client, monkeypatch):
    """D3 端到端：校验失败→浏览器兜底不可用→任务 paused 且 last_error 为风控文案。"""
    from app.adapters.douyin import collector as col_mod

    class _FakeClient:
        mock = False

        def validate_cookie_detail(self):
            return {"ok": False, "reason": "risk_control",
                    "message": "请求被风控拦截", "suggestion": "稍后重试"}

        def validate_cookie(self):
            return False

    monkeypatch.setattr(col_mod.Collector, "_load_client", lambda self, task: _FakeClient())
    monkeypatch.setattr(col_mod.Collector, "_try_browser_fallback",
                        lambda self, task: (None, ""))
    monkeypatch.setattr(col_mod.Collector, "_login_cooldown", lambda self, task: None)

    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x", status="pending")
        db.session.add(t)
        db.session.commit()
        tid = t.id
    try:
        with app_pkg._current_app.app_context():
            col_mod.Collector(tid).run()
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert t.status == "paused", "分类失败应暂停（保留数据可续采）"
            assert "风控" in (t.last_error or "")
            assert "登录失效" not in (t.last_error or "")
    finally:
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            if t is not None:
                db.session.delete(t)
                db.session.commit()


# ---- D4 完成判定 + 续采闭环 ----


class _FakeCollectClient:
    """假采集客户端：按游标返回固定页（模拟收藏夹翻页）。"""

    mock = True  # 跳过 Cookie 校验

    def __init__(self, total: int, page_size: int = 10, cut_after_pages: int | None = None):
        from app.adapters.base import CollectsFolder

        self.total = total
        self.page_size = page_size
        self.cut_after_pages = cut_after_pages  # None=正常翻完；N=第 N 页后截断（has_more=0）
        self.folders = [CollectsFolder(collects_id="x", name="测试夹", total_number=total)]
        self.cursors_seen: list[int] = []
        self._pages_served = 0

    async def list_collects(self):
        return self.folders

    async def iter_collect_videos(self, collects_id, max_cursor=0, count=10):
        from app.adapters.base import RawVideo

        self.cursors_seen.append(int(max_cursor))
        self._pages_served += 1
        start = int(max_cursor)
        end = min(start + count, self.total)
        videos = [RawVideo(aweme_id=f"aw{start + i}", title=f"视频{start + i}") for i in range(end - start)]
        has_more = end < self.total
        if self.cut_after_pages is not None and self._pages_served >= self.cut_after_pages:
            has_more = False  # 模拟中途断流：进度不足但翻页结束
        return videos, {"has_more": has_more, "max_cursor": end}


def _make_task(**kw) -> int:
    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x", status="pending", **kw)
        db.session.add(t)
        db.session.commit()
        return t.id


def _drop_task(tid: int) -> None:
    with app_pkg._current_app.app_context():
        t = db.session.get(CollectTask, tid)
        if t is not None:
            db.session.delete(t)
            db.session.commit()


def test_d4_full_progress_is_success(client, monkeypatch):
    """D4：progress>=total_count 才 success（全量采完）。"""
    from app.adapters.douyin import collector as col_mod

    fake = _FakeCollectClient(total=15, page_size=10)
    monkeypatch.setattr(col_mod.Collector, "_load_client", lambda self, task: fake)
    monkeypatch.setattr(col_mod.Collector, "_login_cooldown", lambda self, task: None)

    tid = _make_task(total_count=15)
    try:
        with app_pkg._current_app.app_context():
            col_mod.Collector(tid, ai_level="basic").run()
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert t.status == "success"
            assert t.progress == 15
    finally:
        _drop_task(tid)


def test_d4_short_progress_is_partial_not_success(client, monkeypatch):
    """D4：63 条只采 29 条不许报完成——progress<total 置 partial 并注明可续采。"""
    from app.adapters.douyin import collector as col_mod

    fake = _FakeCollectClient(total=63, page_size=10, cut_after_pages=3)
    monkeypatch.setattr(col_mod.Collector, "_load_client", lambda self, task: fake)
    monkeypatch.setattr(col_mod.Collector, "_login_cooldown", lambda self, task: None)

    tid = _make_task(total_count=63)
    try:
        with app_pkg._current_app.app_context():
            col_mod.Collector(tid, ai_level="basic").run()
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert t.status == "partial", "缺口未补齐必须 partial，绝不 success"
            assert t.progress == 30
            assert "部分完成" in (t.last_error or "")
            cursor = json.loads(t.cursor_state or "{}")
            assert cursor.get("max_cursor") == 30, "游标必须保留（resume 续采不丢断点）"
            assert "summary" in cursor, "完成后应有成功/失败汇总"
            assert cursor["summary"]["ok"] == 30
    finally:
        _drop_task(tid)


def test_d4_resume_completes_the_gap(client, monkeypatch):
    """D4：partial 后 resume 从游标续采补齐缺口，进度累计到 total → success。"""
    from app.adapters.douyin import collector as col_mod

    fake = _FakeCollectClient(total=63, page_size=10, cut_after_pages=3)
    monkeypatch.setattr(col_mod.Collector, "_load_client", lambda self, task: fake)
    monkeypatch.setattr(col_mod.Collector, "_login_cooldown", lambda self, task: None)

    tid = _make_task(total_count=63)
    try:
        with app_pkg._current_app.app_context():
            col_mod.Collector(tid, ai_level="basic").run()
        # 第二段：恢复正常翻页（不截断），从断点续采
        fake2 = _FakeCollectClient(total=63, page_size=10)
        monkeypatch.setattr(col_mod.Collector, "_load_client", lambda self, task: fake2)
        with app_pkg._current_app.app_context():
            col_mod.Collector(tid, ai_level="basic").run(resume=True)
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert fake2.cursors_seen[0] == 30, "续采必须从断点游标继续（游标不丢）"
            assert t.progress == 63
            assert t.status == "success"
    finally:
        _drop_task(tid)


def test_d4_summary_aggregates_ok_failed_and_categories(client):
    """D4：完成汇总聚合成功/失败数与错误分类计数。"""
    from app.adapters.douyin.collector import Collector

    items = [
        {"status": "done", "category": ""},
        {"status": "done", "category": ""},
        {"status": "failed", "category": "risk"},
        {"status": "failed", "category": "network"},
        {"status": "failed", "category": "risk"},
    ]
    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x",
                        items_state=json.dumps(items), progress=5, total_count=5)
        s = Collector._summarize_items(t)
    assert s["ok"] == 2 and s["failed"] == 3
    assert s["categories"] == {"risk": 2, "network": 1}


# ---- 13 指数退避与登录冷却 ----


def test_13_backoff_is_30_60_120(monkeypatch):
    """13：采集失败重试 30s→60s→120s 指数退避（第三次失败中止）。"""
    from app.adapters.douyin import client as client_mod

    sleeps: list[float] = []

    async def fake_sleep(t):
        sleeps.append(t)

    monkeypatch.setattr(client_mod.asyncio, "sleep", fake_sleep)

    c = client_mod.DouyinClient(cookie="sessionid=x")

    async def _fail():
        raise RuntimeError("403 boom")

    with pytest.raises(client_mod.CollectAborted):
        asyncio.run(c._request_with_backoff(_fail))
    assert len(sleeps) == 2, "连续 3 次失败中止：只退避等待 2 次"
    assert 30 <= sleeps[0] < 32, f"第 1 次退避应约 30s，实际 {sleeps[0]}"
    assert 60 <= sleeps[1] < 62, f"第 2 次退避应约 60s，实际 {sleeps[1]}"


def test_13_random_delay_range_kept(client):
    """13：保留 _delay_range() 随机延迟（页间限流不被退避改造覆盖）。"""
    from app.adapters.douyin.collector import Collector

    with app_pkg._current_app.app_context():
        c = Collector(0)
        lo, hi = c._delay_range()
    assert 0 < lo <= hi


def test_13_login_cooldown_waits_after_fresh_login(client, monkeypatch):
    """13：登录成功后冷却 N 秒再采（账号行刚建 → 补足等待）。"""
    import time as time_mod

    from app.adapters.douyin.collector import Collector

    slept: list[float] = []
    monkeypatch.setattr(time_mod, "sleep", lambda t: slept.append(t))

    with app_pkg._current_app.app_context():
        acc = DouyinAccount(user_id=1, cookie_cipher="x", is_active=1)
        db.session.add(acc)
        db.session.flush()
        t = CollectTask(user_id=1, type="collects", target_name="x",
                        account_id=acc.id, status="pending")
        db.session.add(t)
        db.session.commit()
        tid, aid = t.id, acc.id
    try:
        with app_pkg._current_app.app_context():
            Collector(tid)._login_cooldown(db.session.get(CollectTask, tid))
        assert slept and 0 < slept[0] <= 5.5, f"刚登录应冷却等待，实际 {slept}"
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(CollectTask, tid))
            db.session.delete(db.session.get(DouyinAccount, aid))
            db.session.commit()


def test_13_no_cooldown_for_old_login(client, monkeypatch):
    """13：登录已久的常规采集不受冷却影响。"""
    import time as time_mod
    from datetime import datetime, timedelta

    from app.adapters.douyin.collector import Collector

    slept: list[float] = []
    monkeypatch.setattr(time_mod, "sleep", lambda t: slept.append(t))

    with app_pkg._current_app.app_context():
        acc = DouyinAccount(user_id=1, cookie_cipher="x", is_active=1,
                            created_at=datetime.now() - timedelta(hours=2))
        db.session.add(acc)
        db.session.flush()
        t = CollectTask(user_id=1, type="collects", target_name="x",
                        account_id=acc.id, status="pending")
        db.session.add(t)
        db.session.commit()
        tid, aid = t.id, acc.id
    try:
        with app_pkg._current_app.app_context():
            Collector(tid)._login_cooldown(db.session.get(CollectTask, tid))
        assert slept == []
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(CollectTask, tid))
            db.session.delete(db.session.get(DouyinAccount, aid))
            db.session.commit()
