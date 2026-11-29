# -*- coding: utf-8 -*-
"""3.2 内嵌 agent 编排 + 3.3 一键流程测试。

覆盖：
- 预算：预估超限立即停（over_budget）；执行中超限停
- function calling 循环：tool_calls→串行执行→回喂→最终答案（mock LLM）
- 会话持久化（agent_chat 表）
- 3.3 一键流程：full_collect/health_check
- 未配置 LLM 明确提示
"""
from __future__ import annotations

import json

import pytest

import app as app_pkg
from app.services import agent_orchestrator as ao


def test_budget_gate(client, monkeypatch):
    """预估超预算立即停，零 LLM 调用。"""
    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    r = ao.run("测试" * 200, session_id="t-budget", budget_tokens=500)
    assert r["over_budget"] is True
    assert "超预算" in r["answer"]
    assert r["steps"] == []


def test_function_calling_loop(client, monkeypatch):
    """tool_calls 循环：调 kb_stats → 回喂 → 最终答案；会话持久化。"""
    from app.services import llm_client

    calls = {"n": 0}

    def _fake_chat(messages, tools=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"content": "", "total_tokens": 100,
                    "tool_calls": [{"id": "c1", "function": {
                        "name": "kb_stats", "arguments": "{}"}}]}
        return {"content": "知识库共有若干视频", "total_tokens": 150, "tool_calls": None}

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat)
    r = ao.run("知识库多少视频", session_id="t-loop", budget_tokens=60000)
    assert "知识库" in r["answer"]
    assert r["steps"][0]["tool"] == "kb_stats"
    assert r["used_tokens"] >= 250
    assert r["over_budget"] is False
    with app_pkg._current_app.app_context():
        from app.models import AgentChat

        rows = AgentChat.query.filter_by(session_id="t-loop").all()
        assert len(rows) == 2, "user+assistant 会话应持久化"
        for row in rows:
            db_id = row.id
            from app.extensions import db

            db.session.delete(row)
        db.session.commit()


def test_unconfigured_llm(client, monkeypatch):
    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: False)
    r = ao.run("hi", session_id="t-nocfg")
    assert "未配置" in r["answer"]


def test_flows(client, monkeypatch):
    """3.3：full_collect 调 collect_video；health_check 返回体检。"""
    from mcp_server import tools as mcp_tools

    monkeypatch.setattr(mcp_tools, "collect_video",
                        lambda url, ai_level="basic": {"code": 0, "msg": "ok"})
    r = ao.flow_full_collect("https://x")
    assert r["flow"] == "链接→采集→入库→总结→归类"
    assert r["result"]["code"] == 0
    r2 = ao.flow_health_check()
    assert r2["flow"] == "全库体检" and "knowledge_states" in r2


def test_agent_endpoints(client, monkeypatch):
    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: False)
    r = client.post("/api/agent/chat", json={"message": "hi"}).get_json()
    assert r["code"] == 0 and "未配置" in r["data"]["answer"]
    r2 = client.post("/api/agent/flow", json={"kind": "health_check"}).get_json()
    assert r2["code"] == 0
    r3 = client.post("/api/agent/flow", json={"kind": "bad"}).get_json()
    assert r3["code"] != 0
