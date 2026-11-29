# -*- coding: utf-8 -*-
"""第一轮 C 组回归测试：设置页修复（D2/D7/B站扫码/模型设置契约现状）。

覆盖：
- D7：HTTPException 透传——POST /api/settings 返回 405 规范 JSON（不再被兜底吞成 500）；
  PUT /settings（inbox_token 生成口令的新调用路径）正常保存；
  非 API 路径的 HTTPException 保留 werkzeug 原响应；
- API 不存在路径仍走 SPA fallback 的 JSON 404（不被新 handler 干扰）；
- B站扫码 commit：缺 SESSDATA 分类报错；合法 Cookie 落设置键（与手动/自动同口径）；
- Cookie 智能识别 parse-cookie 纯本地解析（不发网络）；
- POST /settings/test-embedding 契约现状：未配置时返回 {ok,message,dims} 结构（零网络）。

跑法：.venv/Scripts/python.exe -m pytest backend/tests/test_round1_C_*.py -q
"""
from __future__ import annotations


def test_post_settings_returns_405_json_not_500(client):
    """D7：POST /api/settings 路由只注册 GET/PUT——应报 405 JSON，而非全局兜底 500。"""
    resp = client.post("/api/settings", json={"inbox_token": "x"})
    assert resp.status_code == 405, f"期望 405，实际 {resp.status_code}（被吞成 500 即 D7 未修）"
    body = resp.get_json()
    assert body is not None and body.get("code") == 405
    assert body.get("msg"), "405 响应应带可读 msg"


def test_put_settings_inbox_token_ok(client):
    """D7 前端 genInboxToken 改走 PUT /settings——口令保存成功。

    20261118 新契约：令牌类键在 GET /settings 脱敏口径下回显尾 4 位（不回明文）；
    明文仅供服务层单键 get（书签页校验通道）。
    """
    resp = client.put("/api/settings", json={"inbox_token": "round1c-test-token"})
    assert resp.status_code == 200
    assert resp.get_json()["code"] == 0
    got = client.get("/api/settings").get_json()
    masked = got["data"].get("inbox_token")
    assert masked != "round1c-test-token", "令牌不得明文回显（横向面收敛）"
    assert masked.endswith("oken"), "脱敏回显应保留尾 4 位便于辨识"
    from app.services import settings_service

    assert settings_service.get("inbox_token") == "round1c-test-token", "单键 get 仍回明文"


def test_method_not_allowed_on_get_only_endpoint(client):
    """任意 GET-only 端点收到错误方法都应 405 JSON（透传覆盖全站 API）。"""
    resp = client.delete("/api/settings/browse-dir")
    assert resp.status_code == 405
    body = resp.get_json()
    assert body is not None and body.get("code") == 405


def test_http_exception_on_non_api_path_keeps_werkzeug_response(client):
    """非 API 路径的 HTTPException 保留 werkzeug 原响应（SPA 页面不包 JSON）。"""
    resp = client.post("/some-spa-page")
    assert resp.status_code == 405, "页面路径 405 不应变成 500"
    assert resp.get_json() is None, "页面路径不应返回 JSON 包装"


def test_unknown_api_path_returns_json_404(client):
    """API 路径不存在走 SPA fallback 的 JSON 404（新 handler 不得干扰）。"""
    resp = client.get("/api/definitely-not-exists-round1c")
    assert resp.status_code == 404
    body = resp.get_json()
    assert body is not None and body.get("code") == 404


def test_bili_qr_commit_missing_secssdata_classified(client):
    """B站扫码 commit：Cookie 缺 SESSDATA 应分类报错（前端据此提示重新扫码）。"""
    resp = client.post("/api/accounts/bili-qr/commit", json={"cookie": "foo=bar"})
    body = resp.get_json()
    assert body["code"] != 0
    assert "SESSDATA" in body["msg"]


def test_bili_qr_commit_saves_cookie_setting(client):
    """B站扫码 commit：合法 Cookie 落设置键（valid 状态），与手动/自动通道同口径。

    验证走 GET /settings（纯读库）——不用 /imports/bili-cookie（其 validate 会发真实网络）。
    """
    resp = client.post(
        "/api/accounts/bili-qr/commit",
        json={"cookie": "SESSDATA=abc123; bili_jct=xyz"},
    )
    body = resp.get_json()
    assert body["code"] == 0, body.get("msg")
    got = client.get("/api/settings").get_json()
    assert got["data"].get("bili_cookie_status") == "valid"


def test_parse_cookie_smart_extract(client):
    """Cookie 智能识别（D2 四通道之一）：整段请求头本地提取 Cookie 串，零网络。"""
    text = (
        "GET / HTTP/1.1\nHost: www.douyin.com\n"
        "Cookie: sessionid=abc; sid_guard=def; ttwid=ghi\nUser-Agent: x"
    )
    resp = client.post("/api/accounts/parse-cookie", json={"text": text})
    body = resp.get_json()
    assert body["code"] == 0
    assert body["data"]["ok"] is True
    assert "sessionid=abc" in body["data"]["cookie"]


def test_test_embedding_unconfigured_returns_contract_shape(client):
    """POST /settings/test-embedding 契约现状：未配置时零网络返回 {ok,message,dims}。"""
    resp = client.post("/api/settings/test-embedding", json={"model_path": ""})
    body = resp.get_json()
    assert body is not None
    data = body.get("data") or {}
    assert "ok" in data and "message" in data and "dims" in data


def test_rebuild_endpoints_never_500(client):
    """B 组 /settings/rebuild-vectors、/settings/rebuild-progress 尚未上线时：
    请求必须回可读 JSON（404/405），绝不 500；B 组上线后（200）本用例仍成立。"""
    for method, path in (
        ("post", "/api/settings/rebuild-vectors"),
        ("get", "/api/settings/rebuild-progress"),
    ):
        resp = getattr(client, method)(path, json={} if method == "post" else None)
        assert resp.status_code != 500, f"{method} {path} 不应 500（D7 透传未覆盖）"
        body = resp.get_json()
        assert body is not None and "code" in body, f"{method} {path} 应返回 {{code,data,msg}} JSON"
