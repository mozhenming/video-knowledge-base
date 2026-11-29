# -*- coding: utf-8 -*-
"""R4.1-A 回归：5 处修复 + 3 处打通断点（2026-11-10 用户场景链路审计）。

覆盖：
- bug1 to_dict 透出 folder_suggest_id/folder_suggest_path（采纳建议按钮数据源）
- bug2 confirm-folder/batch-confirm 补 .md 搬家调度 + 批量补切块分类同步
- bug3 删除身份证联动清 .md 镜像（remove_video_md 不再是孤儿）
- 断点1 分类→身份证列表 API（/folders/<id>/videos，含子树/过滤）
- 断点2 分类树角标计数（直连+子树合计 roll up）
- 断点3 批量 set-kb API（单条失败不连坐）
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db
from app.models import Folder, Project, VideoCard


def _mk_video(user_id=1, title="测试卡", folder_id=None, kb="excluded",
              suggest_id=None, project_id=None):
    v = VideoCard(user_id=user_id, platform="bilibili",
                  aweme_id=f"BV{abs(hash(title)) % 10**10:010d}",
                  title=title, folder_id=folder_id, kb_status=kb,
                  folder_suggest_id=suggest_id)
    if project_id:
        v.project_id = project_id
    db.session.add(v)
    db.session.commit()
    return v


def _mk_folder(name, parent=None, path=None):
    f = Folder(user_id=1, name=name,
               path=path or (f"{parent.path}/{name}" if parent else name),
               level=(parent.level + 1) if parent else 1,
               parent_id=parent.id if parent else None)
    db.session.add(f)
    db.session.commit()
    return f


# ---- bug1：建议字段透出 ----

def test_to_dict_exposes_folder_suggest(client):
    with app_pkg._current_app.app_context():
        sug = _mk_folder("建议分类")
        v = _mk_video(title="建议透出测试", suggest_id=sug.id)
        d = v.to_dict()
        assert d["folder_suggest_id"] == sug.id
        assert d["folder_suggest_path"] == "建议分类", "建议路径必须透出（采纳按钮数据源）"
        d2 = _mk_video(title="无建议卡").to_dict()
        assert d2["folder_suggest_id"] is None and d2["folder_suggest_path"] is None


# ---- bug2：confirm 联动 ----

def test_confirm_folder_triggers_md_export(client, monkeypatch):
    """确认分类后 .md 必须搬家调度（此前漏调致文件滞留旧目录）。"""
    from app.api import videos as videos_mod

    calls = []
    monkeypatch.setattr("app.services.library_export.schedule_export",
                        lambda vid: calls.append(vid))
    with app_pkg._current_app.app_context():
        sug = _mk_folder("目标分类")
        v = _mk_video(title="确认搬家测试", suggest_id=sug.id)
        vid = v.id
    r = client.post(f"/api/videos/{vid}/confirm-folder", json={}).get_json()
    assert r["code"] == 0
    assert vid in calls, "confirm-folder 必须触发 .md 搬家"


def test_batch_confirm_syncs_chunks_and_md(client, monkeypatch):
    from app.services import embedding_service, library_export

    chunk_calls, md_calls = [], []
    monkeypatch.setattr(embedding_service, "update_folder_for_chunks",
                        lambda vid, fid: chunk_calls.append((vid, fid)))
    monkeypatch.setattr(library_export, "schedule_export",
                        lambda vid: md_calls.append(vid))
    with app_pkg._current_app.app_context():
        sug = _mk_folder("批量目标")
        v1 = _mk_video(title="批量A", suggest_id=sug.id, kb="included")
        v2 = _mk_video(title="批量B", suggest_id=sug.id, kb="excluded")
        ids = [v1.id, v2.id]
    r = client.post("/api/videos/batch-confirm-folder",
                    json={"video_ids": ids}).get_json()
    assert r["code"] == 0 and r["data"]["confirmed"] == 2
    assert len(md_calls) == 2, "批量确认也要触发 .md 搬家"
    assert any(c[0] == v1.id for c in chunk_calls), "已入库的必须同步切块分类"
    assert not any(c[0] == v2.id for c in chunk_calls), "未入库不同步切块"


# ---- bug3：删除清 .md ----

def test_delete_video_removes_md(client, monkeypatch):
    removed = []
    monkeypatch.setattr("app.services.library_export.remove_video_md",
                        lambda aweme_id: removed.append(aweme_id) or 1)
    with app_pkg._current_app.app_context():
        v = _mk_video(title="删除清md测试")
        vid, aweme = v.id, v.aweme_id
    from app.services import video_service

    with app_pkg._current_app.app_context():
        assert video_service.delete_video(vid) is True
    assert aweme in removed, "删身份证必须联动清 .md 镜像"


# ---- 断点1：分类→身份证 ----

def test_folder_videos_endpoint(client):
    with app_pkg._current_app.app_context():
        parent = _mk_folder("父分类")
        child = _mk_folder("子分类", parent=parent)
        v_p = _mk_video(title="父卡", folder_id=parent.id, kb="included")
        v_c = _mk_video(title="子卡", folder_id=child.id, kb="excluded")
        pid, cid = parent.id, child.id
        ids = (v_p.id, v_c.id)
    r = client.get(f"/api/folders/{pid}/videos").get_json()
    assert r["code"] == 0
    got = {i["title"] for i in r["data"]["items"]}
    assert {"父卡", "子卡"} <= got, "含子分类的身份证都要列出"
    r2 = client.get(f"/api/folders/{pid}/videos?include_children=0").get_json()
    got2 = {i["title"] for i in r2["data"]["items"]}
    assert "子卡" not in got2 and "父卡" in got2
    r3 = client.get(f"/api/folders/{pid}/videos?kb_status=included").get_json()
    got3 = {i["title"] for i in r3["data"]["items"]}
    assert got3 == {"父卡"}


# ---- 断点2：角标计数 ----

def test_folder_tree_badge_counts(client):
    with app_pkg._current_app.app_context():
        parent = _mk_folder("角标父")
        child = _mk_folder("角标子", parent=parent)
        _mk_video(title="角标1", folder_id=parent.id, kb="included")
        _mk_video(title="角标2", folder_id=child.id, kb="included")
        _mk_video(title="角标3", folder_id=child.id, kb="excluded")
        pid = parent.id
    r = client.get("/api/folders/tree").get_json()
    assert r["code"] == 0

    def find(nodes, name):
        for n in nodes:
            if n["name"] == name:
                return n
            hit = find(n.get("children") or [], name)
            if hit:
                return hit
        return None

    p = find(r["data"], "角标父")
    c = find(r["data"], "角标子")
    assert p["video_count_all"] == 3 and p["kb_count_all"] == 2, "父节点合计含子树"
    assert p["video_count"] == 1 and p["kb_count"] == 1, "直连计数"
    assert c["video_count_all"] == 2 and c["kb_count_all"] == 1


# ---- 断点3：批量 set-kb ----

def test_batch_set_kb(client, monkeypatch):
    monkeypatch.setattr("app.services.embedding_service.index_video",
                        lambda v: None)
    with app_pkg._current_app.app_context():
        v1 = _mk_video(title="批量kbA")
        v2 = _mk_video(title="批量kbB")
        ids = [v1.id, v2.id]
    r = client.post("/api/videos/batch-set-kb",
                    json={"video_ids": ids, "kb_status": "included"}).get_json()
    assert r["code"] == 0 and r["data"]["done"] == 2
    r2 = client.post("/api/videos/batch-set-kb",
                     json={"video_ids": ids + [999999], "kb_status": "included"}).get_json()
    assert r2["data"]["done"] == 2 and r2["data"]["failed"] == 1, "无效 id 不连坐"
    r3 = client.post("/api/videos/batch-set-kb",
                     json={"video_ids": ids, "kb_status": "bad"}).get_json()
    assert r3["code"] != 0, "非法状态拒绝"
    r4 = client.post("/api/videos/batch-set-kb", json={"video_ids": []}).get_json()
    assert r4["code"] != 0, "空列表拒绝"
