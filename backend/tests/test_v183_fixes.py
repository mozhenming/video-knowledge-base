# -*- coding: utf-8 -*-
"""20261118 修复轮回归钉子（从零安装测试 + 三路安全审计的修复面）。

覆盖：
- 向量链：need_rebuild_info 空表+维度不一致必须触发（全新安装语义检索断链根修）
- 版本弹窗：changelog 从 PROJECT_ROOT/docs 解析（此前只读 backend/docs 永远走内置简表）
- inbox：限频提前到 token 校验之前（失败路径同样计数，防恶意页面爆破）
- agent 危险动作：受 mcp_dangerous_enabled 开关管制（对齐「agent 不可绕过」承诺）
- 令牌脱敏：get_all 不回显 mcp_token/inbox_token/mcp_confirm_token 明文
- GET→POST：/videos/<id>/rebuild-vectors 写端点拒绝 GET
- 免密登出：响应带 auto_login_enabled 标志
- wikilink 双链：白名单放行 class/data-title，onclick/ javascript: 仍被拦截
- 抖音短链：302 落点非抖音系域名一律拒绝
不触网、不跑真 onnx 推理、不碰 backend/data/。
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def app_ctx(client):
    """service 层直调需要 app context（库=client 的独立临时库）。"""
    with client.application.app_context():
        yield


def _login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, "测试登录失败"


def _make_emb_model(name: str = "v183-emb", dims: int = 640) -> str:
    from app.services import model_scan

    d = model_scan.models_root() / "embedding" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.onnx").write_bytes(b"\x08\x07fake")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    (d / "config.json").write_text('{"hidden_size": %d}' % dims, encoding="utf-8")
    return str(d)


# ---- 1) need_rebuild_info：空表 + 维度不一致 → True（全新安装根修） ----


def _recreate_vec_table(dims: int) -> None:
    """测试自建指定维度空表（app 夹具启动时已按默认维度建表，须先 DROP）。"""
    from app.services.vector_store import vec_conn, init_vector_tables

    with vec_conn() as conn:
        conn.execute("DROP TABLE IF EXISTS vec_chunks")
        conn.execute("DROP TABLE IF EXISTS identity_vec")
    init_vector_tables(dims=dims)


def test_need_rebuild_dims_mismatch_on_empty_table(app_ctx):
    from app.services import model_scan, settings_service

    # 空表建在 512 维，本地模型 640 维——旧行为空表直接 False（bug），修复后必须 True
    _recreate_vec_table(512)
    path = _make_emb_model("v183-mismatch", dims=640)
    settings_service.save({"emb_model_path": path, "local_embed_enabled": "1"})
    try:
        info = model_scan.need_rebuild_info()
        assert info["need_rebuild"] is True, "空表+维度不一致必须触发重建判定"
        assert "维度" in info["reason"]
    finally:
        settings_service.save({"emb_model_path": "", "local_embed_enabled": "1"})


def test_need_rebuild_dims_match_on_empty_table(app_ctx):
    from app.services import model_scan, settings_service

    # 空表 + 维度一致 → 不空转（False）
    _recreate_vec_table(640)
    path = _make_emb_model("v183-match", dims=640)
    settings_service.save({"emb_model_path": path, "local_embed_enabled": "1"})
    try:
        info = model_scan.need_rebuild_info()
        assert info["need_rebuild"] is False
    finally:
        settings_service.save({"emb_model_path": "", "local_embed_enabled": "1"})


# ---- 2) changelog 路径：PROJECT_ROOT/docs 可达（版本弹窗根修） ----


def test_changelog_resolved_from_project_root(app_ctx):
    import os
    from pathlib import Path

    from app.api.stats import _builtin_changelog, _load_changelog
    from app import config as cfg

    root_docs = Path(cfg.PROJECT_ROOT) / "docs" / "CHANGELOG.md"
    if not root_docs.is_file():
        pytest.skip("当前环境无 PROJECT_ROOT/docs/CHANGELOG.md（发行校验环境）")
    entries = _load_changelog()
    builtin = _builtin_changelog()
    assert entries, "changelog 不应为空"
    # 开发区/发行包 CHANGELOG 顶部为 v1.8.x 小节——若仍解析到内置简表（v1.6.1 止）即路径未修
    latest_os = os.environ.get("VKB_CHANGELOG_LATEST", "")
    if latest_os:
        assert any(e["ver"] == latest_os for e in entries), f"changelog 应含 {latest_os}"
    assert entries != builtin or any(str(e["ver"]).startswith("v1.8") for e in entries), \
        "仍解析到内置简表=路径修复未生效"


# ---- 3) inbox：限频提前（错误 token 打满也吃 429） ----


def test_inbox_rate_limits_before_token_check(client):
    from app.api import inbox as inbox_mod

    inbox_mod._hits.clear()
    last = None
    for _ in range(inbox_mod._RATE_MAX + 3):
        last = client.get("/api/inbox-page", query_string={
            "url": "https://www.bilibili.com/video/BV1xx411c7mD", "token": "wrong-token"})
    assert last is not None and last.status_code == 429, \
        "错误 token 打满窗口后应返回 429（限频必须先于 token 校验）"
    inbox_mod._hits.clear()


# ---- 4) agent 写/危险动作：三档权限（v1.8.4 改造，详细矩阵见 test_v184_permissions） ----


def test_agent_dangerous_gated_by_switch(app_ctx):
    """standard 档（默认）：危险操作挂待确认，且令牌不进工具结果。"""
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": "standard"})
    out = agent_tools.call("clear_library", {})
    assert isinstance(out, dict) and out.get("status") == "pending_confirm"
    assert out.get("request_id") and "confirm_token" not in out
    agent_tools._PENDING.clear()


def test_agent_delete_video_gated(app_ctx):
    from app.services import agent_tools, settings_service

    settings_service.save({"agent_permission_mode": "auto"})
    out = agent_tools.call("delete_video", {"video_id": 1})
    assert isinstance(out, dict) and out.get("status") != "pending_confirm"
    settings_service.save({"agent_permission_mode": "standard"})


# ---- 5) 令牌脱敏：get_all 不回明文，单键 get 仍明文（mcp_status 通道不受影响） ----


def test_token_masked_in_get_all(app_ctx):
    from app.services import settings_service

    full = "tok-abcd1234efgh5678"
    settings_service.save({"mcp_token": full, "inbox_token": "short1"})
    masked = settings_service.get_all(mask_secrets=True)
    assert masked.get("mcp_token") != full, "mcp_token 不得明文回显"
    assert masked["mcp_token"].endswith("5678"), "脱敏保留尾 4 位便于辨识"
    assert masked.get("inbox_token") == "******", "短令牌完全遮蔽"
    assert settings_service.get("mcp_token") == full, "单键 get 明文（mcp_status 通道）"
    plain = settings_service.get_all(mask_secrets=False)
    assert plain.get("mcp_token") == full


def test_save_ignores_masked_token_echo(app_ctx):
    """第三轮复审 🟡-1 钉子：save() 收到脱敏串回显视为未修改（防线与 SECRET_KEYS 对称）。"""
    from app.services import settings_service

    real = "inbox-real-token-0001"
    settings_service.save({"inbox_token": real})
    masked = settings_service.get_all(mask_secrets=True).get("inbox_token")
    assert masked != real
    # 模拟「前端全量回写 get_all 快照」：把脱敏串原样 save 回去
    settings_service.save({"inbox_token": masked})
    assert settings_service.get("inbox_token") == real, "脱敏串回显不得覆盖库中真值"
    # 真实新令牌（非脱敏形态）仍可正常写入
    settings_service.save({"inbox_token": "inbox-new-token-0002"})
    assert settings_service.get("inbox_token") == "inbox-new-token-0002"


def test_restore_quota_blocks_bomb(tmp_path, app_ctx):
    """第三轮复审 🟡-2 钉子：解压总量配额（模块级常量，monkeypatch 注入小配额验证）。"""
    import zipfile as _zip

    from app.services import backup_service

    # 构造合法外壳的备份包（manifest+vkb.db 成员，解压总量超注入的小配额）
    bomb = tmp_path / "bomb.zip"
    with _zip.ZipFile(bomb, "w") as zf:
        zf.writestr("manifest.json", "{}")
        zf.writestr("vkb.db", b"\x00" * (10 * 1024 * 1024))  # 解压 10MB
    import app.services.backup_service as bs

    original = bs.RESTORE_UNCOMPRESSED_QUOTA
    bs.RESTORE_UNCOMPRESSED_QUOTA = 1024 * 1024  # 1MB
    try:
        with pytest.raises(ValueError, match="解压总量超过上限"):
            bs.stage_restore(bomb)
    finally:
        bs.RESTORE_UNCOMPRESSED_QUOTA = original
    # 正常小包不受影响
    small = tmp_path / "small.zip"
    with _zip.ZipFile(small, "w") as zf:
        zf.writestr("manifest.json", "{}")
        zf.writestr("vkb.db", b"\x00" * 1024)
    bs.RESTORE_UNCOMPRESSED_QUOTA = 1024 * 1024
    try:
        out = bs.stage_restore(small)
        assert out.get("includes_videos") is False
    finally:
        bs.RESTORE_UNCOMPRESSED_QUOTA = original


# ---- 6) /videos/<id>/rebuild-vectors 拒绝 GET ----


def test_video_rebuild_vectors_rejects_get(client):
    _login(client)
    r = client.get("/api/videos/1/rebuild-vectors")
    # GET 不得触发写：路由层 405；或被 SPA 兜底规则接住返回 404——两者都达成安全属性
    assert r.status_code in (404, 405), \
        f"写端点必须 POST（GET 会被跨站顶级导航触发），实测 {r.status_code}"


# ---- 7) 免密登出：响应带标志与提示 ----


def test_logout_reports_auto_login_state(client):
    from app.services import settings_service

    _login(client)
    with client.application.app_context():
        settings_service.save({"local_auto_login": "1"})
    r = client.post("/api/auth/logout")
    body = r.get_json()
    assert body["data"]["auto_login_enabled"] is True
    assert "免密" in body["msg"]
    with client.application.app_context():
        settings_service.save({"local_auto_login": "0"})


# ---- 8) wikilink 双链：标识放行，危险向量仍拦 ----


def test_wikilink_attrs_survive_sanitizer():
    from app.api.docs import render_html

    html = render_html("参见 [[OpenManus 实战]] 的内容")
    assert 'class="wikilink"' in html, "wikilink class 必须过白名单（双链复活前提）"
    assert "data-title=" in html

def test_sanitizer_still_blocks_vectors():
    from app.api.docs import render_html

    html = render_html('<a onclick="evil()">x</a>')
    assert "onclick" not in html
    html2 = render_html('<a href="javascript:alert(1)">x</a>')
    assert "javascript:" not in html2


# ---- 9) 抖音短链 302 落点校验 ----


def test_douyin_short_expand_rejects_foreign_landing(monkeypatch):
    from app.api import imports as imports_mod

    class _Resp:
        url = "https://evil.example.com/video/123"

    monkeypatch.setattr(imports_mod.httpx, "get",
                        lambda *a, **k: _Resp(), raising=True)
    assert imports_mod._expand_douyin_short("https://v.douyin.com/abc") == "", \
        "落点非抖音系域名必须拒绝（SSRF 纵深）"


def test_douyin_short_expand_accepts_douyin_landing(monkeypatch):
    from app.api import imports as imports_mod

    class _Resp:
        url = "https://www.douyin.com/video/734650522510347677"

    monkeypatch.setattr(imports_mod.httpx, "get",
                        lambda *a, **k: _Resp(), raising=True)
    out = imports_mod._expand_douyin_short("https://v.douyin.com/abc")
    assert "douyin.com" in out
