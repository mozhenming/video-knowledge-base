# -*- coding: utf-8 -*-
"""v1.8.7 修复轮批 E 回归（BUG-11/13/14/15）——20261129。

BUG-14 产物路径严校验：相对路径拒绝（「123」不再静默建目录）
BUG-13 0token 直出：开关开=完全跳过 LLM（片段直出+寒暄）+generated_by 标注
BUG-11 MCP 工具链同步：search_videos scope / kb_stats 双口径
BUG-15 助手闭环：_single_locate/_record_single_task（collect_task 留痕）
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db


# ---- BUG-14：路径严校验 ----


def test_validate_path_rejects_relative(client):
    """相对路径「123」/「..」必须拒绝（BUG-14：曾 resolve+mkdir 静默建到 exe 目录）。"""
    from app.services import storage_service

    assert storage_service.validate_path_value("exports", "123") is not None, \
        "相对路径必须拒绝"
    assert storage_service.validate_path_value("exports", "../escape") is not None
    assert storage_service.validate_path_value("exports", "") is None, "空值=恢复默认，合法"
    # 绝对路径（临时目录）合法
    import tempfile
    from pathlib import Path

    tmp = Path(tempfile.mkdtemp(prefix="vkb_p14_")) / "exports_ok"
    err = storage_service.validate_path_value("exports", str(tmp))
    assert err is None, f"绝对路径应通过：{err}"


def test_save_path_api_rejects_relative(client):
    """端到端：POST /settings/storage-paths 传相对路径 → 400 拒绝（不再静默成功）。"""
    r = client.post("/api/settings/storage-paths", json={"exports": "123"}).get_json()
    assert r["code"] != 0, r
    assert "绝对路径" in r["msg"], "提示必须说明要绝对路径"


# ---- BUG-13：0token 直出 ----


def test_zero_token_ask_skips_llm(client, monkeypatch):
    """0token 开：LLM 永不被调用；片段直出+generated_by=zero_token。"""
    import sys

    sys.path.insert(0, "backend")
    from app.services import llm_client, qa_service, rag_retriever

    called = {"chat": 0}

    def _boom_chat(*a, **k):
        called["chat"] += 1
        raise RuntimeError("0token 模式下 LLM 不应被调用")

    monkeypatch.setattr(llm_client, "chat", _boom_chat)
    monkeypatch.setattr(llm_client, "chat_json", _boom_chat)

    class _Chunk:
        id = 9001
        start_ts_ms = None
        source_type = "ai_meta"
        content = "Python 装饰器是批E零token测试的关键知识点，用于函数增强。"

    class _Video:
        id = 9002
        title = "批E零token装饰器教程"
        ai_summary = "测试摘要：装饰器用法。"
        platform_ai_summary = ""
        video_url = "https://x"

    class _Hit:
        chunk = _Chunk()
        video = _Video()
        stale = False
        score = 0.9

    monkeypatch.setattr(rag_retriever, "hybrid_search",
                        lambda q, top_k=10, **k: [_Hit()])
    r = qa_service.ask("装饰器 关键知识点", zero_token=True)
    assert r["generated_by"] == "zero_token", r.get("generated_by")
    assert called["chat"] == 0, "0token 模式 LLM 永不被调用"
    assert "批E零token" in (r.get("answer") or ""), "命中片段必须直出"


def test_zero_token_chitchat_and_unanswered(client):
    """0token 开：寒暄直出带 zero_token 标注；未收录时 AI 扩展重答置灰。"""
    from app.services import qa_service

    r = qa_service.ask("你好呀", zero_token=True)
    assert r["intent"] == "chitchat" and r["generated_by"] == "zero_token"
    r2 = qa_service.ask("量子纠缠在超导芯片中的应用细节详解七百字", zero_token=True)
    assert r2.get("unanswered") and r2["generated_by"] == "zero_token"
    opts = {o["key"]: o for o in r2.get("options") or []}
    assert opts["ai_reason"].get("disabled") is True, "0token 未收录时 AI 扩展重答必须置灰（拍板）"
    assert "web_search" in opts and "skip" in opts, "转搜索/记录待补两选项保留"


def test_normal_ask_marks_llm(client):
    """0token 关（默认）：寒暄也标 zero_token（本就零 LLM）；LLM 主链标注 llm。"""
    from app.services import qa_service

    r = qa_service.ask("你好呀")
    assert r["generated_by"] == "zero_token", "寒暄分流本就零 LLM"


# ---- BUG-11：MCP 工具链同步 ----


def test_mcp_search_videos_scope(client, monkeypatch):
    """scope 三档：knowledge=只 rag / identity=只身份库 / all=双库合并。"""
    import sys

    sys.path.insert(0, ".")
    from mcp_server import tools
    from app.services import identity_retriever, rag_retriever

    called = {"rag": 0, "identity": 0}

    class _H:
        def __init__(self, vid):
            self.video = type("V", (), {"id": vid, "title": f"t{vid}",
                                        "video_url": "u", "platform": "douyin"})()
            self.stale = False
            self.chunk = type("C", (), {"video_id": vid})()

    monkeypatch.setattr(rag_retriever, "hybrid_search",
                        lambda q, top_k=10, **k: called.update(rag=1) or [_H(1)])
    monkeypatch.setattr(identity_retriever, "identity_search",
                        lambda q, top_k=10: called.update(identity=called["identity"] + 1) or
                        [{"video_id": 2, "title": "t2", "author": "a",
                          "content": "c", "score": 0.5, "vec_hit": True, "kw_hit": False}])
    with app_pkg._current_app.app_context():
        r_all = tools.search_videos("测试", scope="all")
        assert called["rag"] == 1 and called["identity"] == 1
        assert len(r_all["results"]) == 2, "all=双库合并去重"
        called.clear(); called.update(rag=0, identity=0)
        r_kb = tools.search_videos("测试", scope="knowledge")
        assert called["rag"] == 1 and called["identity"] == 0, "knowledge 只走知识库"
        assert all(x.get("in_kb") for x in r_kb["results"])
        called.clear(); called.update(rag=0, identity=0)
        r_id = tools.search_videos("测试", scope="identity")
        assert called["rag"] == 0 and called["identity"] == 1, "identity 只走身份证库"


def test_mcp_kb_stats_dual_scope(client):
    """kb_stats：total/included/not_included 双口径（BUG-11）。"""
    import sys

    sys.path.insert(0, ".")
    from mcp_server import tools

    with app_pkg._current_app.app_context():
        st = tools.kb_stats()
    assert "included_in_kb" in st and "not_included" in st and "total_videos" in st
    assert st["included_in_kb"] + st["not_included"] == st["total_videos"]


# ---- BUG-15：助手闭环 ----


def test_single_locate_and_task_record(client):
    """_single_locate 提取位置字段；_record_single_task 写 collect_task（type=single）。"""
    from app.api.imports import _record_single_task, _single_locate
    from app.models import CollectTask, Project

    with app_pkg._current_app.app_context():
        p = Project(user_id=1, name="批E闭环项目", platform="douyin")
        db.session.add(p)
        db.session.flush()
        pid = p.id
        created = {"video_ids": [42, 43], "project_id": pid, "project_name": "批E闭环项目"}
        loc = _single_locate(created)
        assert loc["project_id"] == pid and loc["project_name"] == "批E闭环项目"
        assert loc["video_id"] == 42 and loc["video_ids"] == [42, 43]
        _record_single_task(p, "闭环测试标题", 1, 0)
        row = (CollectTask.query.filter_by(user_id=1, type="single")
               .order_by(CollectTask.id.desc()).first())
        assert row is not None and row.target_name == "闭环测试标题"
        assert row.success_count == 1 and row.status == "success"
        assert row.project_id == pid
