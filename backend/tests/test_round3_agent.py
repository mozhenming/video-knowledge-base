# -*- coding: utf-8 -*-
"""R3 懒人助手全量测试（建议 2/14/15 + 2B/3）。

覆盖：
- 批量工具契约（batch_video_details 只回摘要字段 / list_folders 树+计数 /
  videos_by_folder 轻量字段 + 条数上限 50 + 超限提示）
- 危险工具确认令牌两步（待确认清单+token → 二次调用带 token 执行；令牌校验即焚）
- 上下文 token 预算压缩（>4K token 旧轮摘要压缩，带「…已截断」标记）
- 大段工具结果/长回答入库截断标记
- 反幻觉缺工具话术（「我没有这个工具，请你手动操作 XX 页面」，严禁编造）
- 系统提示护栏 + 意图路由（分类/文件夹优先分类工具，严禁逐条 get_video）
- 成本护栏（默认预算 2 万 token / 列表上限）
- 图片输入（不识图报错转译 + 1x1 识图探测 + 端点图片校验）
- MCP 设置读写往返（日常键直写 / 模型键拒绝 / 账号安全键走确认令牌）
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import app as app_pkg
from app.services import agent_orchestrator as ao


# ---- 测试数据助手 ----


def _mk_video(aweme: str, title: str = "R3 视频", folder_id=None, **kw):
    from app.extensions import db
    from app.models import VideoCard

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme,
                      title=title, video_url="https://x", folder_id=folder_id, **kw)
        db.session.add(v)
        db.session.commit()
        return v.id


def _mk_folder(name: str, path: str, parent_id=None, level: int = 1) -> int:
    from app.extensions import db
    from app.models import Folder

    with app_pkg._current_app.app_context():
        f = Folder(user_id=1, name=name, path=path, parent_id=parent_id,
                   level=level, view_scope="real")
        db.session.add(f)
        db.session.commit()
        return f.id


def _del_video(vid: int) -> None:
    from app.extensions import db
    from app.models import VideoCard

    with app_pkg._current_app.app_context():
        v = db.session.get(VideoCard, vid)
        if v is not None:
            db.session.delete(v)
            db.session.commit()


def _del_folder(fid: int) -> None:
    from app.extensions import db
    from app.models import Folder

    with app_pkg._current_app.app_context():
        f = db.session.get(Folder, fid)
        if f is not None:
            db.session.delete(f)
            db.session.commit()


# ---- 任务1：批量工具契约 ----


def test_batch_video_details_contract(client):
    """批量工具只回摘要字段（id/标题/分类/状态/摘要），带 missing，空参数报错。"""
    from mcp_server import tools

    fid = _mk_folder("大模型", "大模型")
    v1 = _mk_video("9000000000000000001", "第一条", folder_id=fid)
    v2 = _mk_video("9000000000000000002", "第二条", folder_id=fid,
                   ai_summary="这是摘要" * 10)
    try:
        r = tools.batch_video_details([v1, v2, 999999])
        assert [x["video_id"] for x in r["videos"]] == [v1, v2]
        assert r["missing"] == [999999]
        summary_keys = set(r["videos"][0].keys())
        assert summary_keys == {"video_id", "title", "folder_id", "folder_path",
                                "status", "knowledge_state", "kb_status",
                                "enrich_status", "summary"}
        # 绝不回大字段（杜绝把全文塞上下文）
        assert "desc_text" not in summary_keys
        assert "subtitle_text" not in summary_keys
        assert r["videos"][0]["folder_path"] == "大模型"
        assert len(r["videos"][1]["summary"]) <= 80
        with pytest.raises(RuntimeError):
            tools.batch_video_details([])
    finally:
        _del_video(v1)
        _del_video(v2)
        _del_folder(fid)


def test_list_folders_tree_and_counts(client):
    """list_folders：分类树 + 每类计数（直连 video_count / 子树 total_count）。"""
    from mcp_server import tools

    fid = _mk_folder("大模型", "大模型")
    cid = _mk_folder("Agent", "大模型/Agent", parent_id=fid, level=2)
    v1 = _mk_video("9000000000000000011", "A", folder_id=fid)
    v2 = _mk_video("9000000000000000012", "B", folder_id=cid)
    v3 = _mk_video("9000000000000000013", "C", folder_id=cid)
    try:
        r = tools.list_folders()
        nodes = {n["path"]: n for n in r["folders"]}
        top = nodes["大模型"]
        assert top["video_count"] == 1           # 直连
        assert top["total_count"] == 3           # 含子树
        assert top["children"][0]["path"] == "大模型/Agent"
        assert top["children"][0]["total_count"] == 2
        assert r["unclassified"] == 0
    finally:
        for vid in (v1, v2, v3):
            _del_video(vid)
        _del_folder(cid)
        _del_folder(fid)


def test_videos_by_folder_light_cap_hint(client):
    """videos_by_folder：轻量字段 + 条数上限（LIST_CAP=50）+ 超限提示。"""
    from mcp_server import tools

    assert tools.LIST_CAP == 50, "列表类上限必须是 50（成本护栏）"
    fid = _mk_folder("分类A", "分类A")
    vids = [_mk_video(f"900000000000000002{i}", f"视频{i}", folder_id=fid)
            for i in range(4)]
    try:
        r = tools.videos_by_folder(path="分类A", limit=2)
        assert r["total"] == 4 and len(r["videos"]) == 2
        assert r["truncated"] is True
        assert "仅返回前 2" in r["hint"]
        item = r["videos"][0]
        assert set(item.keys()) == {"video_id", "title", "folder_id", "folder_path",
                                    "status", "knowledge_state", "kb_status",
                                    "enrich_status", "summary"}
        with pytest.raises(RuntimeError):
            tools.videos_by_folder(path="不存在的分类")
    finally:
        for vid in vids:
            _del_video(vid)
        _del_folder(fid)


def test_classify_and_enrich_tools(client, monkeypatch):
    """执行类：classify 归档改分类；enrich/rebuild 走 service 层（mock 验证接线）。"""
    from app.services import ai_enrich
    from mcp_server import tools

    fid = _mk_folder("归档区", "归档区")
    vid = _mk_video("9000000000000000031", "待归档")
    monkeypatch.setattr(ai_enrich, "enrich_video",
                        lambda video_id, force=False: {"video_id": video_id,
                                                       "keywords": ["k"], "forced": force})
    try:
        r = tools.classify_video(vid, path="归档区")
        assert r["folder_id"] == fid and r["folder_path"] == "归档区"
        from app.extensions import db
        from app.models import VideoCard

        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid)
            assert v.folder_id == fid and v.folder_status == "confirmed"
        r2 = tools.enrich_video(vid, force=True)
        assert r2["forced"] is True and r2["keywords"] == ["k"]
        with pytest.raises(RuntimeError):
            tools.classify_video(vid, path="没这分类")
    finally:
        _del_video(vid)
        _del_folder(fid)


# ---- 任务1：危险项确认令牌两步 ----


def test_delete_two_step_confirm(client, monkeypatch):
    """两步确认：无 token 返回待确认清单+token；二次调用带 token 执行删除。"""
    monkeypatch.setattr("app.services.knowledge_graph.remove_doc", lambda *a, **k: None)
    vid = _mk_video("9000000000000000041", "要删的视频")
    try:
        from app.services import agent_tools, settings_service

        # v1.8.4 新契约：standard 档危险操作挂待确认（request_id，令牌不进 LLM）
        settings_service.save({"agent_permission_mode": "standard"})
        step1 = agent_tools.delete_video(vid)
        assert step1["status"] == "pending_confirm"
        assert step1["action"] == "delete_video"
        assert any("要删的视频" in line for line in step1["checklist"])
        assert any("不可恢复" in line for line in step1["checklist"])
        rid = step1["request_id"]
        assert rid and "confirm_token" not in step1
        # 未确认时绝不执行
        from app.extensions import db
        from app.models import VideoCard

        with app_pkg._current_app.app_context():
            assert db.session.get(VideoCard, vid) is not None
        # 人工放行：confirm_request 一次性执行
        done = agent_tools.confirm_request(rid, approve=True)
        assert done["status"] == "ok" and done["result"]["deleted"] is True
        with app_pkg._current_app.app_context():
            assert db.session.get(VideoCard, vid) is None
    finally:
        agent_tools._PENDING.clear()
        _del_video(vid)


def test_confirm_token_one_time_and_burned(client):
    """v1.8.4 request_id 一次性：用后即焚；伪造/取消返回受控结果不执行。"""
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": "standard"})
    vid = _mk_video("9000000000000000042", "放行测试")
    try:
        step1 = agent_tools.set_knowledge_state(vid, "junk")
        assert step1["status"] == "pending_confirm"
        rid = step1["request_id"]
        # 伪造 request_id → 拒绝且不执行
        bad = agent_tools.confirm_request("deadbeef" * 2, approve=True)
        assert bad["status"] == "error"
        # 取消 → 不执行
        cancel = agent_tools.confirm_request(rid, approve=False)
        assert cancel["status"] == "cancelled"
        # 重新发起 → 执行（junk 会清向量，容错降级不影响）
        step2 = agent_tools.set_knowledge_state(vid, "junk")
        ok_r = agent_tools.confirm_request(step2["request_id"], approve=True)
        assert ok_r["status"] == "ok" and ok_r["result"]["state"] == "junk"
        # 同一 request_id 再用 → 拒绝（一次性）
        again = agent_tools.confirm_request(step2["request_id"], approve=True)
        assert again["status"] == "error"
    finally:
        agent_tools._PENDING.clear()
        _del_video(vid)


def test_clear_library_pending_checklist(client):
    """清空全库：先返回清单（含条数）+ token，未确认前不动数据。"""
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": "standard"})
    v1 = _mk_video("9000000000000000051", "库里一条")
    try:
        step1 = agent_tools.clear_library()
        assert step1["status"] == "pending_confirm"
        assert any("清空全库" in line for line in step1["checklist"])
        assert any("1 条" in line for line in step1["checklist"])
        from app.extensions import db
        from app.models import VideoCard

        with app_pkg._current_app.app_context():
            assert VideoCard.query.filter_by(deleted_at=None).count() >= 1
        # 人工放行后执行
        done = agent_tools.confirm_request(step1["request_id"], approve=True)
        assert done["status"] == "ok" and done["result"]["deleted"] >= 1
    finally:
        agent_tools._PENDING.clear()
        _del_video(v1)


# ---- 任务3：上下文治理 ----


def test_history_token_budget_compression(client, monkeypatch):
    """token 预算制：旧轮压缩为摘要（带「…已截断」），新轮保留原文。"""
    from app.extensions import db
    from app.models import AgentChat

    sid = "t-compress"
    with app_pkg._current_app.app_context():
        for i in range(30):
            db.session.add(AgentChat(
                session_id=sid, role="user" if i % 2 == 0 else "assistant",
                content=f"历史第{i}轮：" + "很长的内容" * 80))
        db.session.commit()
    captured = {}

    def _fake_chat(messages, tools=None, **kw):
        captured["messages"] = messages
        return {"content": "好的", "total_tokens": 5, "tool_calls": None}

    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat)
    try:
        r = ao.run("最新一句", session_id=sid, budget_tokens=60000)
        assert r["answer"] == "好的"
        msgs = captured["messages"]
        # 旧轮被压缩成一条摘要消息
        summaries = [m for m in msgs
                     if m["role"] == "system" and "更早对话压缩摘要" in m["content"]]
        assert summaries, "超预算历史应有压缩摘要"
        assert ao.TRUNC_MARK in summaries[0]["content"]
        # 压缩后总量受 4K 预算约束（历史部分）
        hist_msgs = msgs[1:-1]  # 去掉系统提示与本轮输入
        hist_tokens = sum(ao.estimate_tokens(m["content"]) for m in hist_msgs)
        assert hist_tokens <= ao.HISTORY_TOKEN_BUDGET
        # 最近一轮原文保留
        assert msgs[-1]["content"] == "最新一句"
    finally:
        with app_pkg._current_app.app_context():
            AgentChat.query.filter_by(session_id=sid).delete()
            db.session.commit()


def test_tool_result_and_answer_truncation(client, monkeypatch):
    """大段工具结果/长回答入库历史前截断，带「…已截断」标记。"""
    big = {"data": "长" * 5000}
    out = ao._serialize_tool_result(big)
    assert out.endswith(ao.TRUNC_MARK)
    assert len(out) == ao.MAX_TOOL_RESULT_CHARS + len(ao.TRUNC_MARK)

    from app.extensions import db
    from app.models import AgentChat

    sid = "t-trunc"
    long_answer = "答" * 9000

    def _fake_chat(messages, tools=None, **kw):
        return {"content": long_answer, "total_tokens": 5, "tool_calls": None}

    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat)
    try:
        ao.run("问题", session_id=sid, budget_tokens=60000)
        with app_pkg._current_app.app_context():
            row = AgentChat.query.filter_by(session_id=sid, role="assistant").first()
            assert row.content.endswith(ao.TRUNC_MARK)
            assert len(row.content) == ao.ANSWER_STORE_MAX + len(ao.TRUNC_MARK)
            AgentChat.query.filter_by(session_id=sid).delete()
            db.session.commit()
    finally:
        with app_pkg._current_app.app_context():
            AgentChat.query.filter_by(session_id=sid).delete()
            db.session.commit()


# ---- 任务4：反幻觉护栏 ----


def test_no_tool_antihallucination(client):
    """缺工具话术：明说「我没有这个工具，请你手动操作 XX 页面」，不编造。"""
    from app.services import agent_tools

    out = agent_tools.call("run_classify_py", {"script": "classify.py"})
    assert "我没有这个工具" in out
    assert "请你手动操作" in out
    assert "严禁编造" in out or "不应编造" in out
    # 未知参数工具名也不得编造执行
    out2 = ao._dispatch("enrich_py", {})
    assert "我没有这个工具" in (out2[0] if isinstance(out2, tuple) else out2)


def test_system_prompt_guardrails_and_routing(client):
    """系统提示：工具边界/反幻觉 + N+1 治理 + 分类意图路由 + 危险两步 + 预算。"""
    doc = ao.SYSTEM_DOC
    assert "我没有这个工具，请你手动操作" in doc
    assert "严禁编造" in doc
    assert "严禁逐条 get_video" in doc
    assert "list_folders" in doc and "videos_by_folder" in doc  # 意图路由指向分类工具
    assert "人工确认" in doc and "确认框" in doc  # v1.8.4 人工放行流程（令牌不进 LLM）
    assert "2 万 token" in doc  # 预算口径
    # schema 全量：查询/执行/危险三类齐备
    names = {s["function"]["name"] for s in ao.TOOL_SCHEMAS}
    expect = {"list_folders", "videos_by_folder", "batch_video_details",
              "classify_video", "enrich_video", "rebuild_video_vectors",
              "get_settings", "set_settings", "delete_video", "set_knowledge_state",
              "clear_library", "rebuild_all_vectors", "change_password"}
    assert expect <= names
    # get_video 描述必须限定「仅单条全文」，杜绝 N+1
    desc = {s["function"]["name"]: s["function"]["description"] for s in ao.TOOL_SCHEMAS}
    assert "单条" in desc["get_video"] and "严禁" in desc["get_video"]


# ---- 任务5：成本护栏 ----


def test_default_budget_20k_and_api(client, monkeypatch):
    """默认工具调用预算 2 万 token（API 与编排层口径一致）。"""
    assert ao.DEFAULT_BUDGET == 20000
    captured = {}

    def _fake_run(message, session_id="default", budget_tokens=None, images=None):
        captured["budget"] = budget_tokens
        captured["images"] = images
        return {"answer": "ok", "steps": [], "used_tokens": 0,
                "estimated_cost": 0, "over_budget": False,
                "session_id": session_id, "session_used_tokens": 0}

    monkeypatch.setattr(ao, "run", _fake_run)
    r = client.post("/api/agent/chat", json={"message": "hi"}).get_json()
    assert r["code"] == 0
    assert captured["budget"] == 20000
    # 超预算路径仍告警
    monkeypatch.undo()
    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    r2 = ao.run("测试" * 300, session_id="t-budget3", budget_tokens=800)
    assert r2["over_budget"] is True and "超预算" in r2["answer"]


# ---- 任务7：图片输入 ----


def test_vision_error_hint_and_probe(client, monkeypatch):
    """不识图报错转译中文提示；1x1 识图探测返回结构。"""
    from app.services import llm_client

    def _boom(messages, tools=None, **kw):
        raise RuntimeError("Invalid content type: image_url is not supported")

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _boom)
    r = ao.run("这是什么", session_id="t-vision",
               images=["data:image/png;base64,iVBORw0KGgo="])
    assert "当前模型不识图" in r["answer"]
    assert "GLM-4V" in r["answer"] or "Qwen-VL" in r["answer"]
    # 非识图错误不误判
    def _boom2(messages, tools=None, **kw):
        raise RuntimeError("connection timeout")

    monkeypatch.setattr(llm_client, "chat", _boom2)
    r2 = ao.run("hi", session_id="t-vision2",
                images=["data:image/png;base64,iVBORw0KGgo="])
    assert "当前模型不识图" not in r2["answer"]
    assert "调用大模型失败" in r2["answer"]
    # 识图探测：成功/失败两态
    monkeypatch.setattr(llm_client, "chat",
                        lambda messages, tools=None, **kw: {"content": "方块",
                                                            "total_tokens": 1})
    p1 = ao.probe_vision()
    assert p1["vision"] is True
    monkeypatch.setattr(llm_client, "chat", _boom)
    p2 = ao.probe_vision()
    assert p2["vision"] is False and "当前模型不识图" in p2["hint"]


def test_chat_images_and_history_clear_endpoints(client, monkeypatch):
    """chat 端点图片校验（上限/过短拒绝）+ 清空历史端点。"""
    r0 = client.post("/api/agent/chat",
                     json={"message": "", "images": []}).get_json()
    assert r0["code"] != 0
    too_many = ["data:image/png;base64," + "A" * 1200] * 5
    r1 = client.post("/api/agent/chat",
                     json={"message": "看图", "images": too_many}).get_json()
    assert r1["code"] != 0 and "4 张" in r1["msg"]
    r2 = client.post("/api/agent/chat",
                     json={"message": "看图", "images": ["data:image/png;base64,AA"]}).get_json()
    assert r2["code"] != 0 and "过短" in r2["msg"]
    # 正常带图 → run 收到 images
    captured = {}

    def _fake_run(message, session_id="default", budget_tokens=None, images=None):
        captured["images"] = images
        return {"answer": "图里是截图", "steps": [], "used_tokens": 0,
                "estimated_cost": 0, "over_budget": False,
                "session_id": session_id, "session_used_tokens": 0}

    monkeypatch.setattr(ao, "run", _fake_run)
    img = "data:image/png;base64," + "B" * 1200
    r3 = client.post("/api/agent/chat",
                     json={"message": "看图", "images": [img]}).get_json()
    assert r3["code"] == 0 and captured["images"] == [img]
    # 清空历史
    monkeypatch.undo()
    from app.extensions import db
    from app.models import AgentChat

    with app_pkg._current_app.app_context():
        db.session.add(AgentChat(session_id="u1", role="user", content="旧消息"))
        db.session.commit()
    r4 = client.post("/api/agent/history/clear", json={}).get_json()
    assert r4["code"] == 0 and r4["data"]["deleted"] >= 1
    r5 = client.get("/api/agent/history").get_json()
    assert r5["code"] == 0 and r5["data"] == []


# ---- 任务6：MCP 设置读写往返 ----


def test_mcp_settings_roundtrip_and_risky_keys(client):
    """MCP 设置读写往返：日常键直写生效；模型键拒改；账号安全键走确认令牌。"""
    from app.services import settings_service
    from mcp_server import tools

    try:
        tools.set_settings({"video_quality": "1080p",
                            "video_download_policy": "temp",
                            "collect_daily_limit": "66"})
        got = tools.get_settings(["video_quality", "collect_daily_limit"])
        assert got["settings"]["video_quality"] == "1080p"
        assert got["settings"]["collect_daily_limit"] == "66"
        assert "writable_daily_keys" in got
        # 模型键拒绝（应走 set_model_config）
        with pytest.raises(RuntimeError, match="set_model_config"):
            tools.set_settings({"llm_model": "gpt-x"})
        # 账号安全键：默认禁用危险工具 → 拦截
        with pytest.raises(RuntimeError):
            tools.set_settings({"security_question": "你的宠物叫什么"})
        # 开危险开关 + 签发令牌 → 通过
        settings_service.save({"mcp_dangerous_enabled": "1"})
        token = tools.issue_confirm_token()
        tools.set_settings({"security_question": "你的宠物叫什么"},
                           confirm_token=token)
        assert settings_service.get("security_question") == "你的宠物叫什么"
    finally:
        settings_service.save({"mcp_dangerous_enabled": "0",
                               "mcp_confirm_token": "",
                               "security_question": "",
                               "video_quality": "720p",
                               "video_download_policy": "extract_only",
                               "collect_daily_limit": "50"})


def test_agent_settings_two_step_and_model_config(client):
    """agent 通道：安全设置直写；账号安全键两步确认；模型配置+连接测试接线。"""
    from app.services import agent_tools, llm_client, settings_service

    try:
        r = agent_tools.set_settings({"video_quality": "480p"})
        assert r["status"] == "ok"
        assert settings_service.get("video_quality") == "480p"
        # 危险键两步
        step1 = agent_tools.set_settings({"security_answer": "蓝猫"})
        assert step1["status"] == "pending_confirm"
        assert "security_answer" in str(step1["checklist"])
        done = agent_tools.confirm_request(step1["request_id"], approve=True)
        assert done["status"] == "ok"
        assert settings_service.get("security_answer") == "蓝猫"
        # 模型配置工具（MCP 侧）：保存后连接测试可调用（mock 不发真请求）
        from mcp_server import tools as mcp_tools

        saved = mcp_tools.set_model_config(temperature=0.5, max_tokens=1024)
        assert "llm_temperature" in saved["saved"]
        assert settings_service.get("llm_temperature") == "0.5"
        monkey_ok = {"ok": True, "message": "连接成功", "latency_ms": 3,
                     "model": "m"}
        orig = llm_client.test_connection
        llm_client.test_connection = lambda override=None: monkey_ok
        try:
            t = mcp_tools.test_model_connection("llm")
            assert t["ok"] is True
        finally:
            llm_client.test_connection = orig
        # 配置体检/向导状态（只读组合）
        ck = mcp_tools.config_checkup()
        assert "issues" in ck and "llm_configured" in ck
        wz = mcp_tools.wizard_status()
        assert "step1_model" in wz and "current_step" in wz
    finally:
        settings_service.save({"video_quality": "720p", "security_answer": "",
                               "llm_temperature": "0.3", "llm_max_tokens": "2048"})


# ---- 历史压缩纯函数（预算边界）----


def test_build_history_messages_keeps_tail(client):
    """压缩纯函数：预算内原样返回；超限时旧轮压缩、尾部保留。"""
    rows = [SimpleNamespace(role="user", content="短")]
    assert ao._build_history_messages(rows) == [{"role": "user", "content": "短"}]
    long_rows = [SimpleNamespace(role="user", content=f"第{i}轮" + "字" * 300)
                 for i in range(20)]
    out = ao._build_history_messages(long_rows, budget=1500)
    assert out[0]["role"] == "system" and "更早对话压缩摘要" in out[0]["content"]
    assert ao.TRUNC_MARK in out[0]["content"]
    assert out[-1]["content"].startswith("第19轮")  # 最新一条原样保留
    assert all(m["content"] != long_rows[0].content for m in out[1:])
