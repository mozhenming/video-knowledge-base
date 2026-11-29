# -*- coding: utf-8 -*-
"""0.3/0.4 任务进度明细与失败分类测试。

覆盖：
- classify_error：cookie/risk/network/other 分类
- CollectTask.to_dict：items 解析（坏 JSON 不崩）+ error_category 派生
- Collector._mark_item：逐条追加 + 分类 + commit 不炸
- GET /accounts/health：两平台结构（missing/unknown 口径）
- bili 状态设置键白名单
"""
from __future__ import annotations

import json


def test_classify_error():
    from app.utils.errors import classify_error

    assert classify_error("CookieInvalidError: 登录失效") == "cookie"
    assert classify_error("403 风控拦截 Argus") == "risk"
    assert classify_error("connection timeout 超时") == "network"
    assert classify_error("莫名其妙的问题") == "other"
    assert classify_error("") == "other"


def test_task_to_dict_items_and_category(client):
    """to_dict 解析 items_state（含坏 JSON 容错）并派生 error_category。"""
    import app as app_pkg
    from app.extensions import db
    from app.models import CollectTask

    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="测试夹",
                        status="success", progress=2, total_count=2,
                        success_count=1, fail_count=1,
                        last_error="403 风控拦截",
                        items_state=json.dumps([
                            {"title": "a", "status": "done", "note": "", "error": "", "category": ""},
                            {"title": "b", "status": "failed", "note": "",
                             "error": "CookieInvalid", "category": "cookie"},
                        ], ensure_ascii=False))
        db.session.add(t)
        db.session.commit()
        d = t.to_dict()
        assert d["error_category"] == "risk"
        assert len(d["items"]) == 2
        assert d["items"][1]["category"] == "cookie"
        # 坏 JSON 容错
        t.items_state = "{broken"
        d2 = t.to_dict()
        assert d2["items"] == []
        db.session.delete(t)
        db.session.commit()


def test_mark_item_appends(client):
    """_mark_item 顺序追加、失败带分类。"""
    import app as app_pkg
    from app.extensions import db
    from app.models import CollectTask

    with app_pkg._current_app.app_context():
        from app.adapters.douyin.collector import Collector

        t = CollectTask(user_id=1, type="collects", target_name="x")
        db.session.add(t)
        db.session.commit()
        c = Collector.__new__(Collector)  # 只测 _mark_item，不跑状态机
        c._mark_item(t, "视频A", "parsing")
        c._mark_item(t, "视频A", "done")
        c._mark_item(t, "视频B", "failed", error="403 风控拦截")
        items = json.loads(t.items_state)
        assert [i["status"] for i in items] == ["parsing", "done", "failed"]
        assert items[2]["category"] == "risk"
        db.session.delete(t)
        db.session.commit()


def test_accounts_health_structure(client):
    """GET /accounts/health：无配置时两平台 missing；结构完整。"""
    r = client.get("/api/accounts/health")
    body = r.get_json()
    assert body["code"] == 0, body
    d = body["data"]
    for plat in ("douyin", "bilibili"):
        assert plat in d
        for field in ("configured", "status", "hint", "checked_at"):
            assert field in d[plat], f"{plat}.{field}"
        assert d[plat]["status"] in ("valid", "invalid", "unknown", "missing")


def test_bili_status_keys_allowed():
    """0.3 新设置键过 KEYS 白名单（写入不被拒）。"""
    from app.models.setting import AppSetting

    assert "bili_cookie_status" in AppSetting.KEYS
    assert "bili_cookie_checked_at" in AppSetting.KEYS


def test_pause_semantics_distinct_from_cancel(client, monkeypatch):
    """0.7 R4：pause 置 paused（可续采），cancel 置 aborted——两者语义区分。"""
    import app as app_pkg
    from app.api import tasks as tasks_api
    from app.extensions import db
    from app.models import CollectTask

    launched = {"n": 0}
    monkeypatch.setattr(tasks_api, "_launch",
                        lambda *a, **k: launched.__setitem__("n", launched["n"] + 1))
    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="语义测试",
                        status="running")
        db.session.add(t)
        db.session.commit()
        tid = t.id
    r = client.post(f"/api/tasks/{tid}/pause")
    assert r.get_json()["code"] == 0
    assert r.get_json()["data"]["status"] == "paused", "pause 必须置 paused 而非 aborted"
    # paused 可续采（resume 接受并触发 _launch——这里 mock 不起真线程）
    r2 = client.post(f"/api/tasks/{tid}/resume")
    assert r2.get_json()["code"] == 0
    assert launched["n"] == 1
    # cancel 置 aborted（终态语义）
    r3 = client.post(f"/api/tasks/{tid}/cancel")
    assert r3.get_json()["data"]["status"] == "aborted"
    with app_pkg._current_app.app_context():
        db.session.delete(db.session.get(CollectTask, tid))
        db.session.commit()
