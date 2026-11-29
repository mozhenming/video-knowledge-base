# -*- coding: utf-8 -*-
"""第一轮 A 组回归：D10 入图锁 + 条目11 加载收藏夹列表稳定性。

覆盖：
- D10：LightRAG 全部调用路径（insert/delete/query/stats）并入 _rag_lock 串行，
  防 Flask 多线程「PriorityQueue bound to a different event loop」
- 条目11：加载收藏夹失败给**分类错误**（风控/网络/登录），不返回空列表假象、
  不假报「登录失效」；浏览器通道未抓到 XHR 时区分验证码/改版
"""
from __future__ import annotations

import asyncio
import threading

import pytest


# ---- D10 入图锁 ----


def test_d10_graph_stats_holds_rag_lock(monkeypatch):
    """D10：graph_stats 的 _init_storages/图访问也在 _rag_lock 内（此前锁外 asyncio.run）。"""
    from app.services import knowledge_graph as kg

    held: dict = {}

    def fake_init(rag):
        held["owned"] = kg._rag_lock._is_owned()

    class _FakeGraph:
        def number_of_nodes(self):
            return 1

        def number_of_edges(self):
            return 0

        @property
        def degree(self):
            return [("e", 1)]

    class _FakeRag:
        chunk_entity_relation_graph = type("G", (), {"_graph": _FakeGraph()})()

    monkeypatch.setattr(kg, "_init_storages", fake_init)
    monkeypatch.setattr(kg, "ensure_rag", lambda: _FakeRag())
    kg.graph_stats()
    assert held.get("owned") is True, "graph_stats 必须持 _rag_lock 调 lightrag"


def test_d10_add_card_sync_holds_lock_and_serializes(monkeypatch):
    """D10：入图（ainsert）在锁内执行；并发入图被锁串行（无并发进入）。"""
    from app.services import knowledge_graph as kg

    active = 0
    max_active = 0
    counter_lock = threading.Lock()

    class _SlowRag:
        async def ainsert(self, *a, **k):
            nonlocal active, max_active
            with counter_lock:
                active += 1
                max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            with counter_lock:
                active -= 1

    monkeypatch.setattr(kg, "ensure_rag", lambda: _SlowRag())
    monkeypatch.setattr(kg, "_init_storages", lambda rag: None)
    monkeypatch.setattr("app.services.llm_client.is_configured", lambda: True)
    monkeypatch.setattr("app.services.settings_service.get",
                        lambda key, default="": "sk-test" if key == "llm_api_key" else default)

    class _Video:
        platform = "douyin"
        aweme_id = "lock1"
        title = "标题" * 10
        desc_text = "描述" * 20  # card_text 需 ≥50 字才进 ainsert
        ai_summary = ""
        subtitle_text = ""
        keywords_list = []

    threads = [threading.Thread(target=kg.add_card_sync, args=(_Video(),)) for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5)
    assert max_active == 1, f"lightrag 调用必须串行，实测最大并发 {max_active}"


def test_d10_kg_context_holds_lock(monkeypatch):
    """D10：检索路径 kg_context 同样持锁（query 与 insert 互斥）。"""
    from app.services import knowledge_graph as kg

    held: dict = {}

    class _FakeRag:
        async def aquery(self, *a, **k):
            held["owned"] = kg._rag_lock._is_owned()
            return ""

    monkeypatch.setattr(kg, "ensure_rag", lambda: _FakeRag())
    monkeypatch.setattr(kg, "_init_storages", lambda rag: None)
    monkeypatch.setattr("app.services.llm_client.is_configured", lambda: True)
    kg.kg_context("测试问题")
    assert held.get("owned") is True


# ---- 条目11 加载收藏夹列表 ----


def test_11_classify_list_error_categories():
    """条目11：加载失败给分类错误（风控/网络）——不假报登录失效。"""
    from app.adapters.douyin.client import DouyinClient
    from app.utils.errors import classify_error

    risk = DouyinClient._classify_list_error(RuntimeError("Status Code 403, Argus 拦截"))
    assert classify_error(str(risk)) == "risk"
    assert "登录失效" not in str(risk) and "风控" in str(risk)

    net = DouyinClient._classify_list_error(RuntimeError("connection timeout"))
    assert classify_error(str(net)) == "network"
    assert "登录失效" not in str(net)

    other = DouyinClient._classify_list_error(RuntimeError("something odd"))
    assert "加载收藏夹失败" in str(other)


def test_11_empty_resp_with_error_code_not_fake_empty_list():
    """条目11：业务 status_code=8（未登录）不能返回空列表冒充「没有收藏」。"""
    from app.adapters.douyin.client import DouyinClient
    from app.utils.result import CookieInvalidError

    with pytest.raises(CookieInvalidError) as ei:
        DouyinClient._validate_collects_resp({"status_code": 8}, [])
    assert "登录失效" in str(ei.value)

    # 正常空响应（无错误码）= 真没收藏，允许空列表
    DouyinClient._validate_collects_resp({"status_code": 0}, [])
    # 有条目时错误码忽略（部分接口带冗余 code）
    DouyinClient._validate_collects_resp({"status_code": 8}, [object()])


def test_11_browser_list_collects_no_xhr_raises_classified(monkeypatch):
    """条目11：浏览器通道未抓到 XHR → 抛分类异常（验证码/改版），不返回空列表。"""
    from app.adapters.douyin.browser_client import BrowserDouyinClient

    class _Page:
        title = "验证 - 安全验证"

    bc = BrowserDouyinClient.__new__(BrowserDouyinClient)  # 不启动浏览器
    bc._page = _Page()
    monkeypatch.setattr(bc, "_navigate_and_capture", lambda *a, **k: None)

    with pytest.raises(RuntimeError) as ei:
        asyncio.run(bc.list_collects())
    assert "验证码" in str(ei.value) and "登录失效" not in str(ei.value)

    class _Page2:
        title = "抖音-记录美好生活"

    bc._page = _Page2()
    with pytest.raises(RuntimeError) as ei2:
        asyncio.run(bc.list_collects())
    assert "改版" in str(ei2.value)


def test_11_browser_list_collects_real_empty_is_empty(monkeypatch):
    """条目11：真抓到响应且列表为空 → 返回 []（真没收藏），与假象区分。"""
    from app.adapters.douyin.browser_client import BrowserDouyinClient

    bc = BrowserDouyinClient.__new__(BrowserDouyinClient)
    bc._page = None
    monkeypatch.setattr(bc, "_navigate_and_capture",
                        lambda *a, **k: {"status_code": 0, "data": {"collects_list": []}})
    assert asyncio.run(bc.list_collects()) == []
