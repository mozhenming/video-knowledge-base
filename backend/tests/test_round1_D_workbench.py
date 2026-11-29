# -*- coding: utf-8 -*-
"""第一轮 D 组回归：概览工作台 + 小功能（D8/D5/条目2/条目16/条目7）。

覆盖：
- D8  三平台登录态查询：/accounts/login-status 三平台齐全；失败分类文案（过期/风控/网络）
- D5  ASR 状态接口形状：/settings/asr/status（前端置灰判据；三引擎全 false→hint 提示）
- 条目2 向导上一步：POST /wizard/step 可回退（已填数据不丢）；非法 step 拦截
- 条目16 删项目级联：DELETE /projects/<id> 逐条 delete_video（图谱联动被调用）+
      删项目 + 审计留痕 + 采集任务解绑；404 防护
- 条目7 演示数据强制排除：正式模式下演示条目不进问答引用/搜索结果；
      演示模式放行并打 is_demo 标（前端「演示」角标数据源）；seed 数据全量 is_demo=1
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db
from app.models import AuditLog, CollectTask, KnowledgeChunk, Project, VideoCard


def _make_card(aweme_id: str, is_demo: int = 0, project_id=None, title: str | None = None) -> int:
    v = VideoCard(user_id=1, project_id=project_id, platform="douyin",
                  aweme_id=aweme_id, title=title or f"测试{aweme_id}",
                  video_url=f"https://www.douyin.com/video/{aweme_id}",
                  is_demo=is_demo)
    db.session.add(v)
    db.session.commit()
    return v.id


def _cleanup_video(vid: int) -> None:
    KnowledgeChunk.query.filter_by(video_id=vid).delete()
    db.session.commit()
    v = db.session.get(VideoCard, vid)
    if v is not None:
        db.session.delete(v)
        db.session.commit()


# ---- D8：三平台登录态 ----


def test_login_status_three_platforms(client):
    """D8：页面加载取三平台登录态——抖音/B站/YouTube 三键齐全，YouTube 免登录。"""
    body = client.get("/api/accounts/login-status").get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert set(data) == {"douyin", "bilibili", "youtube"}
    for key in ("douyin", "bilibili"):
        assert "status" in data[key] and "hint" in data[key], data[key]
        assert data[key]["status"] in ("missing", "unknown", "valid", "invalid", "risk", "network")
    assert data["youtube"]["status"] == "guest"
    assert "免登录" in data["youtube"]["hint"]
    # 初装未配置：missing + 引导文案
    assert data["bilibili"]["status"] == "missing"
    assert data["bilibili"]["configured"] is False


def test_login_status_failure_classification(client):
    """D8：失败分类文案——cookie 过期/风控/网络 三类各有明确提示（保存/扫码后同口径）。"""
    from app.services import settings_service

    settings_service.save({"bili_cookie": "SESSDATA=fake; bili_jct=x"})
    cases = {"invalid": "过期", "risk": "风控", "network": "网络"}
    for status, kw in cases.items():
        settings_service.save({"bili_cookie_status": status})
        body = client.get("/api/accounts/login-status").get_json()
        bili = body["data"]["bilibili"]
        assert bili["configured"] is True
        assert bili["status"] == status
        assert kw in bili["hint"], f"{status} 应提示「{kw}」类文案：{bili['hint']}"


# ---- D5：ASR 状态（前端置灰判据） ----


def test_asr_status_shape_for_checkbox_gating(client):
    """D5：/settings/asr/status 返回 engine/ready/hint——三引擎全 false 时给配置引导。"""
    body = client.get("/api/settings/asr/status").get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert set(data["ready"]) == {"sensevoice", "whisper", "cloud"}
    assert "engine" in data and "hint" in data
    # 测试临时目录无模型/无云 Key → 全 false（前端据此把两个勾选框置灰 + tooltip）
    assert not any(data["ready"].values()), data["ready"]
    assert data["cloud_key_set"] is False
    assert data["hint"], "全不可用时必须有引导文案（前端 tooltip 口径）"
    assert "设置" in data["hint"] or "ASR" in data["hint"]


# ---- 条目2：向导上一步（步骤可回退、已填数据不丢） ----


def test_wizard_step_rollback_keeps_data(client):
    """POST /wizard/step 可回退到更小步骤；回退后已保存的模型配置仍在。"""
    # 先填好第 1 步（模型配置）
    r0 = client.put("/api/settings", json={"llm_base_url": "https://api.test/v1", "llm_model": "m1"})
    assert r0.get_json()["code"] == 0
    # 记录进度到第 3 步
    r1 = client.post("/api/wizard/step", json={"step": 3}).get_json()
    assert r1["code"] == 0 and r1["data"]["current_step"] == 3
    st = client.get("/api/wizard/status").get_json()["data"]
    assert st["current_step"] == 3
    assert st["step1_model"] is True
    # 回退到第 1 步
    r2 = client.post("/api/wizard/step", json={"step": 1}).get_json()
    assert r2["code"] == 0 and r2["data"]["current_step"] == 1
    st2 = client.get("/api/wizard/status").get_json()["data"]
    assert st2["current_step"] == 1
    assert st2["step1_model"] is True, "回退步骤不得清掉已填的模型配置"
    assert st2["step2_cookie"] is False


def test_wizard_step_invalid_rejected(client):
    """非法 step 拦截（越界/非数字）。"""
    for bad in (9, -1, "abc", None):
        body = client.post("/api/wizard/step", json={"step": bad}).get_json()
        assert body["code"] != 0, f"step={bad!r} 应被拒绝"


# ---- 条目16：删项目级联 ----


def test_project_delete_cascade(client, monkeypatch):
    """DELETE /projects/<id>：逐条 delete_video（图谱联动被调用）+ 删项目 + 审计 + 任务解绑。"""
    from app.services import knowledge_graph

    removed_docs: list[str] = []
    monkeypatch.setattr(knowledge_graph, "remove_doc", lambda doc_id: removed_docs.append(doc_id))

    with app_pkg._current_app.app_context():
        p = Project(user_id=1, name="级联删除测试", mode="manual")
        db.session.add(p)
        db.session.commit()
        pid = p.id
        vid1 = _make_card("7500000000000000401", project_id=pid)
        vid2 = _make_card("7500000000000000402", project_id=pid)
        task = CollectTask(user_id=1, project_id=pid, type="collects",
                           target_name="级联删除测试", status="success")
        db.session.add(task)
        db.session.commit()
        task_id = task.id

    body = client.delete(f"/api/projects/{pid}").get_json()
    assert body["code"] == 0, body
    assert body["data"]["deleted_videos"] == 2
    assert "级联清理" in body["msg"]

    with app_pkg._current_app.app_context():
        assert db.session.get(Project, pid) is None
        assert db.session.get(VideoCard, vid1) is None
        assert db.session.get(VideoCard, vid2) is None
        # 图谱联动逐条调用（doc_id = platform:aweme_id）
        assert sorted(removed_docs) == ["douyin:7500000000000000401", "douyin:7500000000000000402"]
        # 采集任务解绑（历史行保留可审计）
        t = db.session.get(CollectTask, task_id)
        assert t is not None and t.project_id is None
        # 审计留痕
        log = AuditLog.query.filter_by(action="project.delete").order_by(AuditLog.id.desc()).first()
        assert log is not None
        assert "级联删除测试" in (log.detail or "")


def test_project_delete_not_found(client):
    """删除不存在/越权项目 → 404 业务码。"""
    body = client.delete("/api/projects/999999").get_json()
    assert body["code"] == 404


# ---- 条目7：演示数据强制排除 ----


class _FakeFindIntent:
    keywords = ["测试"]
    folder_id = None
    intent = "find_video"


class _FakeKnowledgeIntent:
    keywords = ["测试"]
    folder_id = None
    intent = "knowledge"


def _mk_hit(aweme_id: str, is_demo: int, idx: int):
    """构造一条检索命中（演示/正式各一）。"""
    from app.services import rag_retriever

    vid = _make_card(aweme_id, is_demo=is_demo)
    c = KnowledgeChunk(video_id=vid, folder_id=None, content=f"c{idx} 测试内容", start_ts_ms=0)
    db.session.add(c)
    db.session.commit()
    v = db.session.get(VideoCard, vid)
    return rag_retriever.Hit(chunk=c, score=1.0, video=v, stale=False), vid


def test_demo_excluded_from_qa_results(client, monkeypatch):
    """正式模式：演示条目不进问答引用/卡片（找视频路径）。"""
    from app.services import qa_service, rag_retriever

    with app_pkg._current_app.app_context():
        hit_demo, vid_demo = _mk_hit("demo9001", 1, 1)
        hit_real, vid_real = _mk_hit("7500000000000000501", 0, 2)
        try:
            monkeypatch.setattr(rag_retriever, "hybrid_search", lambda *a, **k: [hit_demo, hit_real])
            monkeypatch.setattr(qa_service, "_verify_hits", lambda q, p: p)
            r = qa_service._find_video("测试", _FakeFindIntent(), "s-demo-1", 0.0)
            ids = {v["id"] for v in r["videos"]}
            assert vid_real in ids
            assert vid_demo not in ids, "演示条目不得进问答卡片"
            assert all(s.get("video_id") != vid_demo for s in r["sources"]), "演示条目不得进问答引用"
        finally:
            _cleanup_video(vid_demo)
            _cleanup_video(vid_real)


def test_demo_only_hits_become_unanswered(client, monkeypatch):
    """正式模式：只剩演示命中时按未收录处理（不得拿演示内容作答）。"""
    from app.services import knowledge_graph, qa_service, rag_retriever

    monkeypatch.setattr(knowledge_graph, "kg_context", lambda q: [])  # 零网络
    with app_pkg._current_app.app_context():
        hit_demo, vid_demo = _mk_hit("demo9002", 1, 3)
        try:
            monkeypatch.setattr(rag_retriever, "hybrid_search", lambda *a, **k: [hit_demo])
            r = qa_service._find_video("测试", _FakeFindIntent(), "s-demo-2", 0.0)
            assert r.get("unanswered") or not r["videos"], "演示命中不得支撑「找到了」"
            r2 = qa_service._ask_knowledge("测试", _FakeKnowledgeIntent(), "s-demo-3", 0.0,
                                           deep_think=False, knowledge_expand=False)
            assert r2.get("unanswered") or not r2["sources"], "演示片段不得进问答引用"
        finally:
            _cleanup_video(vid_demo)


def test_demo_kept_in_demo_mode_with_flag(client, monkeypatch):
    """演示模式：演示条目放行（演示视图用），并带 is_demo 供前端「演示」角标。"""
    from app.services import knowledge_graph, qa_service, rag_retriever, settings_service

    monkeypatch.setattr(knowledge_graph, "kg_context", lambda q: [])  # 零网络
    settings_service.save({"ui_mode": "demo"})
    with app_pkg._current_app.app_context():
        hit_demo, vid_demo = _mk_hit("demo9003", 1, 4)
        try:
            monkeypatch.setattr(rag_retriever, "hybrid_search", lambda *a, **k: [hit_demo])
            monkeypatch.setattr(qa_service, "_verify_hits", lambda q, p: p)
            r = qa_service._find_video("测试", _FakeFindIntent(), "s-demo-4", 0.0)
            assert any(v["id"] == vid_demo for v in r["videos"]), "演示模式应能演示检索命中"
            assert all(v["is_demo"] is True for v in r["videos"]), "演示条目带 is_demo 供角标"
        finally:
            _cleanup_video(vid_demo)


def test_search_strip_demo_in_results(client):
    """搜索结果过滤：正式模式剔除演示条目（前缀/local_video_id 双保险）；演示模式打标放行。"""
    with app_pkg._current_app.app_context():
        vid_demo = _make_card("demo9004", is_demo=1)
        vid_real = _make_card("7500000000000000601", is_demo=0)
        try:
            from app.api import search as search_api

            def _result():
                return {"groups": [{"direction": "本地", "items": [
                    {"aweme_id": "demo9004", "local_video_id": vid_demo, "in_library": True},
                    {"aweme_id": "mock_x", "local_video_id": None, "in_library": False},
                    {"aweme_id": "7500000000000000601", "local_video_id": vid_real, "in_library": True},
                ]}]}

            out = search_api._strip_demo(_result())
            items = out["groups"][0]["items"]
            assert [i["aweme_id"] for i in items] == ["7500000000000000601"], "演示条目不得进搜索结果"

            # 演示模式：放行并打 is_demo 标（前端「演示」角标）
            from app.services import settings_service

            settings_service.save({"ui_mode": "demo"})
            out2 = search_api._strip_demo(_result())
            items2 = out2["groups"][0]["items"]
            assert len(items2) == 3
            assert items2[0].get("is_demo") is True
            assert items2[1].get("is_demo") is True
            assert not items2[2].get("is_demo")
        finally:
            _cleanup_video(vid_demo)
            _cleanup_video(vid_real)


def test_qa_api_strip_demo_guard(client):
    """问答 API 层双保险：响应里演示条目被剔除（正式模式）。"""
    from app.api import qa as qa_api

    with app_pkg._current_app.app_context():
        vid_demo = _make_card("demo9005", is_demo=1)
        try:
            result = {
                "videos": [{"id": vid_demo, "is_demo": True}, {"id": 999999, "is_demo": False}],
                "sources": [{"video_id": vid_demo}, {"video_id": None}],
            }
            out = qa_api._strip_demo(result)
            assert [v["id"] for v in out["videos"]] == [999999]
            assert [s.get("video_id") for s in out["sources"]] == [None]
        finally:
            _cleanup_video(vid_demo)


def test_seed_demo_all_flagged_is_demo(client, monkeypatch):
    """seed_demo 合成数据全量 is_demo=1（检索强制排除的识别依据）。"""
    import sys
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import seed_demo

    # 复用当前测试 app（seed 内部的 create_app 换掉，避免二次建 app/落生产路径）
    monkeypatch.setattr(seed_demo, "create_app", lambda: app_pkg._current_app)
    with app_pkg._current_app.app_context():
        seed_demo.seed(force=True)
        total = VideoCard.query.count()
        flagged = VideoCard.query.filter_by(is_demo=1).count()
        assert total == len(seed_demo.DEMO_VIDEOS)
        assert flagged == total, "合成演示数据必须全部 is_demo=1"
        assert Project.query.count() == 2
        assert Project.query.filter_by(is_demo=1).count() == 2, "演示项目同样带 is_demo=1"
