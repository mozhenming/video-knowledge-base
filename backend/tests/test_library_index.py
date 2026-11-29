"""library 索引层测试（R4.1-B：INDEX.md / llms.txt / summary / learning/ 预留）。

覆盖：
- refresh_index：INDEX.md 内容格式（H1/一句话/条目行/相对链接）、多级分类、空分类 0 篇
- summary 优先级：ai_summary 首句 → platform_ai_summary → brief_desc → title，截 80 字
- render_markdown front-matter 带 summary 字段
- 旧文件无 summary：条目兜底取正文「## AI 摘要」首句 / 标题
- rebuild_all_index：llms.txt 四段式（H1/blockquote/说明段/分类链接清单）
- remove_video_md 删除后 INDEX.md 同步刷新
- export_all 全量导出触发索引重建（INDEX.md + llms.txt）
- learning/ 预留：目录创建、不当分类、llms.txt 不列
- 容错：索引写失败只记日志，不影响导出主流程
- INDEX.md 自身不被当成身份证（不列自身条目/不被 remove 误删）
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import yaml

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def _parse_md(path: Path) -> tuple[dict, str]:
    """读 .md 返回 (front-matter dict, 正文全文)。"""
    text = path.read_text(encoding="utf-8")
    _, fm_text, body = text.split("---", 2)
    return yaml.safe_load(fm_text) or {}, body


def _mk_video(**kw) -> int:
    """造一条身份证入库并返回 id（默认素材齐全，用例按需覆盖字段）。"""
    data = {
        "user_id": 1, "platform": "douyin", "aweme_id": "7600000000000000101",
        "title": "默认索引标题", "video_url": "https://www.douyin.com/video/7600000000000000101",
        "author_nickname": "作者甲", "desc_text": "平台文案",
        "platform_ai_summary": "官方总结第一行\n官方总结第二行",
        "subtitle_text": "字幕全文第一句。\n字幕全文第二句。",
        "ai_keywords": '["RAG", "Obsidian"]', "ai_summary": "AI 摘要首句。AI 摘要次句。",
        "publish_time": datetime(2026, 8, 20), "duration_ms": 123456,
        "kb_status": "included", "knowledge_state": "normal",
    }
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


def _write_doc(cat_dir: Path, filename: str, **fm) -> Path:
    """手写一篇身份证 .md（front-matter + 正文），用于纯文件层测试。"""
    cat_dir.mkdir(parents=True, exist_ok=True)
    front = "\n".join(f"{k}: {v}" for k, v in fm.items())
    p = cat_dir / filename
    p.write_text(f"---\n{front}\n---\n\n# {fm.get('title', filename)}\n\n正文。\n",
                 encoding="utf-8")
    return p


def test_refresh_index_content(client, tmp_path):
    """INDEX.md 内容：H1/一句话/条目行格式/同目录相对链接。"""
    from app.services import library_index

    cat = tmp_path / "未分类"
    _write_doc(cat, "文档甲_abc111.md", title="文档甲", summary="甲的一句话总结",
               platform="douyin", kb_status="included", aweme_id="7600000000000000201")
    _write_doc(cat, "文档乙_abc222.md", title="文档乙", summary="乙的一句话总结",
               platform="bilibili", kb_status="excluded", aweme_id="7600000000000000202")
    idx = library_index.refresh_index("未分类", out_dir=tmp_path)
    assert idx == cat / "INDEX.md" and idx.exists()
    lines = idx.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# 未分类"
    assert lines[1] == "> 一句话：本目录共 2 篇视频身份证（知识库镜像）。"
    # 条目行：- [{标题}]({文件名}): {一句话总结}（{平台}，{kb_status}）——按文件名稳定排序
    entries = lines[3:]
    assert entries == [
        "- [文档乙](文档乙_abc222.md): 乙的一句话总结（bilibili，excluded）",
        "- [文档甲](文档甲_abc111.md): 甲的一句话总结（douyin，included）",
    ]
    # 链接是同目录文件名（相对路径），拼目录即可读全文
    assert (cat / "文档甲_abc111.md").exists()


def test_refresh_index_nested_category(client, tmp_path):
    """多级分类（大模型/Agent 开发）：INDEX.md 落深层目录，H1 用完整相对路径。"""
    from app.services import library_index

    cat = tmp_path / "大模型" / "Agent 开发"
    _write_doc(cat, "嵌套文档_abc333.md", title="嵌套文档", summary="嵌套总结",
               platform="youtube", kb_status="included", aweme_id="7600000000000000203")
    idx = library_index.refresh_index("大模型/Agent 开发", out_dir=tmp_path)
    assert idx == cat / "INDEX.md"
    lines = idx.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# 大模型/Agent 开发"
    assert "共 1 篇" in lines[1]
    assert lines[3] == "- [嵌套文档](嵌套文档_abc333.md): 嵌套总结（youtube，included）"


def test_summary_priority(client):
    """summary 优先级：ai_summary → platform_ai_summary → brief_desc → title。"""
    from app.services.library_export import summary_line

    # 1. ai_summary 首句优先
    s = SimpleNamespace(ai_summary="AI 首句。AI 次句。", platform_ai_summary="平台首句。",
                        brief_desc="简略要素。", title="标题")
    assert summary_line(s) == "AI 首句"
    # 2. ai_summary 空 → platform_ai_summary 首句
    s = SimpleNamespace(ai_summary="", platform_ai_summary="平台首句。平台次句。",
                        brief_desc="简略要素。", title="标题")
    assert summary_line(s) == "平台首句"
    # 3. 前两者空 → brief_desc 首句
    s = SimpleNamespace(ai_summary="（暂无）", platform_ai_summary="",
                        brief_desc="简略要素首句。简略要素次句。", title="标题")
    assert summary_line(s) == "简略要素首句"
    # 4. 全空/占位 → title 兜底
    s = SimpleNamespace(ai_summary="", platform_ai_summary="",
                        brief_desc="（暂无素材，可运行 AI 自动填写生成摘要）", title="标题兜底")
    assert summary_line(s) == "标题兜底"


def test_summary_clip_80(client):
    """一句话总结截 80 字：超长无句号文本截断加省略号。"""
    from app.services.library_export import summary_line

    long_text = "长" * 120  # 无句末标点，整段算一句
    s = SimpleNamespace(ai_summary=long_text, platform_ai_summary="",
                        brief_desc="", title="标题")
    line = summary_line(s)
    assert len(line) == 81 and line.endswith("…")  # 80 字 + 省略号
    assert line.startswith("长" * 10)


def test_render_markdown_summary_field(client, tmp_path):
    """render_markdown 的 YAML front-matter 带 summary（首句截 80 字）。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid = _mk_video(ai_summary="总结首句。总结次句。", aweme_id="7600000000000000204")
    try:
        with app_pkg._current_app.app_context():
            path = library_export.export_video_md(vid, out_dir=tmp_path)
        assert path is not None
        fm, _ = _parse_md(path)
        assert fm["summary"] == "总结首句"
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid)


def test_index_summary_fallback_body_and_title(client, tmp_path):
    """旧文件无 summary 字段：条目兜底取正文 AI 摘要首句，再兜底标题。"""
    from app.services import library_index

    cat = tmp_path / "未分类"
    # 无 summary 字段，正文有「## AI 摘要」
    p = cat / "旧文档_abc444.md"
    cat.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "---\ntitle: 旧文档\nplatform: douyin\nkb_status: included\n"
        "aweme_id: 7600000000000000205\n---\n\n# 旧文档\n\n## AI 摘要\n\n"
        "正文摘要首句。正文摘要次句。\n",
        encoding="utf-8")
    # 无 summary 也无 AI 摘要 → 标题兜底
    _write_doc(cat, "素文档_abc555.md", title="素文档", platform="douyin",
               kb_status="included", aweme_id="7600000000000000206")
    library_index.refresh_index("未分类", out_dir=tmp_path)
    text = (cat / "INDEX.md").read_text(encoding="utf-8")
    assert "- [旧文档](旧文档_abc444.md): 正文摘要首句（douyin，included）" in text
    assert "- [素文档](素文档_abc555.md): 素文档（douyin，included）" in text


def test_llms_txt_structure(client, tmp_path):
    """llms.txt 四段式：H1 → blockquote → 说明段 → 分类链接清单；learning 不列。"""
    from app.services import library_index

    _write_doc(tmp_path / "未分类", "文档甲_abc611.md", title="文档甲", summary="甲总结",
               platform="douyin", kb_status="included", aweme_id="7600000000000000207")
    _write_doc(tmp_path / "大模型" / "Agent 开发", "文档乙_abc622.md", title="文档乙",
               summary="乙总结", platform="bilibili", kb_status="included",
               aweme_id="7600000000000000208")
    _write_doc(tmp_path / "大模型" / "Agent 开发", "文档丙_abc633.md", title="文档丙",
               summary="丙总结", platform="youtube", kb_status="included",
               aweme_id="7600000000000000209")
    result = library_index.rebuild_all_index(out_dir=tmp_path)
    llms = Path(result["llms_txt"])
    assert llms == tmp_path / "llms.txt" and llms.exists()
    lines = llms.read_text(encoding="utf-8").splitlines()
    # 四段式
    assert lines[0] == "# 视频知识库"
    assert lines[2].startswith("> ")
    assert "INDEX.md" in lines[2]
    body = "\n".join(lines)
    assert "SQLite" in body and "镜像" in body and "INDEX.md" in body
    # 每分类一条链接（相对库根），N 篇计数正确
    assert "- [大模型/Agent 开发](大模型/Agent 开发/INDEX.md): 2 篇" in body
    assert "- [未分类](未分类/INDEX.md): 1 篇" in body
    assert "- [learning]" not in body  # learning 是说明文字，不是分类链接
    assert result["categories"] == 2 and result["docs"] == 3


def test_remove_video_md_refreshes_index(client, tmp_path):
    """remove_video_md 删除后所在分类 INDEX.md 同步刷新（计数与条目）。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid1 = _mk_video(title="待删甲", aweme_id="7600000000000000210")
        vid2 = _mk_video(title="保留乙", aweme_id="7600000000000000211")
    try:
        with app_pkg._current_app.app_context():
            library_export.export_video_md(vid1, out_dir=tmp_path)
            library_export.export_video_md(vid2, out_dir=tmp_path)
        idx = tmp_path / "未分类" / "INDEX.md"
        text = idx.read_text(encoding="utf-8")
        assert "共 2 篇" in text and "待删甲" in text and "保留乙" in text
        with app_pkg._current_app.app_context():
            removed = library_export.remove_video_md("7600000000000000210",
                                                     out_dir=tmp_path)
        assert removed == 1
        text = idx.read_text(encoding="utf-8")
        assert "共 1 篇" in text and "保留乙" in text and "待删甲" not in text
    finally:
        with app_pkg._current_app.app_context():
            _delete_video(vid1)
            _delete_video(vid2)


def test_export_all_triggers_index(client, tmp_path):
    """export_all 全量导出触发索引重建：每分类 INDEX.md + 库根 llms.txt。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vids = [_mk_video(title=f"批量{ i }", aweme_id=f"760000000000000021{i}")
                for i in (2, 3)]
    try:
        with app_pkg._current_app.app_context():
            result = library_export.export_all(out_dir=tmp_path)
        assert result["exported"] == 2
        assert (tmp_path / "未分类" / "INDEX.md").exists()
        assert (tmp_path / "llms.txt").exists()
        text = (tmp_path / "未分类" / "INDEX.md").read_text(encoding="utf-8")
        assert "共 2 篇" in text
    finally:
        with app_pkg._current_app.app_context():
            for vid in vids:
                _delete_video(vid)


def test_learning_dir_skipped(client, tmp_path):
    """learning/ 预留：export_root 顺带创建；不当分类、不列 llms.txt、拒绝对它建索引。"""
    from app.services import library_export, library_index

    root = library_export.export_root(tmp_path)
    assert (root / "learning").is_dir()
    # learning 下就算放了 .md 也不当分类
    _write_doc(root / "learning", "学习笔记_abc777.md", title="学习笔记",
               aweme_id="7600000000000000214")
    _write_doc(root / "未分类", "普通文档_abc888.md", title="普通文档", summary="普通总结",
               platform="douyin", kb_status="included", aweme_id="7600000000000000215")
    assert library_index.refresh_index("learning", out_dir=tmp_path) is None
    result = library_index.rebuild_all_index(out_dir=tmp_path)
    assert not (root / "learning" / "INDEX.md").exists()
    llms = Path(result["llms_txt"]).read_text(encoding="utf-8")
    assert "- [learning]" not in llms  # 不当分类列出（说明段提及 learning/ 是文档说明）
    assert result["categories"] == 1 and result["docs"] == 1


def test_index_fault_tolerant(client, tmp_path, monkeypatch):
    """容错红线：索引写失败只记日志，导出主流程不受影响。"""
    from app.services import library_export

    with app_pkg._current_app.app_context():
        vid = _mk_video(title="容错索引", aweme_id="7600000000000000216")
    orig_write = Path.write_text

    def _boom_on_index(self, *a, **k):
        if self.name in ("INDEX.md", "llms.txt"):
            raise OSError("模拟索引写失败")
        return orig_write(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", _boom_on_index)
    try:
        with app_pkg._current_app.app_context():
            # 索引写失败不影响 .md 导出主流程
            path = library_export.export_video_md(vid, out_dir=tmp_path)
        assert path is not None and path.exists()
        assert not (tmp_path / "未分类" / "INDEX.md").exists()
    finally:
        monkeypatch.undo()
        with app_pkg._current_app.app_context():
            _delete_video(vid)


def test_index_not_treated_as_identity_doc(client, tmp_path):
    """INDEX.md 不被当身份证：不列自身条目、计数不含自身、remove 不误删。"""
    from app.services import library_export, library_index

    cat = tmp_path / "未分类"
    _write_doc(cat, "真文档_000217.md", title="真文档", summary="真总结",
               platform="douyin", kb_status="included", aweme_id="7600000000000000217")
    idx = library_index.refresh_index("未分类", out_dir=tmp_path)
    text = idx.read_text(encoding="utf-8")
    # 计数 1、条目 1、不出现 INDEX.md 自身
    assert "共 1 篇" in text
    assert text.count("\n- [") == 1
    assert "INDEX.md)" not in text
    # 幂等：再刷一次计数不变（INDEX.md 不会被当成第 2 篇）
    idx = library_index.refresh_index("未分类", out_dir=tmp_path)
    assert "共 1 篇" in idx.read_text(encoding="utf-8")
    # remove 后 INDEX.md 仍在（身份证删除≠索引删除）
    with app_pkg._current_app.app_context():
        library_export.remove_video_md("7600000000000000217", out_dir=tmp_path)
    assert idx.exists()
    assert "共 0 篇" in idx.read_text(encoding="utf-8")
