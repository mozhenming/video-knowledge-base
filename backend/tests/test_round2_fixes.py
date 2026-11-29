# -*- coding: utf-8 -*-
"""回归轮两个 P1 的修复即用例（D-R1/D-R2，2026-11-09）：

D-R2 整夹死循环：mapper.parse_video_page 游标键名只认 max_cursor，而接口实测返回
cursor → 恒取 0 → collector 同页 421 次循环狂刷列表接口（险触发风控）。
D-R1 抖音单条入库全灭：collect_single 只走 headless 浏览器通道抓 detail XHR
（6s 抓不到，body 空），f2 API 通道同链接 2s 可达——改 API 优先+浏览器兜底。
"""
from __future__ import annotations

import pytest

from app.adapters.douyin.mapper import parse_collect_videos
from app.services import douyin_collector


class TestCursorKeyDR2:
    def test_reads_cursor_key(self):
        """接口实测形态：游标在 cursor 键（=10）。"""
        videos, meta = parse_collect_videos.parse_video_page(
            {"aweme_list": [], "has_more": 1, "cursor": 10})
        assert meta == {"has_more": True, "max_cursor": 10}

    def test_max_cursor_priority_and_data_fallback(self):
        _, meta = parse_collect_videos.parse_video_page(
            {"aweme_list": [], "has_more": 0, "max_cursor": 30})
        assert meta["max_cursor"] == 30
        _, meta2 = parse_collect_videos.parse_video_page(
            {"data": {"aweme_list": [], "has_more": 1, "cursor": 5}})
        assert meta2["max_cursor"] == 5

    def test_missing_cursor_zero_for_stall_guard(self):
        """取不到游标返回 0——collector 护栏据此判「同页打转」收尾而非死循环。"""
        _, meta = parse_collect_videos.parse_video_page({"aweme_list": [], "has_more": 1})
        assert meta["max_cursor"] == 0


class TestDetailChannelDR1:
    def _fake_browser(self, monkeypatch, marker, body):
        class _B:
            def __init__(self, *a, **k):
                marker["browser"] += 1

            def _navigate_and_capture(self, *a, **k):
                return body

            def close(self):
                pass

        monkeypatch.setattr(douyin_collector, "BrowserDouyinClient", _B)

    def test_api_channel_wins_no_browser(self, monkeypatch):
        marker = {"browser": 0}
        self._fake_browser(monkeypatch, marker, {})
        monkeypatch.setattr(douyin_collector, "_fetch_detail_api",
                            lambda aweme_id, cookie: {"aweme_id": aweme_id, "desc": "t"})
        d = douyin_collector._resolve_detail("1", "ck")
        assert d["aweme_id"] == "1"
        assert marker["browser"] == 0  # API 命中不启浏览器

    def test_browser_fallback_when_api_empty(self, monkeypatch):
        marker = {"browser": 0}
        self._fake_browser(monkeypatch, marker, {"aweme_detail": {"aweme_id": "2"}})
        monkeypatch.setattr(douyin_collector, "_fetch_detail_api",
                            lambda aweme_id, cookie: {})
        assert douyin_collector._resolve_detail("2", "ck")["aweme_id"] == "2"
        assert marker["browser"] == 1

    def test_browser_fallback_when_api_network_error(self, monkeypatch):
        marker = {"browser": 0}
        self._fake_browser(monkeypatch, marker, {"aweme_detail": {"aweme_id": "3"}})

        def _boom(aweme_id, cookie):
            raise RuntimeError("network down")

        monkeypatch.setattr(douyin_collector, "_fetch_detail_api", _boom)
        assert douyin_collector._resolve_detail("3", "ck")["aweme_id"] == "3"
        assert marker["browser"] == 1

    def test_business_error_skips_browser(self, monkeypatch):
        """已删除/私密的分类业务错误=真相——直接抛，不再浏览器兜底。"""
        marker = {"browser": 0}
        self._fake_browser(monkeypatch, marker, {})

        def _biz(aweme_id, cookie):
            raise RuntimeError("抖音详情接口业务错误（status_code=2154）——视频可能已删除/私密")

        monkeypatch.setattr(douyin_collector, "_fetch_detail_api", _biz)
        with pytest.raises(RuntimeError) as ei:
            douyin_collector._resolve_detail("4", "ck")
        assert "2154" in str(ei.value) or "私密" in str(ei.value)
        assert marker["browser"] == 0
