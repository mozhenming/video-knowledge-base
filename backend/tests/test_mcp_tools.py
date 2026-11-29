# -*- coding: utf-8 -*-
"""3.1 MCP 工具集 + 3.4 风险拦截测试。

覆盖：
- 只读工具（search_videos/kb_stats/storage_paths/list_projects）函数级调用
- collect_video 工具走单条链路（mock）
- 危险拦截：默认禁用拦截；无令牌拦截；令牌校验即焚；合法令牌通过
- build_server 注册全工具
- issue-confirm 端点签发
"""
from __future__ import annotations

import pytest

import app as app_pkg
from app.extensions import db
from app.models import VideoCard
from mcp_server import tools


def _mk(aweme="7500000000000095001"):
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme,
                      title="MCP 测试", video_url="https://x")
        db.session.add(v)
        db.session.commit()
        return v.id


def _clean(vid):
    with app_pkg._current_app.app_context():
        v = db.session.get(VideoCard, vid)
        if v is not None:
            db.session.delete(v)
            db.session.commit()


def test_readonly_tools(client, monkeypatch):
    """只读工具返回结构正确。"""
    vid = _mk()
    try:
        monkeypatch.setattr("app.services.rag_retriever.hybrid_search", lambda *a, **k: [])
        r = tools.search_videos("测试", limit=5)
        # BUG-11：返回带 scope 字段（默认 all）+ results——结构断言更新
        assert r["results"] == [] and r["scope"] == "all"
        v = tools.get_video(vid)
        assert v["title"] == "MCP 测试"
        assert tools.kb_stats()["total_videos"] >= 1
        assert isinstance(tools.list_projects(), list)
        assert isinstance(tools.storage_paths(), list)
    finally:
        _clean(vid)


def test_dangerous_confirm_flow(client, monkeypatch):
    """3.4 拦截：默认禁用→开开关无令牌→令牌校验即焚→合法通过。"""
    from app.services import settings_service

    vid = _mk()
    try:
        # 默认禁用
        with pytest.raises(RuntimeError, match="默认禁用"):
            tools.set_knowledge_state(vid, "junk", confirm_token="x")
        # 开危险开关但无令牌
        settings_service.save({"mcp_dangerous_enabled": "1"})
        with pytest.raises(RuntimeError, match="确认令牌"):
            tools.set_knowledge_state(vid, "junk", confirm_token="")
        # 签发令牌 → 通过
        token = tools.issue_confirm_token()
        r = tools.set_knowledge_state(vid, "junk", confirm_token=token)
        assert r["state"] == "junk"
        with app_pkg._current_app.app_context():
            assert db.session.get(VideoCard, vid).knowledge_state == "junk"
        # 校验即焚：同令牌不能再用
        with pytest.raises(RuntimeError, match="确认令牌"):
            tools.set_knowledge_state(vid, "normal", confirm_token=token)
    finally:
        settings_service.save({"mcp_dangerous_enabled": "0", "mcp_confirm_token": ""})
        _clean(vid)


def test_delete_tool_and_build_server(client, monkeypatch):
    """delete_video 工具合法令牌可删；build_server 注册 9 工具。"""
    from app.services import settings_service

    vid = _mk()
    monkeypatch.setattr("app.services.knowledge_graph.remove_card", lambda v: None)
    try:
        settings_service.save({"mcp_dangerous_enabled": "1"})
        token = tools.issue_confirm_token()
        r = tools.delete_video(vid, confirm_token=token)
        assert r["deleted"] is True
    finally:
        settings_service.save({"mcp_dangerous_enabled": "0", "mcp_confirm_token": ""})
        _clean(vid)
    server = __import__("mcp_server.server", fromlist=["x"]).build_server()
    names = {t.name for t in __import__("asyncio").run(server.list_tools())}
    for n in ("search_videos", "ask_knowledge", "collect_video", "delete_video",
              "set_knowledge_state", "kb_stats", "storage_paths"):
        assert n in names, n


def test_issue_confirm_endpoint(client):
    r = client.post("/api/settings/mcp/issue-confirm").get_json()
    assert r["code"] == 0 and len(r["data"]["confirm_token"]) == 16
    r2 = client.get("/api/settings/mcp/status").get_json()
    assert r2["code"] == 0 and "token_masked" in r2["data"]


def test_version_and_check_update(client):
    """4.5：版本端点；未配置更新源友好提示；离线不报错。"""
    from app.services import settings_service

    from app import __version__

    r = client.get("/api/version").get_json()
    # 版本单一来源：测试动态读 __version__，不再硬编码（否则每次 bump 必炸）
    assert r["code"] == 0 and r["data"]["version"] == __version__
    settings_service.save({"update_check_url": ""})
    r2 = client.post("/api/check-update").get_json()
    assert r2["code"] == 0 and "未配置" in r2["data"]["hint"]
    # 离线（坏 URL）不报错
    settings_service.save({"update_check_url": "http://127.0.0.1:1/none.json"})
    r3 = client.post("/api/check-update").get_json()
    assert r3["code"] == 0 and r3["data"]["latest"] is None
    settings_service.save({"update_check_url": ""})


def test_gpu_check_endpoint(client):
    """4.3 GPU 检测端点结构（显存值+推荐位+提示）。"""
    r = client.get("/api/settings/gpu-check").get_json()
    assert r["code"] == 0
    assert isinstance(r["data"]["vram_mb"], int)
    assert isinstance(r["data"]["gpu_recommended"], bool)
    assert r["data"]["hint"]


def test_gen_token_isolated_from_confirm(client):
    """20261111 安全回归：连接令牌与一次性确认令牌必须隔离。

    原 bug：前端「生成新令牌」借用 issue-confirm 端点，导致 mcp_confirm_token
    与 mcp_token 同值——危险工具开启时 agent 可拿连接令牌（配置文件里明文就有）
    当 confirm_token 直接执行危险操作，两步确认被击穿。"""
    from app.services import settings_service

    r = client.post("/api/settings/mcp/gen-token").get_json()
    assert r["code"] == 0
    token = r["data"]["token"]
    assert len(token) == 32
    with app_pkg._current_app.app_context():
        assert settings_service.get("mcp_token", "") == token
        # 核心断言：确认令牌不得与连接令牌同值
        assert settings_service.get("mcp_confirm_token", "") != token
    # mcp/status 透出完整令牌（一键复制配置/复制令牌用，原死链修复）
    r2 = client.get("/api/settings/mcp/status").get_json()
    assert r2["data"]["token"] == token
    # 拿连接令牌冒充确认令牌调危险工具必须失败
    vid = _mk()
    try:
        settings_service.save({"mcp_dangerous_enabled": "1"})
        with pytest.raises(RuntimeError, match="确认令牌"):
            tools.set_knowledge_state(vid, "junk", confirm_token=token)
    finally:
        settings_service.save({"mcp_dangerous_enabled": "0", "mcp_confirm_token": ""})
        _clean(vid)


def test_collect_video_parses_response(client, monkeypatch):
    """20261111：collect_video 必须兼容 single_import_impl 返回 Flask Response
    （原 AttributeError: 'Response' object has no attribute 'get_json' 反了——
    是 dict.get 炸 Response；此处固定两种返回形态都能解析）。"""
    class _FakeResp:
        def get_json(self):
            return {"code": 0, "msg": "ok", "data": {"video_id": 1}}

    monkeypatch.setattr("app.api.imports.single_import_impl", lambda payload: _FakeResp())
    r = tools.collect_video("https://example.com/x")
    assert r["code"] == 0 and r["data"]["video_id"] == 1
    # dict 形态兼容
    monkeypatch.setattr("app.api.imports.single_import_impl",
                        lambda payload: {"code": 0, "msg": "ok2", "data": {}})
    r2 = tools.collect_video("https://example.com/y")
    assert r2["code"] == 0 and r2["msg"] == "ok2"


def test_docs_tools_smoke(client):
    """20261111：知识库文档层三工具冒烟（此前零覆盖——MCP 隐藏 bug 高发区）。"""
    r = tools.list_library_docs()
    assert isinstance(r["docs"], list) and "total" in r
    r2 = tools.list_index()
    assert isinstance(r2["llms_txt"], str) and isinstance(r2["indexes"], list)
