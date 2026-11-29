# -*- coding: utf-8 -*-
"""建议 4B 知识库文件化测试（身份证 → Obsidian 兼容 Markdown）。

覆盖：
- 单条导出：front-matter 字段全、正文含平台总结/文案/AI 摘要、YAML 转义（标题含 : "）
- 分类目录落位：有 folder 落分类目录（含多级 path），无分类进「未分类」
- junk 不导出 / excluded 照导但标注未入知识库
- 全量 export_all 计数（含 skipped_junk）
- 批量导出 API POST /api/export/library-md
- 自动维护钩子：入库/编辑后异步重写 .md（容错不影响主流程）
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import yaml

import app as app_pkg
from app.extensions import db
from app.models import Folder, VideoCard


def _parse_md(path: Path) -> tuple[dict, str]:
    """读 .md 返回 (front-matter dict, 正文全文)。"""
    text = path.read_text(encoding="utf-8")
    _, fm_text, body = text.split("---", 2)
    return yaml.safe_load(fm_text) or {}, body


def _mk_video(**kw) -> int:
    """造一条身份证入库并返回 id（默认素材齐全，用例按需覆盖字段）。"""
    data = dict(
        user_id=1, platform="douyin", aweme_id="7500000000000000101",
        title="默认测试标题", video_url="https://www.douyin.com/video/7500000000000000101",
        author_nickname="作者甲", desc_text="平台文案",
        platform_ai_summary="官方总结第一行\n官方总结第二行",
        subtitle_text="字幕全文第一句。\n字幕全文第二句。",
        ai_keywords='["RAG", "Obsidian"]', ai_summary="AI 摘要内容",
        publish_time=datetime(2026, 8, 20), duration_ms=123456,
        kb_status="included", knowledge_state="normal",
    )
    data.update(kw)
    v = VideoCard(**data)
    db.session.add(v)
    db.session.commit()
    return v.id


def _delete_video(vid: int) -> None:
    """清掉测试身份证（防跨用例残留）。"""
    v = db.session.get(VideoCard, vid)
    if v is not None:
        db.session.delete(v)
        db.session.commit()


def test_export_single_full_fields(client, tmp_path):
    """单条导出：front-matter 字段全、正文含总结/文案/AI 摘要、章节。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid = _mk_video(
            ai_extra='{"chapters": [{"percent": 30, "title": "开场", "summary": "介绍背景"}]}')
    try:
        with app_pkg._current_app.app_context():
            path = library_export.export_video_md(vid, out_dir=tmp_path)
        assert path is not None and path.exists()
        fm, body = _parse_md(path)
        # front-matter 字段全
        for key in ("title", "platform", "url", "author", "published", "imported",
                    "duration_ms", "kb_status", "knowledge_state", "tags"):
            assert key in fm, f"缺少 front-matter 字段：{key}"
        assert fm["platform"] == "douyin"
        assert fm["duration_ms"] == 123456
        assert fm["kb_status"] == "included"
        assert fm["tags"] == ["RAG", "Obsidian"]
        assert str(fm["published"]) == "2026-08-20"
        # 正文含平台总结/文案/AI 摘要/章节
        assert "官方总结第一行" in body
        assert "字幕全文第一句。" in body
        assert "AI 摘要内容" in body
        assert "开场" in body and "介绍背景" in body
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid)


def test_export_yaml_escape_title(client, tmp_path):
    """YAML 转义：标题含半角冒号/双引号时 front-matter 可安全解析。"""
    from app.services import library_export

    title = '速看:"干货"：3 分钟:入门'
    with app_pkg._current_app.app_context():
        vid = _mk_video(title=title, aweme_id="7500000000000000102")
    try:
        with app_pkg._current_app.app_context():
            path = library_export.export_video_md(vid, out_dir=tmp_path)
        assert path is not None
        fm, body = _parse_md(path)
        assert fm["title"] == title  # 引号/冒号转义后可完整还原
        assert f"# {title}" in body
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid)


def test_export_category_dirs(client, tmp_path):
    """分类目录落位：多级 folder.path 落对目录；无分类进「未分类」。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        folder = Folder(user_id=1, name="Agent 开发", path="大模型/Agent 开发",
                        level=2, view_scope="real")
        db.session.add(folder)
        db.session.commit()
        fid = folder.id  # 上下文内取 id（退出后实例分离，属性不可再读）
        vid_in = _mk_video(title="有分类视频", aweme_id="7500000000000000103",
                           folder_id=fid)
        vid_out = _mk_video(title="无分类视频", aweme_id="7500000000000000104")
    try:
        with app_pkg._current_app.app_context():
            p_in = library_export.export_video_md(vid_in, out_dir=tmp_path)
            p_out = library_export.export_video_md(vid_out, out_dir=tmp_path)
        assert p_in is not None and p_out is not None
        # 有分类 → library/大模型/Agent 开发/…
        assert p_in.parent == tmp_path / "大模型" / "Agent 开发"
        # 无分类 → library/未分类/…
        assert p_out.parent == tmp_path / "未分类"
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid_in)
            _delete_video(vid_out)
            f = db.session.get(Folder, fid)
            if f is not None:
                db.session.delete(f)
                db.session.commit()


def test_junk_not_exported_excluded_marked(client, tmp_path):
    """junk 不导出；excluded 照导但正文标注未入知识库。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid_junk = _mk_video(title="垃圾视频", aweme_id="7500000000000000105",
                             knowledge_state="junk")
        vid_ex = _mk_video(title="仅身份证视频", aweme_id="7500000000000000106",
                           kb_status="excluded")
    try:
        with app_pkg._current_app.app_context():
            # junk：不落盘、返回 None
            assert library_export.export_video_md(vid_junk, out_dir=tmp_path) is None
            assert not list(tmp_path.rglob("*_000105.md"))
            # excluded：落盘且标注
            p_ex = library_export.export_video_md(vid_ex, out_dir=tmp_path)
        assert p_ex is not None and p_ex.exists()
        fm, body = _parse_md(p_ex)
        assert fm["kb_status"] == "excluded"
        assert "未入知识库" in body
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid_junk)
            _delete_video(vid_ex)


def test_export_all_counts(client, tmp_path):
    """全量导出计数：junk 计入 skipped_junk，其余照导。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vids = [
            _mk_video(title="批量甲", aweme_id="7500000000000000107"),
            _mk_video(title="批量乙", aweme_id="7500000000000000108"),
            _mk_video(title="批量丙垃圾", aweme_id="7500000000000000109",
                      knowledge_state="junk"),
        ]
    try:
        with app_pkg._current_app.app_context():
            result = library_export.export_all(out_dir=tmp_path)
        assert result["exported"] == 2
        assert result["skipped_junk"] == 1
        assert result["failed"] == 0
        assert Path(result["dir"]) == tmp_path
    finally:
        with app_pkg._current_app.app_context():
            for vid in vids:
                _delete_video(vid)


def test_library_md_endpoint(client):
    """POST /api/export/library-md 返回 code=0 与 exported 数。"""
    with app_pkg._current_app.app_context():
        vids = [
            _mk_video(title="接口甲", aweme_id="7500000000000000110"),
            _mk_video(title="接口乙", aweme_id="7500000000000000111"),
        ]
    try:
        r = client.post("/api/export/library-md", json={}).get_json()
        assert r["code"] == 0, r
        assert r["data"]["exported"] == 2
        assert r["data"]["dir"]
    finally:
        with app_pkg._current_app.app_context():
            for vid in vids:
                _delete_video(vid)


def test_auto_refresh_on_upsert_and_update(client, monkeypatch):
    """自动维护钩子：入库/编辑触发 .md 重写（调度后异步落盘）。"""
    from app.adapters.base import RawVideo
    from app.services import library_export
    from app.services import video_service

    with app_pkg._current_app.app_context():
        raw = RawVideo(aweme_id="7500000000000000112", title="钩子入库测试",
                       video_url="https://x/112")
        try:
            video_service.upsert_from_raw(raw, user_id=1, project=None,
                                          collects_name="", collects_id="",
                                          ai_level="basic", platform="douyin")
            v = VideoCard.query.filter_by(aweme_id="7500000000000000112").first()
            vid = v.id
        except Exception:
            for v in VideoCard.query.filter_by(aweme_id="7500000000000000112").all():
                db.session.delete(v)
            db.session.commit()
            raise
    try:
        # 钩子是后台线程：轮询等落盘（超时 5s 足够本地小文件）
        root = library_export.export_root()  # 测试环境是 conftest 临时 DATA_DIR
        deadline = time.time() + 5
        target: Path | None = None
        while time.time() < deadline:
            hits = list(root.rglob("*000112.md")) if root.exists() else []
            if hits:
                target = hits[0]
                break
            time.sleep(0.1)
        assert target is not None, "入库钩子应异步生成 .md"
        # 编辑标题 → 旧文件清理 + 新文件生成
        with app_pkg._current_app.app_context():
            video_service.update_video(vid, {"title": "钩子改名测试"})
        deadline = time.time() + 5
        renamed: Path | None = None
        while time.time() < deadline:
            hits = list(root.rglob("*000112.md")) if root.exists() else []
            if hits and all("钩子改名测试" in p.name for p in hits):
                renamed = hits[0]
                break
            time.sleep(0.1)
        assert renamed is not None, "编辑钩子应重写为新标题 .md"
        assert not any("钩子入库测试" in p.name for p in root.rglob("*000112.md"))
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid)


def test_schedule_export_fault_tolerant(client, monkeypatch):
    """容错红线：文件写失败只记日志，不影响调用方（入库主流程模拟）。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid = _mk_video(title="容错测试", aweme_id="7500000000000000113")

        def _boom(*a, **k):
            raise OSError("磁盘写入模拟失败")

        monkeypatch.setattr(Path, "write_text", _boom, raising=False)
    try:
        with app_pkg._current_app.app_context():
            # 同步路径：写失败返回 None 不抛出
            assert library_export.export_video_md(vid) is None
            # 异步路径：调度不抛出（线程内吞掉异常）
            library_export.schedule_export(vid)
        time.sleep(0.3)  # 让后台线程跑完（不抛出即通过）
    finally:
        monkeypatch.undo()
        with app_pkg._current_app.app_context():
            _delete_video(vid)
