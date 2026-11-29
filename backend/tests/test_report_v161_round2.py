# -*- coding: utf-8 -*-
"""v1.6.1 第 2 轮修复回归（会话持久化/FSRS 本地化/任务标记完成/演示过滤/导出目录/残尸模型）。

覆盖：
- ⑪   学习老师会话复用（同视频未结束会话不再重复备课）+ /study/learn/sessions 列表
- ⑯   懒人助手 /agent/sessions 历史会话列表
- #23 FSRS 展示层转本地时区（_fmt_local）
- ⑨   partial 任务「标记完成」端点
- #15 正式模式任务列表隔离演示任务（project_id NULL 不被 NOT IN 误杀）
- 建议15 /export/reveal 打开导出留档目录（dry_run）
- ⑮   下载中断的 faster-whisper 残尸目录不再误列为可用模型
"""
from __future__ import annotations

from datetime import datetime

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def _mk_video(aweme="rv1", **kw):
    v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme,
                  title="会话测试视频", **kw)
    db.session.add(v)
    db.session.commit()
    return v.id


# ---- ⑪ 学习会话复用 + 列表 ----

def test_learn_session_reuse_and_list(client):
    with app_pkg._current_app.app_context():
        vid = _mk_video("lv1")
    try:
        r1 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        assert r1["code"] == 0 and r1["data"]["session_id"]
        sid = r1["data"]["session_id"]
        # 同视频再次开始 → 复用未结束会话（不重复备课、不换 session）
        r2 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        assert r2["code"] == 0
        assert r2["data"]["resumed"] is True
        assert r2["data"]["session_id"] == sid
        # 历史会话列表含该会话且带视频标题（前端下拉展示用）
        lst = client.get("/api/study/learn/sessions").get_json()
        assert lst["code"] == 0
        hit = next((s for s in lst["data"] if s["session_id"] == sid), None)
        assert hit is not None and hit.get("video_title")
    finally:
        with app_pkg._current_app.app_context():
            from app.models import StudyChatSession

            for s in StudyChatSession.query.filter_by(video_id=vid).all():
                db.session.delete(s)
            db.session.commit()
            v = db.session.get(VideoCard, vid)
            if v is not None:
                db.session.delete(v)
                db.session.commit()


# ---- ⑪ 孤儿会话过滤（20261113 遗留清理）----

def test_learn_sessions_hide_orphan(client):
    """视频已删/软删的学习会话不进历史列表（防「（无标题）」死会话污染下拉）。"""
    with app_pkg._current_app.app_context():
        vid_live = _mk_video("lv-orphan-live")
        vid_dead = _mk_video("lv-orphan-dead")
    sid_live = sid_dead = None
    try:
        r1 = client.post("/api/study/learn/start", json={"video_id": vid_live}).get_json()
        sid_live = r1["data"]["session_id"]
        r2 = client.post("/api/study/learn/start", json={"video_id": vid_dead}).get_json()
        sid_dead = r2["data"]["session_id"]
        lst = client.get("/api/study/learn/sessions").get_json()["data"]
        sids = [s["session_id"] for s in lst]
        assert sid_live in sids and sid_dead in sids  # 建时都在
        # 删视频（软删）→ 会话变孤儿 → 列表隐藏
        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, vid_dead)
            v.deleted_at = datetime.now()
            db.session.commit()
        lst2 = client.get("/api/study/learn/sessions").get_json()["data"]
        sids2 = [s["session_id"] for s in lst2]
        assert sid_dead not in sids2, "软删视频的会话不应出现在历史列表"
        assert sid_live in sids2, "正常会话不受影响"
    finally:
        with app_pkg._current_app.app_context():
            from app.models import StudyChatSession

            for s in StudyChatSession.query.filter(
                    StudyChatSession.session_id.in_([x for x in (sid_live, sid_dead) if x])).all():
                db.session.delete(s)
            db.session.commit()
            for vid in (vid_live, vid_dead):
                v = db.session.get(VideoCard, vid)
                if v is not None:
                    db.session.delete(v)
                db.session.commit()


# ---- ⑯ 助手会话列表 ----

def test_agent_sessions_list(client):
    with app_pkg._current_app.app_context():
        from app.models import AgentChat

        db.session.add_all([
            AgentChat(session_id="sess-aaa", role="user", content="帮我采集一条视频"),
            AgentChat(session_id="sess-aaa", role="assistant", content="好的"),
            AgentChat(session_id="sess-bbb", role="user", content="体检一下全库"),
        ])
        db.session.commit()
    res = client.get("/api/agent/sessions").get_json()
    assert res["code"] == 0
    sids = [s["session_id"] for s in res["data"]]
    assert "sess-aaa" in sids and "sess-bbb" in sids
    a = next(s for s in res["data"] if s["session_id"] == "sess-aaa")
    assert a["title"].startswith("帮我采集")
    assert a["msg_count"] == 1  # 只数 user 行


# ---- #23 FSRS 展示层本地时区 ----

def test_fmt_local_shows_local_time():
    from app.services.study_service import _fmt_local

    naive_utc = datetime.utcnow()  # 落库形态：naive UTC
    out = _fmt_local(naive_utc)
    parsed = datetime.strptime(out, "%m-%d %H:%M").replace(year=datetime.now().year)
    # 转本地后应≈当前本地时间（此前直接排 UTC 在 UTC+8 下会「下次到期显示成昨天」）
    assert abs((parsed - datetime.now()).total_seconds()) < 300


# ---- ⑨ 标记完成 ----

def test_task_mark_complete(client):
    from app.models import CollectTask

    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="差 2 条的收藏夹",
                        status="partial", progress=3, total_count=5)
        db.session.add(t)
        db.session.commit()
        tid = t.id
    res = client.post(f"/api/tasks/{tid}/complete").get_json()
    assert res["code"] == 0
    assert res["data"]["status"] == "success"
    with app_pkg._current_app.app_context():
        t2 = db.session.get(CollectTask, tid)
        assert t2.status == "success" and t2.finished_at is not None
        db.session.delete(t2)
        db.session.commit()


# ---- #15 演示任务隔离 ----

def test_list_tasks_excludes_demo(client):
    from app.models import CollectTask, Project

    with app_pkg._current_app.app_context():
        p_demo = Project(user_id=1, name="演示项目X", is_demo=1)
        p_real = Project(user_id=1, name="真实项目X")
        db.session.add_all([p_demo, p_real])
        db.session.commit()
        db.session.add_all([
            CollectTask(user_id=1, project_id=p_demo.id, type="collects",
                        target_name="demo1001", status="success"),
            CollectTask(user_id=1, project_id=p_real.id, type="collects",
                        target_name="真实任务", status="success"),
            CollectTask(user_id=1, project_id=None, type="manual_one",
                        target_name="单条入库", status="success"),
        ])
        db.session.commit()
        ids = (p_demo.id, p_real.id)
    res = client.get("/api/tasks").get_json()
    names = [t["target_name"] for t in res["data"]]
    assert "demo1001" not in names          # 演示任务隔离
    assert "真实任务" in names
    assert "单条入库" in names              # project_id NULL 不被 NOT IN 误杀（血泪#8）
    with app_pkg._current_app.app_context():
        db.session.query(CollectTask).filter(CollectTask.project_id.in_(ids)).delete()
        db.session.query(Project).filter(Project.id.in_(ids)).delete()
        db.session.commit()


# ---- 建议15 导出目录 reveal ----

def test_export_reveal_dry_run(client):
    res = client.post("/api/export/reveal", json={"dry_run": True}).get_json()
    assert res["code"] == 0
    assert res["data"]["dry_run"] is True
    assert "exports" in res["data"]["path"].replace("\\", "/").lower()


# ---- ⑮ 残尸模型不误列 ----

def test_model_scan_skips_incomplete_whisper(client):
    from app.services import model_scan

    root = model_scan.models_root()
    broken = root / "models--Systran--faster-whisper-base"
    (broken / "blobs").mkdir(parents=True, exist_ok=True)
    (broken / "blobs" / "abc123.incomplete").write_bytes(b"")  # 下载中断残尸
    okd = root / "models--Systran--faster-whisper-small"
    (okd / "snapshots" / "h1").mkdir(parents=True, exist_ok=True)
    (okd / "snapshots" / "h1" / "model.bin").write_bytes(b"x")  # 完整目录
    with app_pkg._current_app.app_context():
        names = [m["name"] for m in model_scan.list_asr_models()]
    assert "faster-whisper-base" not in names
    assert "faster-whisper-small" in names
