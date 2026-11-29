# -*- coding: utf-8 -*-
"""bug#2 演示虚拟文档层 + P3#3 413 文案联动 + 版本弹窗 semver 过滤 钉子。

背景（20261118）：演示身份证被 P0-4 禁止落盘（smoke 钉「演示模式不写磁盘」
+ ModeSwitch 页面承诺 + 历史 bug#14 演示目录壳泄漏真实磁盘 P2）→ 演示安装
文档页恒空态。修法=docs.py 虚拟文档层（DB 合成、零磁盘写入）——本文件钉住：
- demo 模式：树含虚拟演示文档、content 可渲染、library/ 零落盘
- 正式模式：虚拟文档完全隐藏（树无、content 404）
- 磁盘优先：同名真实文件存在时虚拟层让位
- junk/软删演示条目不进虚拟层
- doc_save 对虚拟路径 403 且不落盘（演示不写磁盘红线）
测试基建注意（20261118 实锤）：FlaskClient.open 会关闭自己的 _context_stack——
    app context 不得跨 HTTP 调用持有（Popped wrong app context）；DB 操作一律
    包 `with client.application.app_context():` 现场进出。
不触网、不碰 backend/data/。
"""
from __future__ import annotations

from datetime import datetime


def _mk_demo_card(title: str, aweme_id: str = "demo0001", **kw) -> int:
    from app.extensions import db
    from app.models import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme_id,
                  title=title, is_demo=1, **kw)
    db.session.add(v)
    db.session.commit()
    return v.id


def _rel_of(vid: int) -> str:
    from app.extensions import db
    from app.models import VideoCard
    from app.services import library_export

    v = db.session.get(VideoCard, vid)
    return library_export.md_path_for(v).relative_to(library_export.export_root()).as_posix()


def _set_mode(mode: str) -> None:
    from app.services import settings_service

    settings_service.save({"ui_mode": mode})


def _lib_has_md() -> bool:
    from app.services import folder_service

    root = folder_service.library_root()
    return root.exists() and any(root.rglob("*.md"))


# ---- 虚拟文档层 ----


def test_virtual_docs_in_demo_mode_tree_and_no_disk_write(client):
    """demo 模式：树含虚拟演示文档（virtual 标记+aweme_id 可反查），library/ 零落盘。"""
    with client.application.app_context():
        _mk_demo_card("RAG 检索增强生成实战", aweme_id="demo0001")
        _set_mode("demo")
    r = client.get("/api/docs/tree")
    assert r.status_code == 200
    items = r.get_json()["data"]
    vitems = [it for it in items if it.get("virtual")]
    assert any(it["aweme_id"] == "demo0001" for it in vitems), "演示身份证应进虚拟文档树"
    assert any("RAG" in (it["title"] or "") for it in vitems)
    assert not _lib_has_md(), "演示模式不写磁盘红线：虚拟层不得落任何 .md"


def test_virtual_doc_content_renders(client):
    with client.application.app_context():
        vid = _mk_demo_card("LangGraph 入门教程", aweme_id="demo0002")
        rel = _rel_of(vid)
        _set_mode("demo")
    r = client.get("/api/docs/content", query_string={"path": rel})
    assert r.status_code == 200
    body = r.get_json()
    assert body["code"] == 0
    assert "LangGraph" in body["data"]["html"]
    assert body["data"]["front_matter"]["aweme_id"] == "demo0002"
    assert "aweme_id" in body["data"]["raw"]  # C7-2 编辑原文含 front-matter


def test_virtual_docs_hidden_in_real_mode(client):
    """正式模式：虚拟演示文档完全隐藏（树无、content 404）——与演示角标默认隐藏同口径。"""
    with client.application.app_context():
        vid = _mk_demo_card("隐藏测试文档", aweme_id="demo0003")
        rel = _rel_of(vid)
        _set_mode("real")  # client 夹具默认 real，显式钉口径
    r = client.get("/api/docs/tree")
    items = r.get_json()["data"]
    assert not [it for it in items if it.get("virtual")], "正式模式不得出现虚拟演示文档"
    r2 = client.get("/api/docs/content", query_string={"path": rel})
    assert r2.status_code == 404 or r2.get_json()["code"] != 0


def test_virtual_layer_excludes_junk_and_deleted(client):
    with client.application.app_context():
        _mk_demo_card("垃圾演示", aweme_id="demo0004", knowledge_state="junk")
        vid_del = _mk_demo_card("软删演示", aweme_id="demo0005")
        from app.extensions import db
        from app.models import VideoCard

        v = db.session.get(VideoCard, vid_del)
        v.deleted_at = datetime.now()
        db.session.commit()
        _set_mode("demo")
    items = client.get("/api/docs/tree").get_json()["data"]
    aids = {it["aweme_id"] for it in items if it.get("virtual")}
    assert "demo0004" not in aids, "junk 不进虚拟层（与 export_video_md 同口径）"
    assert "demo0005" not in aids, "软删不进虚拟层"


def test_disk_file_wins_over_virtual(client):
    """磁盘同名真实文件优先：虚拟层让位，读到的是磁盘内容；且磁盘文档两模式都可见。"""
    with client.application.app_context():
        from app.services import folder_service

        vid = _mk_demo_card("同名冲突测试", aweme_id="demo0006")
        rel = _rel_of(vid)
        lib_root = folder_service.library_root()
        _set_mode("demo")
    target = lib_root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("---\ntitle: 磁盘真身\n---\n\n# 磁盘真身\n\n我是磁盘文件", encoding="utf-8")
    items = client.get("/api/docs/tree").get_json()["data"]
    hit = [it for it in items if it["rel_path"] == rel]
    assert hit and not hit[0].get("virtual"), "磁盘真身在场时虚拟层不得抢位"
    doc = client.get("/api/docs/content", query_string={"path": rel}).get_json()
    assert "磁盘文件" in doc["data"]["html"]
    with client.application.app_context():
        _set_mode("real")
    items2 = client.get("/api/docs/tree").get_json()["data"]
    assert any(it["rel_path"] == rel for it in items2), "磁盘文档不受模式开关影响"


def test_doc_save_rejects_virtual_path(client):
    """虚拟路径保存→403 且零落盘（演示不写磁盘红线）。"""
    with client.application.app_context():
        vid = _mk_demo_card("只读虚拟文档", aweme_id="demo0007")
        rel = _rel_of(vid)
        _set_mode("demo")
    r = client.post("/api/docs/save", json={"path": rel, "content": "# 改写尝试"})
    body = r.get_json()
    assert body["code"] != 0, "虚拟文档必须只读"
    assert "演示" in body["msg"] and "只读" in body["msg"]
    assert not _lib_has_md(), "保存被拒后不得产生任何磁盘文件"


def test_mcp_share_sees_virtual_docs(client):
    """MCP 文档工具与 API 共享 scan/read 口径：演示模式下 agent 也能列出演示文档。"""
    from app.api import docs as docs_api

    with client.application.app_context():
        _mk_demo_card("MCP 口径测试", aweme_id="demo0008")
        _set_mode("demo")
        items = docs_api.scan_library_docs()
    assert any(it.get("virtual") and it["aweme_id"] == "demo0008" for it in items)


# ---- 版本弹窗 semver 过滤（优化#1）----


def test_changelog_parser_semver_filter_and_sort():
    from app.api.stats import _parse_changelog_md

    text = (
        "## v1.8.0（2026-11-15）\n- 旧版本在前\n\n"
        "## 评测轮（2026-11-16 · 不动版本号）\n- 组件评测与调优\n\n"
        "## v1.8.1（2026-11-16）\n- 新版本在后\n\n"
        "## v1.8.4（2026-11-18）\n- 最新\n"
    )
    out = _parse_changelog_md(text)
    vers = [e["ver"] for e in out]
    assert "评测轮" not in vers, "非 vX.Y.Z 小节不得进版本弹窗"
    assert vers == ["v1.8.4", "v1.8.1", "v1.8.0"], "版本弹窗按版本号降序（文档顺序无关）"


def test_changelog_parser_empty_when_no_semver():
    from app.api.stats import _parse_changelog_md

    assert _parse_changelog_md("## 评测轮（2026-11-16）\n- 只有杂项\n") == []


# ---- 413 文案与配置联动（P3#3）----


def test_413_message_follows_config(client):
    app = client.application
    old = app.config.get("MAX_CONTENT_LENGTH")
    app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 ** 3  # 改成 1GB 钉联动
    try:
        r = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "admin123"},
            environ_overrides={"CONTENT_LENGTH": str(2 * 1024 ** 3)},  # 伪造超限
        )
        body = r.get_json() or {}
        assert r.status_code == 413 or body.get("code") == 413
        assert "1GB" in body.get("msg", ""), f"文案应引用配置上限 1GB：{body.get('msg')}"
    finally:
        app.config["MAX_CONTENT_LENGTH"] = old
