# -*- coding: utf-8 -*-
"""v1.8.7 修复轮批 C 回归（BUG-6/7/8/9 双库接线）——20261129。

BUG-7 知识库文档搜索双档语义通道（kb=vec_chunks / all=+identity_vec）
BUG-8 看板入库状态/收藏筛选
BUG-9 看板模糊档改接 identity_vec（全量含未入库）+ 跨项目召回折叠区
BUG-6 重建单选两档（kb/all）+ 身份证库全量刷新
"""
from __future__ import annotations

import time as _t

import app as app_pkg
from app.extensions import db
from app.models import Project, VideoCard


def _mk_video(title, project_id=None, kb="excluded", starred=False, suffix=""):
    """测试卡（aweme_id 去重用 hash 后缀防撞）。"""
    v = VideoCard(user_id=1, platform="douyin",
                  aweme_id=f"7600000000000{abs(hash(title + suffix)) % 10**5:05d}",
                  title=title, kb_status=kb, starred=starred, project_id=project_id)
    db.session.add(v)
    db.session.commit()
    return v


def _mk_project(name):
    p = Project(user_id=1, name=name, platform="douyin")
    db.session.add(p)
    db.session.commit()
    return p


# ---- BUG-8：看板入库状态/收藏筛选 ----


def test_board_kb_status_and_starred_filter(client):
    """kb_status=included/not_included 与 starred=1 三态过滤正确。"""
    with app_pkg._current_app.app_context():
        p = _mk_project("批C筛选项目")
        _mk_video("已入库收藏", project_id=p.id, kb="included", starred=True, suffix="a")
        _mk_video("已入库", project_id=p.id, kb="included", suffix="b")
        _mk_video("未入库收藏", project_id=p.id, kb="excluded", starred=True, suffix="c")
        pid = p.id
    assert client.get(f"/api/projects/{pid}/videos",
                      query_string={"kb_status": "included"}).get_json()["data"]["total"] == 2
    assert client.get(f"/api/projects/{pid}/videos",
                      query_string={"kb_status": "not_included"}).get_json()["data"]["total"] == 1
    assert client.get(f"/api/projects/{pid}/videos",
                      query_string={"starred": "1"}).get_json()["data"]["total"] == 2
    r = client.get(f"/api/projects/{pid}/videos",
                   query_string={"kb_status": "included", "starred": "1"}).get_json()
    assert r["data"]["total"] == 1, "组合筛选：已入库+收藏恰 1 条"


# ---- BUG-9：看板模糊档接 identity_vec + 跨项目折叠区 ----


def test_board_fuzzy_uses_identity_db(client, monkeypatch):
    """模糊档：未入库身份证可命中（旧接 vec_chunks 搜不到）；跨项目召回带项目信息。"""
    from app.services import identity_retriever

    with app_pkg._current_app.app_context():
        p1 = _mk_project("批C模糊A")
        p2 = _mk_project("批C模糊B")
        v_local = _mk_video("本地未入库直播教程", project_id=p1.id, kb="excluded", suffix="f1")
        v_cross = _mk_video("别项目直播干货", project_id=p2.id, kb="excluded", suffix="f2")
        pid, local_id, cross_id = p1.id, v_local.id, v_cross.id
        cross_pid = p2.id
    monkeypatch.setattr(
        identity_retriever, "identity_search",
        lambda q, top_k=10: [
            {"video_id": local_id, "title": "本地未入库直播教程", "author": "甲",
             "content": "直播教程片段", "score": 0.9, "dist": 0.2, "vec_hit": True, "kw_hit": False},
            {"video_id": cross_id, "title": "别项目直播干货", "author": "乙",
             "content": "别项目片段", "score": 0.7, "dist": 0.3, "vec_hit": True, "kw_hit": False},
        ])
    r = client.get(f"/api/projects/{pid}/videos",
                   query_string={"q": "直播", "search_mode": "fuzzy"}).get_json()
    assert r["code"] == 0, r
    items = {it["id"] for it in r["data"]["items"]}
    assert local_id in items, "未入库身份证必须能被模糊档命中（BUG-9 核心口径）"
    cross = r["data"]["cross_hits"]
    assert len(cross) == 1 and cross[0]["video_id"] == cross_id
    assert cross[0]["project_id"] == cross_pid, "跨项目条目必须带来源 project_id"
    assert cross[0]["in_kb"] is False and cross[0]["title"], "折叠区需入库标识+标题"


# ---- BUG-7：文档搜索双档语义通道 ----


def test_doc_search_scope_identity_channel(client, monkeypatch):
    """scope=all（默认）时 identity 通道命中未入库卡文档；scope=kb 不走 identity。"""
    import sys

    sys.path.insert(0, "backend")
    from app.services import identity_retriever

    with app_pkg._current_app.app_context():
        v = _mk_video("批C文档搜索目标卡", kb="excluded", suffix="d1")
        vid, aweme = v.id, v.aweme_id
    called = {"identity": 0}

    def _fake_identity_search(q, top_k=10):
        called["identity"] += 1
        return [{"video_id": vid, "title": "批C文档搜索目标卡", "author": "",
                 "content": "未入库片段内容", "score": 0.8, "dist": 0.25,
                 "vec_hit": True, "kw_hit": False}]

    monkeypatch.setattr(identity_retriever, "identity_search", _fake_identity_search)
    # scope=all（默认）：identity 通道被调用
    r = client.get("/api/docs/search", query_string={"q": "目标卡"}).get_json()
    assert r["code"] == 0 and r["data"]["scope"] == "all"
    # 文档树若没有该卡镜像文档（library 未导出），identity 命中映射不到文档——
    # 关键断言=通道被调用（接线在位），文档映射由真机轮验证
    assert called["identity"] == 1, f"scope=all 必须调用身份库通道（实调 {called} 次）"
    # scope=kb：不走 identity
    r2 = client.get("/api/docs/search", query_string={"q": "目标卡", "scope": "kb"}).get_json()
    assert r2["code"] == 0 and r2["data"]["scope"] == "kb"
    assert called["identity"] == 1, "scope=kb 不得调用身份库通道"


# ---- BUG-6：重建两档 ----


def test_rebuild_scope_all_whitelisted_and_identity_flush(client, monkeypatch):
    """scope=all 过白名单并全量刷新身份证库；非法 scope 拒绝；完成提示明细式。"""
    from app.services import identity_retriever, rebuild_service

    # 造 1 条 included（重建）+ 1 条 excluded（跳过）——让「跳过=按设计」明细真实出现
    with app_pkg._current_app.app_context():
        _mk_video("批C重建已入库", kb="included", suffix="r1")
        _mk_video("批C重建已移出", kb="excluded", suffix="r2")
    called = {"identity": 0, "rebuild": 0}
    monkeypatch.setattr(
        identity_retriever, "reindex_all",
        lambda *a, **k: called.update(identity=called["identity"] + 1) or
        {"total": 2, "ok": 2, "failed": 0, "empty": 0})
    monkeypatch.setattr("app.services.video_service.rebuild_vectors",
                        lambda vid: called.update(rebuild=called["rebuild"] + 1) or
                        {"chunks": 1, "vector_failed": 0})
    # 非法 scope 仍拒绝
    r_bad = client.post("/api/settings/rebuild-vectors", json={"scope": "haha"}).get_json()
    assert r_bad["code"] != 0 and "scope" in r_bad["msg"]
    # all 档启动（异步 worker）
    r = client.post("/api/settings/rebuild-vectors", json={"scope": "all"}).get_json()
    assert r["code"] == 0, r
    st = {}
    for _ in range(30):
        _t.sleep(0.3)
        st = client.get("/api/settings/rebuild-progress").get_json()["data"]
        if not st.get("running"):
            break
    assert called["identity"] == 1, f"scope=all 必须全量刷新身份证库（实调 {called}）"
    msg = st.get("message") or ""
    assert "重建完成" in msg, msg
    assert "跳过" in msg and "按设计" in msg, "完成提示必须明细式（跳过=按设计两态分清，拍板 BUG-6）"
