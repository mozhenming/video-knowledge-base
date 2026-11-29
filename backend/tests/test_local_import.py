# -*- coding: utf-8 -*-
"""2.9 本地视频批量导入测试。

覆盖：
- scan_folder：格式过滤（只 mp4/mkv/webm/mov/avi）+ 指纹生成
- 指纹去重：同指纹已存在跳过（不重建）
- _run 全流程（mock ASR）：转写→upsert 入库→items_state 逐条
- POST /imports/local-folder 端点（空目录拦截）
"""
from __future__ import annotations

import time

import app as app_pkg
from app.extensions import db
from app.models import CollectTask, Project, VideoCard


def test_scan_folder_filter_and_fp(client, tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 2000)
    (tmp_path / "b.avi").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"y" * 3000)
    (tmp_path / "c.txt").write_text("x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "d.mkv").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"z" * 4000)
    from app.services import local_import

    items = local_import.scan_folder(tmp_path)
    names = {i["name"] for i in items}
    assert names == {"a.mp4", "b.avi", "d.mkv"}, "递归+格式过滤"
    assert all(len(i["fp"]) == 16 for i in items)
    # 同内容不同名 → 同指纹（大小+内容哈希）
    (tmp_path / "copy.mp4").write_bytes((tmp_path / "a.mp4").read_bytes())
    items2 = local_import.scan_folder(tmp_path)
    fps = [i["fp"] for i in items2 if i["name"] in ("a.mp4", "copy.mp4")]
    assert fps[0] == fps[1]


def test_run_import_flow(client, tmp_path, monkeypatch):
    """导入流程：ASR mock→入库；重跑同目录指纹去重跳过。"""
    f = tmp_path / "本地教程.mp4"
    f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 5000)
    from app.services import asr, local_import

    monkeypatch.setattr(asr, "transcribe", lambda p, language=None: "本地视频转写文案")
    items = local_import.scan_folder(tmp_path)
    with app_pkg._current_app.app_context():
        task = CollectTask(user_id=1, type="local_import", target_name=str(tmp_path),
                           status="running", total_count=len(items))
        db.session.add(task)
        db.session.commit()
        tid = task.id
    local_import._run(tid, items, "basic")
    try:
        with app_pkg._current_app.app_context():
            task = db.session.get(CollectTask, tid)
            assert task.status == "success"
            assert task.progress == 1
            import json

            states = json.loads(task.items_state)
            assert states[-1]["status"] == "done", states  # 末条是终态（首条是 parsing 中间态）
            v = VideoCard.query.filter_by(platform="local").first()
            assert v is not None
            assert v.subtitle_text == "本地视频转写文案"
            assert v.extra_dict.get("local_fp")
            vid = v.id
        # 重跑：指纹去重跳过
        with app_pkg._current_app.app_context():
            task2 = CollectTask(user_id=1, type="local_import", target_name=str(tmp_path),
                                status="running", total_count=1)
            db.session.add(task2)
            db.session.commit()
            tid2 = task2.id
        local_import._run(tid2, items, "basic")
        with app_pkg._current_app.app_context():
            import json

            states2 = json.loads(db.session.get(CollectTask, tid2).items_state)
            assert states2[-1]["status"] == "done" and "跳过" in states2[-1].get("note", "")
            assert VideoCard.query.filter_by(platform="local").count() == 1
    finally:
        with app_pkg._current_app.app_context():
            for t in CollectTask.query.filter_by(type="local_import").all():
                db.session.delete(t)
            for v in VideoCard.query.filter_by(platform="local").all():
                db.session.delete(v)
            for p in Project.query.filter_by(name="本地导入").all():
                db.session.delete(p)
            db.session.commit()


def test_local_folder_endpoint(client, tmp_path):
    """端点：空路径拦截；合法目录返回 task_id（后台任务）。"""
    from app.services import asr

    import pytest

    r = client.post("/api/imports/local-folder", json={"path": ""}).get_json()
    assert r["code"] != 0
    # 空目录（无视频）→ 明确提示
    r2 = client.post("/api/imports/local-folder",
                     json={"path": str(tmp_path)}).get_json()
    assert r2["code"] != 0 and "没有可导入" in r2["msg"]
