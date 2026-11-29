# -*- coding: utf-8 -*-
"""评审挖出的暗病：f2 crawler 层 detail 返回顶层壳 {aweme_detail, status_code}。

此前 get_video_detail 直接把壳喂 parse_detail——壳上无 aweme_id → 恒 None，
抖音单条入库在真实链路从未通过（mock 测试的 item 形态掩盖了它）。
"""
from __future__ import annotations

import asyncio

from app.adapters.douyin.client import DouyinClient


def _client() -> DouyinClient:
    return DouyinClient("dummy_cookie=1")


def test_detail_unwraps_f2_top_level_shell(monkeypatch):
    """壳形态（aweme_detail 嵌套）→ 剥壳解析成功。"""
    shell = {
        "status_code": 0,
        "log_pb": {},
        "aweme_detail": {
            "aweme_id": "7702448113734257955",
            "desc": "壳剥取回归测试视频",
            "author": {"nickname": "测试", "sec_uid": "sec1"},
            "video": {"duration": 1000},
            "statistics": {},
        },
    }

    async def fake_fetch(params):
        return shell

    c = _client()
    c._crawler_scope = _fake_scope_with(fake_fetch)
    raw = asyncio.run(c.get_video_detail("7702448113734257955"))
    assert raw is not None
    assert raw.title == "壳剥取回归测试视频"
    assert raw.aweme_id == "7702448113734257955"


def test_detail_business_error_raises_classified(monkeypatch):
    """status_code 非 0 且无 aweme_detail → 抛分类可读错误（不再静默 None）。"""
    from app.utils.result import ApiError  # noqa: F401  （异常类型兼容断言前置）

    async def fake_fetch(params):
        return {"status_code": 2154, "status_msg": "私密", "aweme_detail": None, "log_pb": {}}

    c = _client()
    c._crawler_scope = _fake_scope_with(fake_fetch)

    async def _no_backoff(fetch):  # 旁路指数退避，防测试卡 30s 重试
        return await fetch()

    c._request_with_backoff = _no_backoff
    try:
        asyncio.run(c.get_video_detail("123"))
        raised = None
    except Exception as exc:
        raised = exc
    assert raised is not None, "业务错误应抛异常而非静默 None"
    assert "已删除" in str(raised) or "私密" in str(raised)


def _fake_scope_with(fake_fetch):
    """构造 _crawler_scope 替身：yield 一个带 fetch_post_detail 的假 crawler。"""
    from contextlib import asynccontextmanager

    class _FakeCrawler:
        async def fetch_post_detail(self, params):
            return await fake_fetch(params)

        class aclient:  # noqa: N801 - 模拟 f2 的 aclose 接口
            @staticmethod
            async def aclose():
                return None

    @asynccontextmanager
    async def _ctx():
        yield _FakeCrawler()

    return _ctx
