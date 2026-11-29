# -*- coding: utf-8 -*-
"""v1.5 阶段 1 回归测试（1.1~1.3 采集稳定性与登录态）。

覆盖：
- 抖音持久 profile：默认持久不删；close 释放锁；临时 profile 才清理
- 跨进程 profile 锁：重复 acquire 报错
- 扫码登录状态机：start/status/cancel/commit（即焚）
- B站扫码登录：二维码生成/轮询状态码映射（86101/86090/86038）
- Cookie 健康三态：risk/network 不误判 invalid
"""
from __future__ import annotations

from pathlib import Path

import app as app_pkg
from app.extensions import db
from app.models import DouyinAccount


def test_profile_dir_is_persistent_and_in_data_root():
    """1.1：持久 profile 落 data/browser_profiles/douyin（备份随 data 走）。"""
    from app import config as cfg
    from app.adapters.douyin import browser_client

    d = browser_client.profile_dir()
    assert d.is_dir()
    assert Path(cfg.DATA_DIR) in d.parents


def test_persistent_profile_not_deleted_on_close(monkeypatch, tmp_path):
    """1.1：持久 profile close 不删（登录态住在里面）；临时 profile 才删。"""
    from app.adapters.douyin import browser_client

    prof = tmp_path / "prof"
    prof.mkdir()
    (prof / "cookies.dat").write_bytes(b"x")
    c = browser_client.BrowserDouyinClient(persistent=True, user_data_dir=str(prof))
    c._is_temp_profile = False
    c.close()
    assert (prof / "cookies.dat").exists(), "持久 profile 绝不能被 close 删除"

    tprof = tmp_path / "tprof"
    tprof.mkdir()
    c2 = browser_client.BrowserDouyinClient(persistent=False)
    c2._user_data_dir = str(tprof)
    c2._is_temp_profile = True
    c2.close()
    assert not tprof.exists(), "临时 profile close 应清理"


def test_profile_lock_blocks_second_acquire(tmp_path):
    """1.1：同一 profile 目录二次 acquire 报错（跨进程独占）。"""
    from app.adapters.douyin.browser_client import _ProfileLock

    lock = _ProfileLock(tmp_path)
    lock.acquire()
    try:
        lock2 = _ProfileLock(tmp_path)
        try:
            lock2.acquire()
            second_ok = True
        except RuntimeError:
            second_ok = False
        assert not second_ok, "同目录第二个实例应被拒"
    finally:
        lock.release()


def test_profile_lock_reusable_after_release(tmp_path):
    """1.1：释放后可重新 acquire。"""
    from app.adapters.douyin.browser_client import _ProfileLock

    lock = _ProfileLock(tmp_path)
    lock.acquire()
    lock.release()
    lock2 = _ProfileLock(tmp_path)
    lock2.acquire()
    lock2.release()


def test_qr_login_status_idle():
    """1.1：扫码登录状态查询（初始 idle）。"""
    r = app_pkg  # noqa: F841
    from app.adapters.douyin import profile_login

    st = profile_login.status()
    assert set(st) >= {"state", "msg", "has_cookie"}


def test_qr_login_cookie_is_one_shot(client):
    """1.1：Cookie 即焚——take 后再取为空；未登录时 commit 拦截。"""
    from app.adapters.douyin import profile_login

    r = client.post("/api/accounts/qr-login/commit").get_json()
    assert r["code"] != 0, "未登录时 commit 应拦截"

    with profile_login._LOCK:
        profile_login._state.update(state="logged_in", cookie="sessionid=abc")
    r2 = client.post("/api/accounts/qr-login/commit").get_json()
    assert r2["code"] == 0, r2
    # 即焚：再 commit 失败
    r3 = client.post("/api/accounts/qr-login/commit").get_json()
    assert r3["code"] != 0


def test_bilibili_qrcode_status_mapping(monkeypatch):
    """1.2：B站扫码轮询状态码映射（86101 待扫码 / 86090 已扫 / 86038 过期）。"""
    from app.adapters.bilibili import qrcode as bili_qr

    class _R:
        def __init__(self, code, url=""):
            self._code = code
            self._url = url

        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0, "data": {
                "url": self._url, "qrcode_key": "k1",
                "code": self._code,
                "cookie_info": {"cookies": [
                    {"name": "SESSDATA", "value": "s1"},
                    {"name": "bili_jct", "value": "j1"},
                ]},
            }}

        @property
        def cookies(self):
            class _Jar:
                jar = []
            return _Jar()

    seen = {}

    def fake_get(url, **kw):
        seen["url"] = url
        if "generate" in url:
            return _R(0, "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=k1")
        return _R(86101)

    monkeypatch.setattr(bili_qr.httpx, "get", fake_get)
    out = bili_qr.create_qrcode()
    assert out["qrcode_key"] == "k1" and out["qr_url"].startswith("https://")
    st = bili_qr.poll_qrcode("k1")
    assert st["status"] == "pending"

    monkeypatch.setattr(bili_qr.httpx, "get",
                        lambda url, **kw: _R(86090) if "poll" in url else _R(0, "x"))
    assert bili_qr.poll_qrcode("k1")["status"] == "scanned"
    monkeypatch.setattr(bili_qr.httpx, "get",
                        lambda url, **kw: _R(86038) if "poll" in url else _R(0, "x"))
    assert bili_qr.poll_qrcode("k1")["status"] == "expired"


def test_bilibili_qrcode_poll_success_saves_cookie(client, monkeypatch):
    """1.2：轮询成功 → SESSDATA 落设置键（bili_cookie_status=valid）。"""
    from app.adapters.bilibili import qrcode as bili_qr
    from app.services import settings_service

    class _R:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0, "data": {
                "code": 0,
                "cookie_info": {"cookies": [
                    {"name": "SESSDATA", "value": "s2"},
                    {"name": "bili_jct", "value": "j2"},
                    {"name": "DedeUserID", "value": "12"},
                    {"name": "buvid3", "value": "b3"},
                ]},
            }}

        @property
        def cookies(self):
            class _Jar:
                jar = []
            return _Jar()

    monkeypatch.setattr(bili_qr.httpx, "get", lambda url, **kw: _R())
    st = bili_qr.poll_qrcode("k1")
    assert st["status"] == "ok"
    r = client.post("/api/accounts/bili-qr/commit",
                    json={"cookie": st["cookie"]}).get_json()
    assert r["code"] == 0, r
    assert "SESSDATA=s2" in (settings_service.get("bili_cookie") or "")
    assert settings_service.get("bili_cookie_status") == "valid"


def test_cookie_status_from_detail_tri_state():
    """1.3：risk/network 不是 invalid（误报过期修复——分类映射）。"""
    from app.services.cookie_health import status_from_detail

    assert status_from_detail({"ok": True}) == "valid"
    assert status_from_detail({"ok": False, "reason": "risk_control"}) == "risk"
    assert status_from_detail({"ok": False, "reason": "network"}) == "network"
    assert status_from_detail({"ok": False, "reason": "rejected"}) == "invalid"
    assert status_from_detail({"ok": False, "reason": "missing_auth_keys"}) == "invalid"


def test_cookie_health_keeps_valid_on_risk(client, monkeypatch):
    """1.3：原 valid + 新探测 risk → 保留 valid（用户不被误报过期）。"""
    import app as app_pkg
    from app.extensions import db
    from app.models import DouyinAccount
    from app.services import cookie_health, crypto_service

    with app_pkg._current_app.app_context():
        acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
        if acc is None:
            acc = DouyinAccount(user_id=1, cookie_cipher=crypto_service.encrypt("sessionid=x"),
                                cookie_status="valid", source="manual", is_active=1)
            db.session.add(acc)
        else:
            acc.cookie_status = "valid"
        db.session.commit()
        acc.cookie_status = cookie_health._apply_status(acc, "risk")
        db.session.commit()
        assert acc.cookie_status == "valid", "risk 不应覆盖 valid"

        # invalid（真过期）才覆盖
        acc.cookie_status = cookie_health._apply_status(acc, "invalid")
        db.session.commit()
        assert acc.cookie_status == "invalid"


def test_sid_guard_expiry_parse():
    """1.3：sid_guard 到期解析（best-effort）+ 临近到期预警。"""
    from datetime import datetime, timedelta

    from app.services.cookie_health import expiry_summary, parse_sid_guard_expiry

    issue = int(datetime.now().timestamp())
    duration = 2 * 86400  # 2 天后到期 → expiring_soon
    cookie = f"sessionid=abc; sid_guard=x%7C{issue}%7C{duration}%7C1"
    exp = parse_sid_guard_expiry(cookie)
    assert exp is not None
    s = expiry_summary(cookie)
    assert s["expiring_soon"] is True
    assert parse_sid_guard_expiry("sessionid=abc") is None  # 无 sid_guard
    assert expiry_summary("sessionid=abc")["expires_at"] is None


def test_eta_ewma_and_stage(client):
    """1.4：EWMA(α=0.2) 平滑吞吐；样本<5 不显示 ETA；stage/pause_reason 入 to_dict。"""
    from app.adapters.douyin.collector import Collector
    from app.models import CollectTask

    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x",
                        status="running", total_count=100, progress=10,
                        stage="paging", pause_reason="user")
        db.session.add(t)
        db.session.commit()
        c = Collector(t.id)
        # 样本 1~4：EWMA 有值但 ETA 空（宁缺毋假）
        for i in range(4):
            c._update_eta(t, elapsed_sec=10.0, done_in_page=2)
        assert t.ewma_sec_per_item == 5.0
        assert t.eta_seconds is None
        # 第 5 个样本：ETA 出现 = (100-10) × 5 = 450
        c._update_eta(t, elapsed_sec=10.0, done_in_page=2)
        assert t.ewma_samples == 5
        assert t.eta_seconds == 450
        # EWMA 平滑：新样本 1 秒/条 → 0.2*1 + 0.8*5 = 4.2
        c._update_eta(t, elapsed_sec=1.0, done_in_page=1)
        assert abs(t.ewma_sec_per_item - 4.2) < 1e-6
        d = t.to_dict()
        assert d["stage"] == "paging" and d["pause_reason"] == "user"
        assert d["eta_seconds"] == int(90 * t.ewma_sec_per_item)
        assert d["eta_confidence"] > 0
        # done_in_page=0 不更新（防除零/脏样本）
        before = t.ewma_sec_per_item
        c._update_eta(t, elapsed_sec=10.0, done_in_page=0)
        assert t.ewma_sec_per_item == before
        db.session.delete(t)
        db.session.commit()


# ---- 1.5 零摩擦入库入口 ----

def test_inbox_token_required_and_normalize(client):
    """1.5：无 token 403；内网/非白名单域名拒绝；跟踪参数被清理。"""
    from app.api.inbox import normalize_url

    # 未配置 token → 页面 403 / 提交 403
    r = client.get("/api/inbox-page?url=https://www.bilibili.com/video/BV1xx&title=t&token=x")
    assert r.status_code == 403
    r2 = client.post("/api/inbox", data={"url": "https://www.bilibili.com/video/BV1xx",
                                         "token": "x"}).get_json()
    assert r2["code"] == 403

    # 域名白名单 + 规范化
    assert normalize_url("https://www.bilibili.com/video/BV1?spm_id_from=x&utm_source=share") == \
        "https://www.bilibili.com/video/BV1?spm_id_from=x"
    assert normalize_url("file:///etc/passwd") is None
    assert normalize_url("http://192.168.1.1/x") is None
    assert normalize_url("https://evil.com/x") is None
    assert normalize_url("https://v.douyin.com/abc/") is not None


def test_inbox_flow_with_token(client, monkeypatch):
    """1.5：配 token 后确认页可开；重复入库不重建；新链接调 single_import_impl。"""
    from app.api import inbox as inbox_api
    from app.services import settings_service

    settings_service.save({"inbox_token": "tok123"})
    monkeypatch.setattr(inbox_api, "_existing", lambda u, p: {"exists": False,
                                                              "video_id": "BV1test", "title": ""})
    called = {}

    def _fake_impl(payload):
        called["url"] = payload.get("url")
        return {"code": 0, "msg": "已入库", "data": {}}

    import app.api.imports as imports_mod

    monkeypatch.setattr(imports_mod, "single_import_impl", _fake_impl)
    r = client.get("/api/inbox-page?url=https://www.bilibili.com/video/BV1test"
                   "&title=测试&t=1&utm_source=x&token=tok123")
    assert r.status_code == 200 and "加入知识库" in r.get_data(as_text=True)
    r2 = client.post("/api/inbox", data={"url": "https://www.bilibili.com/video/BV1test",
                                         "title": "测试", "token": "tok123"}).get_json()
    assert r2["code"] == 0
    assert "utm_source" not in (called.get("url") or ""), "跟踪参数应被清理"

    # 已存在 → 不重复建档
    monkeypatch.setattr(inbox_api, "_existing", lambda u, p: {"exists": True,
                                                              "video_id": "BV1test", "title": "旧"})
    r3 = client.post("/api/inbox", data={"url": "https://www.bilibili.com/video/BV1test",
                                         "token": "tok123"}).get_json()
    assert r3["code"] == 0 and r3["data"]["created"] is False
    settings_service.save({"inbox_token": ""})


def test_inbox_rate_limit(client, monkeypatch):
    """1.5：限频 10 次/分钟。"""
    from app.api import inbox as inbox_api
    from app.services import settings_service

    settings_service.save({"inbox_token": "tok456"})
    inbox_api._hits.clear()
    codes = []
    for _ in range(11):
        r = client.post("/api/inbox", data={"url": "https://www.bilibili.com/video/BV1x",
                                            "token": "tok456"})
        codes.append(r.get_json()["code"])
    assert codes[-1] == 429, "第 11 次应被限频"
    inbox_api._hits.clear()
    settings_service.save({"inbox_token": ""})


def test_task_stage_and_resume_count(client, monkeypatch):
    """1.4：resume 计数与 stage/to_dict 字段。"""
    from app.api import tasks as tasks_api
    from app.models import CollectTask

    monkeypatch.setattr(tasks_api, "_launch", lambda *a, **k: None)
    with app_pkg._current_app.app_context():
        t = CollectTask(user_id=1, type="collects", target_name="x", status="paused")
        db.session.add(t)
        db.session.commit()
        tid = t.id
    try:
        client.post(f"/api/tasks/{tid}/resume")
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            assert (t.resume_count or 0) == 1
            assert t.to_dict()["resume_count"] == 1
    finally:
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, tid)
            if t:
                db.session.delete(t)
                db.session.commit()
