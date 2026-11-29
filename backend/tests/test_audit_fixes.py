# -*- coding: utf-8 -*-
"""20261118 全量代码审核修复的回归钉子（P0/P1 安全面为主）。

覆盖：
- P0 agent 派发白名单：LLM 不可自调 confirm_request（人工放行不可被自我击穿）
- P1 审计脱敏：auto 档/audit._sanitize 不落明文密码（子串匹配）
- P1 路径穿越：platform_dir 的 folder 消毒（../ 非法字符）
- P1 转写时间轴：punctuate_text 同型返回（Transcript segments 保留）
- P1 kg worker：单 worker 常驻线程真正启动
- P2 _verify_hits 空 related 回落（N27 误杀防线）
- P2 settings 非对象 JSON 400（假成功防线）
- P2 QA 回放：videos/options 持久化往返
不触网、不碰 backend/data/。
"""
from __future__ import annotations

import threading

import pytest


@pytest.fixture()
def app_ctx(client):
    with client.application.app_context():
        yield


# ---- P0：派发白名单 ----


def test_llm_cannot_call_confirm_request(app_ctx):
    """提示注入防线：call('confirm_request') 必须吃闭门羹（只走 REST 确认框）。"""
    from app.services import agent_tools

    out = agent_tools.call("confirm_request", {"request_id": "x", "approve": True})
    assert out == agent_tools.NO_TOOL_REPLY, "confirm_request 对 LLM 必须不可达"
    # 未知/私有函数同样拒
    assert agent_tools.call("_mask_args", {}) == agent_tools.NO_TOOL_REPLY
    assert agent_tools.call("nope_tool", {}) == agent_tools.NO_TOOL_REPLY


def test_llm_can_call_registered_tools(app_ctx):
    from app.services import agent_tools

    out = agent_tools.call("kb_stats", {})
    assert out != agent_tools.NO_TOOL_REPLY, "登记工具应正常可达"


def test_dispatch_whitelist_rejects_unknown():
    from app.services import agent_orchestrator as ao

    text, raw = ao._dispatch("confirm_request", {"request_id": "x", "approve": True})
    assert raw is None, "白名单外工具不得进执行面"
    assert "没有这个工具" in text, f"应返回反幻觉话术：{text[:60]}"


# ---- P1：审计脱敏 ----


def test_audit_sanitize_masks_derived_password_keys():
    from app.services import audit_service

    masked = audit_service._sanitize(
        {"old_password": "p1", "new_password": "p2", "note": "ok", "nested": {"api_key": "k"}})
    assert masked["old_password"] == "***" and masked["new_password"] == "***"
    assert masked["note"] == "ok" and masked["nested"]["api_key"] == "***"


def test_auto_executed_audit_masks_args(app_ctx, monkeypatch):
    """auto 档危险操作的审计日志不得含明文密码。"""
    from app.services import agent_tools, audit_service, settings_service

    settings_service.save({"agent_permission_mode": "auto"})
    logged: list[tuple] = []
    monkeypatch.setattr(audit_service, "log",
                        lambda kind, detail=None, **kw: logged.append((kind, detail)))
    try:
        out = agent_tools.change_password("admin123", "secret-new-789")
        assert out.get("status") != "pending_confirm", "auto 档应直跑"
    finally:
        settings_service.save({"agent_permission_mode": "standard"})
        agent_tools._PENDING.clear()
    hits = [(k, d) for k, d in logged if k == "agent.auto_executed"]
    assert hits, f"auto 档危险操作必须留审计：{logged}"
    flat = str(hits[-1][1])
    assert "admin123" not in flat and "secret-new-789" not in flat, f"审计落明文：{flat}"


# ---- P1：路径穿越 ----


def test_platform_dir_blocks_traversal(app_ctx, tmp_path):
    from app.services import video_store

    d = video_store.platform_dir("douyin", "../../evil_dir")
    root = video_store.video_root_default() / "douyin"
    assert str(d.resolve()).startswith(str(root.resolve())), f"越界：{d}"
    assert "evil_dir" in d.name or d == root
    d2 = video_store.platform_dir("douyin", "a/../b:c*")
    assert ".." not in str(d2) and ":" not in d2.name and "*" not in d2.name
    assert str(d2.resolve()).startswith(str(root.resolve()))


# ---- P1：转写时间轴 ----


def test_punctuate_preserves_segments(app_ctx, monkeypatch):
    from app.services import asr

    segs = [{"text": "你好", "start_ms": 0, "end_ms": 500}]
    t = asr.Transcript("你好世界", segments=segs)
    monkeypatch.setattr("app.services.llm_client.is_configured", lambda: True)
    monkeypatch.setattr("app.services.llm_client.chat",
                        lambda *a, **k: {"content": "你好，世界。"})
    monkeypatch.setattr("app.services.settings_service.get",
                        lambda k, d=None: "1" if k == "asr_llm_punctuate" else d)
    out = asr.punctuate_text(t)
    assert getattr(out, "segments", None) == segs, "提纯后 segments 时间轴必须保留"
    assert "你好" in str(out)


# ---- P1：kg worker 线程 ----


def test_kg_worker_thread_starts(app_ctx):
    from app.services import knowledge_graph as kg

    kg._ensure_kg_worker()
    names = [t.name for t in threading.enumerate()]
    assert "kg-worker" in names, f"入图 worker 线程未启动：{names}"


# ---- P2：_verify_hits 空 related 回落 ----


def test_verify_hits_empty_related_keeps_rule_hits(app_ctx, monkeypatch):
    from app.services import qa_service

    pairs = [({"id": 1, "title": "t", "ai_keywords": [], "ai_summary": ""}, {})]
    monkeypatch.setattr("app.services.llm_client.is_configured", lambda: True)
    monkeypatch.setattr("app.services.llm_client.chat_json", lambda *a, **k: {})
    assert qa_service._verify_hits("问题", pairs) is None, "全空 related 应回落规则结果"


# ---- P2：settings 非对象 JSON ----


def test_settings_rejects_non_object_json(client):
    r = client.put("/api/settings", json=[1, 2, 3])
    body = r.get_json()
    assert body["code"] != 0, "非对象 JSON 必须拒绝（假成功防线）"


# ---- P2：QA 回放持久化 ----


def test_qa_save_replay_roundtrip(app_ctx):
    from app.models import QARecord
    from app.services import qa_service

    sid = "replay-test-session"
    qa_service._save(sid, "assistant", answer="a", intent="find_video",
                     videos=[{"id": 1, "title": "卡片"}],
                     options=[{"key": "skip", "label": "记录待补"}])
    row = QARecord.query.filter_by(session_id=sid, role="assistant").first()
    d = row.to_dict()
    assert d["videos"] and d["videos"][0]["title"] == "卡片"
    assert d["options"] and d["options"][0]["key"] == "skip"

# ---- 20261119 P3 清尾批回归钉 ----


def test_issue_confirm_token_leaves_audit(app_ctx, monkeypatch):
    """MCP 拍板收口：签发确认令牌必须留审计（信任模型=连接令牌，但签发可追溯）。"""
    from mcp_server import tools as mcp_tools

    from app.services import audit_service

    logged: list[tuple] = []
    monkeypatch.setattr(audit_service, "log",
                        lambda kind, detail=None, **kw: logged.append((kind, detail)))
    token = mcp_tools.issue_confirm_token()
    assert token and len(token) == 16
    assert any(k == "mcp.issue_confirm_token" for k, _ in logged), f"签发未留审计：{logged}"


def test_is_demo_null_rows_treated_as_non_demo(app_ctx):
    """三值口径收口：is_demo NULL 行不再被漏滤（isnot(True) NULL 安全）。"""
    from app.extensions import db
    from app.models import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id="null-demo-flag-1",
                  title="NULL 演示标记行", is_demo=None)
    db.session.add(v)
    db.session.commit()
    # 模型 default=0 会把显式 None 钉成 0——裸 SQL 造出真 NULL 行（历史迁移前形态）
    db.session.execute(db.text("UPDATE video_card SET is_demo = NULL WHERE id = :i"),
                       {"i": v.id})
    db.session.commit()
    try:
        total = VideoCard.query.filter_by(deleted_at=None).filter(
            VideoCard.is_demo.isnot(True)).count()
        assert total >= 1, "NULL is_demo 行应计入非演示口径（旧 is_(False) 会漏）"
        assert VideoCard.query.filter(VideoCard.is_demo.is_(False)).count() < total,             "对照：旧口径确实漏 NULL 行"
    finally:
        db.session.delete(v)
        db.session.commit()


def test_bg_pool_executes_and_swallows(app_ctx):
    """共享有界线程池：任务执行 + 未捕获异常不炸池。"""
    import time

    from app.utils import bg

    box: list[int] = []

    def _ok():
        box.append(1)

    def _boom():
        raise RuntimeError("应被吞")

    bg.submit(_ok)
    bg.submit(_boom)  # 异常被池吞掉（不应回传调用方）
    for _ in range(50):
        if box:
            break
        time.sleep(0.05)
    assert box == [1], "任务应在池中执行"


# ---- 20261119 v1.8.5 回归钉：tokens 计数被误脱敏 → stats 500（安装实测实锤） ----


def test_audit_sanitize_keeps_tokens_count():
    """tokens 计数键（含 _tokens 派生）不得被子串匹配误脱敏；真凭证仍脱敏。"""
    from app.services import audit_service

    masked = audit_service._sanitize({
        "tokens": 1234, "used_tokens": 10, "total_tokens": 999,
        "access_token": "x", "api_key": "sk", "password": "p",
    })
    assert masked["tokens"] == 1234, "tokens 计数被误脱敏（概览 500 根因）"
    assert masked["used_tokens"] == 10 and masked["total_tokens"] == 999
    assert masked["access_token"] == "***" and masked["api_key"] == "***" and masked["password"] == "***"


def test_stats_overview_tolerates_masked_tokens(app_ctx):
    """存量库里的 '***' tokens（1.8.4 误脱敏脏数据）不再炸 /stats/overview。"""
    import json

    from app.extensions import db
    from app.models import AuditLog
    from app.services import stats_service

    db.session.add(AuditLog(
        action="token.usage", user_id=1,
        detail=json.dumps({"kind": "chat", "tokens": "***", "model": "m"}),
    ))
    db.session.commit()
    try:
        out = stats_service.overview()  # 修复前 int('***') 抛 ValueError
        assert out is not None
    finally:
        AuditLog.query.filter_by(action="token.usage").delete()
        db.session.commit()
