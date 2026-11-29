# -*- coding: utf-8 -*-
"""v1.8.4 懒人助手三档权限模式 + 人工放行（request_id）回归钉子。

覆盖：
- 三档行为矩阵：strict（写全问）/ standard（默认，只问危险）/ auto（全自动+明示）
- 人工放行契约：pending 响应无 confirm_token（令牌不进 LLM）；request_id 一次性；
  过期拒绝；approve=False 取消不执行；REST /api/agent/confirm 端点闭环
- 参数脱敏：密码类字段不出现在 pending 响应回显
不触网、不碰 backend/data/。
"""
from __future__ import annotations

import time

import pytest


@pytest.fixture()
def app_ctx(client):
    with client.application.app_context():
        yield


def _login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200


def _set_mode(mode: str) -> None:
    from app.services import settings_service

    settings_service.save({"agent_permission_mode": mode})


def _mk_video(aweme_id: str, title: str) -> int:
    from app.extensions import db
    from app.models import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme_id, title=title)
    db.session.add(v)
    db.session.commit()
    return v.id


def _del_video(vid: int) -> None:
    from app.extensions import db
    from app.models import VideoCard

    v = db.session.get(VideoCard, vid)
    if v is not None:
        db.session.delete(v)
        db.session.commit()


# ---- 三档行为矩阵 ----


def test_standard_mode_daily_direct_dangerous_pending(app_ctx):
    """standard（默认）：日常写直跑、危险操作挂待确认。"""
    from app.services import agent_tools

    _set_mode("standard")
    # 危险 → pending（且无 confirm_token——令牌不进 LLM 的核心契约）
    out = agent_tools.clear_library()
    assert out["status"] == "pending_confirm"
    assert out.get("request_id"), "应返回 request_id"
    assert "confirm_token" not in out, "令牌不得出现在工具结果（会进 LLM 上下文）"
    assert any("清空全库" in line for line in out["checklist"])
    # 日常写 → 直跑（enrich 不存在的视频返回受控错误而非 pending）
    daily = agent_tools.enrich_video(999999999)
    assert daily.get("status") != "pending_confirm", "standard 档日常写不应弹确认"
    # 清理 pending（避免影响后续用例）
    agent_tools._PENDING.clear()


def test_strict_mode_daily_also_pending(app_ctx):
    """strict：日常写也挂待确认（改动就问）。"""
    from app.services import agent_tools

    _set_mode("strict")
    out = agent_tools.enrich_video(999999999)
    assert out["status"] == "pending_confirm"
    assert out["action"] == "enrich_video"
    agent_tools._PENDING.clear()
    _set_mode("standard")


def test_auto_mode_dangerous_direct_with_notice(app_ctx):
    """auto：危险操作直接执行 + 「已自动执行」明示 + 审计。"""
    from app.services import agent_tools, settings_service

    _set_mode("auto")
    try:
        out = agent_tools.rebuild_all_vectors()
        assert out.get("status") != "pending_confirm", "auto 档不该弹确认"
        assert "已自动执行" in (out.get("notice") or ""), "auto 档危险操作必须明示"
    finally:
        _set_mode("standard")


def test_mode_default_is_standard(app_ctx):
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": ""})
    assert agent_tools._mode() == "standard", "键缺失/空值应回落默认 standard"
    settings_service.save({"agent_permission_mode": "nonsense"})
    assert agent_tools._mode() == "standard", "非法值应回落 standard"


# ---- 人工放行契约 ----


def test_confirm_request_one_shot_and_cancel(app_ctx):
    from app.services import agent_tools

    _set_mode("standard")
    vid = _mk_video("9100000000000000001", "钉子删除目标")
    try:
        out = agent_tools.delete_video(vid)
        assert out["status"] == "pending_confirm"
        rid = out["request_id"]
        # 取消 → 不执行
        cancel = agent_tools.confirm_request(rid, approve=False)
        assert cancel["status"] == "cancelled"
        from app.extensions import db
        from app.models import VideoCard

        # 夹具已持有 app 上下文，直接查询
        assert db.session.get(VideoCard, vid) is not None, "取消不得执行删除"
        # 重新发起 → 确认执行
        out2 = agent_tools.delete_video(vid)
        rid2 = out2["request_id"]
        done = agent_tools.confirm_request(rid2, approve=True)
        assert done["status"] == "ok"
        db.session.expire_all()
        assert db.session.get(VideoCard, vid) is None
        # 一次性：再确认同一 request_id → 拒绝
        again = agent_tools.confirm_request(rid2, approve=True)
        assert again["status"] == "error"
    finally:
        agent_tools._PENDING.clear()
        _del_video(vid)


def test_pending_expiry(app_ctx):
    from app.services import agent_tools

    _set_mode("standard")
    out = agent_tools.clear_library()
    rid = out["request_id"]
    agent_tools._PENDING[rid]["expires"] = time.time() - 1  # 强制过期
    res = agent_tools.confirm_request(rid, approve=True)
    assert res["status"] == "error"
    assert "过期" in res["message"]
    agent_tools._PENDING.clear()


def test_pending_idempotent_same_action_args(app_ctx):
    """同 action+args 未过期重复发起 → 复用同一 request_id（防重复弹窗）。"""
    from app.services import agent_tools

    _set_mode("standard")
    a = agent_tools.rebuild_all_vectors()
    b = agent_tools.rebuild_all_vectors()
    assert a["request_id"] == b["request_id"], "同动作重复发起应复用 request_id"
    agent_tools._PENDING.clear()


def test_pending_masks_sensitive_args(app_ctx):
    """密码类参数在 pending 回显中脱敏（真实参数只留服务端）。"""
    from app.services import agent_tools

    _set_mode("standard")
    out = agent_tools.change_password("admin123", "new-pass-456")
    assert out["status"] == "pending_confirm"
    assert out["args"].get("old_password") == "***"
    assert out["args"].get("new_password") == "***"
    # 服务端 pending 存的是真实值（放行时要执行）
    rid = out["request_id"]
    stored = agent_tools._PENDING[rid]["args"]
    assert stored["old_password"] == "admin123"
    agent_tools._PENDING.clear()


# ---- REST 端点闭环 ----


def test_rest_confirm_endpoint(client):
    _login(client)
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": "standard"})
    with client.application.app_context():
        out = agent_tools.clear_library()
        rid = out["request_id"]
    # 错误 request_id → 400
    r = client.post("/api/agent/confirm", json={"request_id": "nope-not-exist"})
    assert r.status_code == 200 and r.get_json()["code"] != 0
    # 空 request_id → 400
    r = client.post("/api/agent/confirm", json={})
    assert r.get_json()["code"] != 0
    # 正常放行（clear_library 空库场景直接成功）
    r = client.post("/api/agent/confirm", json={"request_id": rid})
    body = r.get_json()
    assert body["code"] == 0 and body["data"]["status"] == "ok"


def test_rest_confirm_requires_login(client):
    """未登录面 401。

    测试基建注意（20261118 探针实锤）：TESTING 模式下 FlaskClient preserve_context
    ——登录过一次的 app 里 g._login_user 泄漏到后续所有请求（连无 cookie 裸 client
    也认成已登录）。生产 WSGI 每请求独立 context 无此问题；验证鉴权面必须用
    「从未登录过的全新 app」（与 PROBE2 实测口径一致）。
    """
    import sys
    import tempfile
    from pathlib import Path

    from app.services import agent_tools, settings_service

    with client.application.app_context():
        settings_service.save({"agent_permission_mode": "standard"})
        out = agent_tools.clear_library()
        rid = out["request_id"]
    sys.path.insert(0, str(Path(__file__).parent))
    import conftest as cf

    tmp2 = Path(tempfile.mkdtemp(prefix="vkb_unauth_"))
    app2 = cf._make_app(tmp2)  # 全新 app：从未登录 → anonymous → 钩子 401
    raw = app2.test_client()
    r = raw.post("/api/agent/confirm", json={"request_id": rid})
    body = r.get_json() or {}
    assert r.status_code == 401 or body.get("code") == 401, f"未登录必须 401，实测 {r.status_code}/{body.get('code')}"
    agent_tools._PENDING.clear()


def test_set_settings_tier_split(app_ctx):
    """set_settings：纯日常键=daily 档；含安全键=危险档（standard 弹确认）。"""
    from mcp_server import tools as mcp_tools

    from app.services import agent_tools

    _set_mode("standard")
    risky_keys = set(mcp_tools.RISKY_SETTING_KEYS)
    assert risky_keys, "RISKY_SETTING_KEYS 不应为空（测试前提）"
    risky_key = sorted(risky_keys)[0]
    out = agent_tools.set_settings({risky_key: "x"})
    assert out["status"] == "pending_confirm", "含安全键应挂危险档确认"
    agent_tools._PENDING.clear()
    daily = agent_tools.set_settings({"collect_delay_min": "1.5"})
    assert daily.get("status") == "ok", "纯日常键 standard 档直写"
