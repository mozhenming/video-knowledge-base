# -*- coding: utf-8 -*-
"""R4.2 b 增量三功能（2026-11-10 用户定案）：

b1 ⭐收藏独立标记——starred 字段/toggle-star 幂等/to_dict 透出/检索 ×1.3/MCP starred_videos；
b2 项目⇄分类温和同步——建项目自动建同名一级分类（同名复用）、AI 不得建议修改
   一级目录（提示词约束）、删项目保留同名分类并提示（same_name_folder）；
b3 评论切块——split_comments 取点赞前 N 拼单块、index_video 接入（comments_in_search
   开关）、检索降权 ×0.6。
"""
from __future__ import annotations

import asyncio

import app as app_pkg
import pytest
from app.extensions import db
from app.models import Folder, KnowledgeChunk, VideoCard


def _mk_video(title="R4B测试卡", starred=False, comments="[]", kb="excluded",
              project_id=None, folder_id=None, suffix=""):
    v = VideoCard(user_id=1, platform="douyin",
                  aweme_id=f"7500000000000{abs(hash(title + suffix)) % 10**5:05d}",
                  title=title, starred=starred, comments=comments,
                  kb_status=kb, project_id=project_id, folder_id=folder_id)
    db.session.add(v)
    db.session.commit()
    return v


def _mk_folder(name, parent=None):
    f = Folder(user_id=1, name=name,
               path=f"{parent.path}/{name}" if parent else name,
               level=(parent.level + 1) if parent else 1,
               parent_id=parent.id if parent else None)
    db.session.add(f)
    db.session.commit()
    return f


# ---- b1：⭐收藏 ----


def test_toggle_star_idempotent(client):
    """toggle-star 幂等切换：开→关→开，返回新状态与 to_dict 透出。"""
    with app_pkg._current_app.app_context():
        v = _mk_video(title="收藏切换")
        vid = v.id
    r1 = client.post(f"/api/videos/{vid}/toggle-star").get_json()
    assert r1["code"] == 0 and r1["data"]["starred"] is True and "收藏" in r1["msg"]
    r2 = client.post(f"/api/videos/{vid}/toggle-star").get_json()
    assert r2["data"]["starred"] is False
    r3 = client.post(f"/api/videos/{vid}/toggle-star").get_json()
    assert r3["data"]["starred"] is True
    with app_pkg._current_app.app_context():
        assert db.session.get(VideoCard, vid).starred is True
        assert db.session.get(VideoCard, vid).to_dict()["starred"] is True


def test_toggle_star_missing_video_404(client):
    """不存在的视频 404，不误建状态。"""
    r = client.post("/api/videos/999999/toggle-star").get_json()
    assert r["code"] != 0


def test_to_dict_starred_field(client):
    """to_dict 恒输出 starred（True/False 两态；不与 knowledge_state 混淆）。"""
    with app_pkg._current_app.app_context():
        v_on = _mk_video(title="收藏态透出", starred=True)
        v_off = _mk_video(title="未收藏态透出", starred=False)
        d_on, d_off = v_on.to_dict(), v_off.to_dict()
        assert d_on["starred"] is True and d_off["starred"] is False
        assert d_on["knowledge_state"] == "normal", "收藏不改动垃圾/古早既有字段"


def test_search_starred_boost_1_3(client, monkeypatch):
    """检索加权：RRF 融合后 starred 视频得分 ×1.3（仿 stale ×0.5 位置）。"""
    from app.services import rag_retriever

    with app_pkg._current_app.app_context():
        v_star = _mk_video(title="收藏高分", starred=True)
        v_norm = _mk_video(title="普通分", starred=False)
        c_star = KnowledgeChunk(video_id=v_star.id, folder_id=None, content="收藏内容")
        c_norm = KnowledgeChunk(video_id=v_norm.id, folder_id=None, content="普通内容")
        db.session.add_all([c_star, c_norm])
        db.session.commit()
        ids = {"star": c_star.id, "norm": c_norm.id, "vid_star": v_star.id,
               "vid_norm": v_norm.id}
    monkeypatch.setattr(rag_retriever, "_fts_search",
                        lambda q, k: {ids["star"]: 1, ids["norm"]: 1})
    monkeypatch.setattr("app.services.llm_client.embed",
                        lambda texts, **kw: [[0.5] * 8])
    monkeypatch.setattr("app.services.vector_store.knn", lambda vec, k: [])
    hits = rag_retriever.hybrid_search("测试", top_k=5)
    by_video = {h.video.id: h for h in hits}
    assert ids["vid_star"] in by_video and ids["vid_norm"] in by_video
    ratio = by_video[ids["vid_star"]].score / by_video[ids["vid_norm"]].score
    assert ratio == pytest.approx(1.3), f"starred 加权应为 ×1.3，实得 {ratio}"


def test_search_max_per_video_limit(client, monkeypatch):
    """BUG-10：max_per_video 限流——同视频多节命中最多保留 N 个（防刷屏挤占 top-k）。"""
    from app.services import rag_retriever

    with app_pkg._current_app.app_context():
        v = _mk_video(title="限流测试")
        v2 = _mk_video(title="限流另一卡", suffix="x")
        chunks = [
            KnowledgeChunk(video_id=v.id, folder_id=None,
                           content=f"分节要点 {i}", source_type="ai_section")
            for i in range(3)
        ]
        other = KnowledgeChunk(video_id=v2.id, folder_id=None, content="别处正文",
                               source_type="ai_meta")
        db.session.add_all(chunks + [other])
        db.session.commit()
        ids = [c.id for c in chunks]
        other_id = other.id
        vid_limited = v.id
    monkeypatch.setattr(rag_retriever, "_fts_search",
                        lambda q, k: {cid: i + 1 for i, cid in enumerate(ids)} | {other_id: 4})
    monkeypatch.setattr("app.services.llm_client.embed",
                        lambda texts, **kw: [[0.5] * 8])
    monkeypatch.setattr("app.services.vector_store.knn", lambda vec, k: [])
    hits = rag_retriever.hybrid_search("测试", top_k=5, max_per_video=2)
    assert len(hits) == 3, "限流后=2 个限流视频块 + 1 个另一卡块"
    per_video = {}
    for h in hits:
        if h.chunk.video_id is not None:
            per_video[h.chunk.video_id] = per_video.get(h.chunk.video_id, 0) + 1
    assert per_video[vid_limited] <= 2, "同视频片段不得超过 max_per_video"
    # 不限流时原行为不变
    hits_all = rag_retriever.hybrid_search("测试", top_k=5)
    assert len(hits_all) == 4


def test_mcp_starred_videos_registered(client):
    """MCP：starred_videos 工具注册 + 轻量字段列表行为。"""
    import mcp_server.server as server_mod
    from mcp_server import tools

    server = server_mod.build_server()
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert "starred_videos" in names, "build_server 必须注册 starred_videos"
    with app_pkg._current_app.app_context():
        v_star = _mk_video(title="MCP收藏", starred=True)
        v_norm = _mk_video(title="MCP普通", starred=False)
        star_id = v_star.id
        norm_id = v_norm.id
    r = tools.starred_videos(limit=10)
    ids = {row["video_id"] for row in r["videos"]}
    assert star_id in ids and norm_id not in ids, "只列收藏视频"
    assert r["total"] == 1 and {"video_id", "title", "folder_path", "status",
                                "summary"} <= set(r["videos"][0])


# ---- b2：项目⇄分类温和同步 ----


def test_create_project_auto_folder(client):
    """建项目自动建同名一级分类（磁盘目录同步落地）。"""
    r = client.post("/api/projects", json={"name": "R4B同步测试"}).get_json()
    assert r["code"] == 0
    with app_pkg._current_app.app_context():
        f = Folder.query.filter_by(user_id=1, path="R4B同步测试", is_deleted=0).first()
        assert f is not None and f.level == 1, "必须自动建同名一级分类"


def test_project_folder_reuse(client):
    """同名一级分类复用不重复建（先存在再建项目 / 连建两次都只一个）。"""
    with app_pkg._current_app.app_context():
        _mk_folder("R4B复用分类")
    r = client.post("/api/projects", json={"name": "R4B复用分类"}).get_json()
    assert r["code"] == 0
    client.post("/api/projects", json={"name": "R4B复用分类"})
    with app_pkg._current_app.app_context():
        n = Folder.query.filter_by(user_id=1, path="R4B复用分类", is_deleted=0).count()
        assert n == 1, "同名分类必须复用，不得重复建"


def test_delete_project_keeps_folder_with_hint(client):
    """删项目：分类保留不自动删；响应/详情带 same_name_folder 提示数据。"""
    r = client.post("/api/projects", json={"name": "R4B删留测试"}).get_json()
    pid = r["data"]["id"]
    # 详情透出提示数据（前端删除确认弹窗数据源）
    detail = client.get(f"/api/projects/{pid}").get_json()
    assert detail["data"]["same_name_folder"] == {"name": "R4B删留测试", "video_count": 0}
    # 同名分类下挂 1 条不属于本项目的身份证（将保留）
    with app_pkg._current_app.app_context():
        f = Folder.query.filter_by(path="R4B删留测试", is_deleted=0).first()
        _mk_video(title="外部身份证", folder_id=f.id, project_id=None)
    r2 = client.delete(f"/api/projects/{pid}").get_json()
    assert r2["code"] == 0
    assert r2["data"]["same_name_folder"] == {"name": "R4B删留测试", "video_count": 1}
    assert "保留" in r2["msg"]
    with app_pkg._current_app.app_context():
        assert Folder.query.filter_by(path="R4B删留测试", is_deleted=0).count() == 1
        assert VideoCard.query.filter_by(title="外部身份证").count() == 1, \
            "分类下非项目身份证必须保留"


def test_ai_prompt_protects_root_folder(client):
    """AI 一级目录保护：video_enrich 提示词含「不得建议修改一级目录」约束 + 规则判定。"""
    from pathlib import Path

    from app import config as cfg
    from app.prompts import prompt_loader
    from app.services import folder_service

    for name in ("video_enrich.md", "video_enrich.default.md"):
        text = (Path(cfg.PROMPTS_DIR) / name).read_text(encoding="utf-8")
        assert "不得建议修改一级目录" in text, f"{name} 必须含一级目录保护约束"
    rendered = prompt_loader.render("video_enrich", title="t", desc="d",
                                    platform_ai_summary="", folder_paths="A")
    assert "不得建议修改一级目录" in rendered
    with app_pkg._current_app.app_context():
        root = _mk_folder("R4B一级保护")
        child = _mk_folder("子级", parent=root)
        assert folder_service.is_ai_rename_protected(root) is True
        assert folder_service.is_ai_rename_protected(child) is False
        assert folder_service.is_ai_rename_protected(None) is False


# ---- BUG-10：干净元数据切块（字幕/评论退出索引） ----


def test_split_clean_meta_sections(client):
    """split_clean_meta：结构化摘要拆 锚点块+分节块；主旨进锚点不重复。"""
    from app.services import chunk_service

    summary = (
        "一句话主旨：本视频讲解 Python 爬虫入门。\n"
        "\n"
        "要点：\n"
        "1. Requests 发请求三步走\n"
        "2. headers 伪造与代理配置\n"
        "\n"
        "核心结论：先用 Requests 再学框架\n"
        "金句：「爬虫学的是规范」\n"
        "适用人群：爬虫初学者\n"
    )
    drafts = chunk_service.split_clean_meta(
        "Python 爬虫教程", "从零学会爬虫", ["python", "爬虫"], summary)
    types = [d.source_type for d in drafts]
    assert types[0] == "ai_meta", "首块必为锚点块"
    anchor = drafts[0].content
    assert "标题：Python 爬虫教程" in anchor
    assert "文案：从零学会爬虫" in anchor
    assert "关键词：python、爬虫" in anchor
    assert "主旨：本视频讲解" in anchor and "一句话主旨：" not in anchor, "主旨剥离前缀"
    sections = [d for d in drafts if d.source_type == "ai_section"]
    texts = "\n".join(d.content for d in sections)
    assert "Requests 发请求三步走" in texts and "headers 伪造" in texts
    assert "核心结论：先用 Requests 再学框架" in texts
    assert "适用人群：爬虫初学者" in texts
    # 主旨行不重复进分节
    assert all("本视频讲解 Python 爬虫入门" not in d.content for d in sections)
    # chunk_index 连续递增
    assert [d.chunk_index for d in drafts] == list(range(len(drafts)))


def test_split_clean_meta_compat_and_empty(client):
    """split_clean_meta 兼容：旧格式摘要整篇单块；全空素材返回空列表。"""
    from app.services import chunk_service

    # 旧格式（无「要点：」）→ 单分节块（跳过主旨行）
    old_summary = "这个视频讲了很多内容，主要是工具评测。"
    drafts = chunk_service.split_clean_meta("旧格式", "", [], old_summary)
    assert [d.source_type for d in drafts] == ["ai_meta", "ai_section"]
    assert "工具评测" in drafts[1].content
    # 全空 → 空列表（调用方标 excluded）
    assert chunk_service.split_clean_meta("", "", [], "") == []
    # 单节超长硬切（>MAX_CHUNK=500 字）——1200 字确保硬切出多块（短尾不再被 MIN_CHUNK 合并）
    long_summary = "要点：\n1. " + "甲" * 1200
    drafts_long = chunk_service.split_clean_meta("超长", "", [], long_summary)
    assert len(drafts_long) >= 3, "单节超长必须硬切出多块"
    assert any(len(d.content) <= chunk_service.MAX_CHUNK for d in drafts_long), \
        "硬切主块不得超窗口"


def test_index_video_excludes_subtitle_comments_platform(client, monkeypatch):
    """BUG-10 index_video：字幕/评论/平台总结一律不进索引；锚点块+分节块进。"""
    from app.services import embedding_service

    monkeypatch.setattr("app.services.llm_client.embed",
                        lambda texts, **kw: [[0.05] * 8 for _ in texts])
    monkeypatch.setattr("app.services.vector_store.upsert", lambda cid, vec: True)
    monkeypatch.setattr("app.services.vector_store.add_fts", lambda cid, txt: True)
    c_json = '[{"user": "路人", "text": "这个教程实用", "likes": 66}]'
    with app_pkg._current_app.app_context():
        v = _mk_video(title="口径重构", comments=c_json, suffix="b10")
        v.subtitle_text = "这是字幕原文内容不应进库"
        v.subtitle_segments = '[{"text":"字幕句","start_ms":0,"end_ms":1200}]'
        v.desc_text = "官方文案内容"
        v.platform_ai_summary = "平台官方总结不应进库"
        v.ai_summary = ("一句话主旨：口径重构测试视频。\n\n要点：\n"
                        "1. 分节要点一\n2. 分节要点二\n")
        v.kb_status = "included"
        db.session.commit()
        vid = v.id
    with app_pkg._current_app.app_context():
        embedding_service.index_video(db.session.get(VideoCard, vid))
    with app_pkg._current_app.app_context():
        chunks = KnowledgeChunk.query.filter_by(video_id=vid).all()
        types = {c.source_type for c in chunks}
        assert "subtitle" not in types, "字幕不得进索引（BUG-10）"
        assert "comment" not in types, "评论不得进索引（BUG-10）"
        assert "platform_ai" not in types, "平台总结不得进索引（BUG-10）"
        contents = "\n".join(c.content for c in chunks)
        assert "这是字幕原文内容不应进库" not in contents
        assert "平台官方总结不应进库" not in contents
        assert "这个教程实用" not in contents
        assert "标题：口径重构" in contents and "官方文案内容" in contents
        assert "分节要点一" in contents and "分节要点二" in contents


def test_removed_ingest_keys_not_whitelisted(client):
    """BUG-10：撤销的入库策略键必须移出 AppSetting.KEYS 白名单。"""
    from app.models import AppSetting

    for gone in ("comments_in_search", "subtitle_ingest_mode", "embedding_eval_mode"):
        assert gone not in AppSetting.KEYS, f"{gone} 已随口径重构作废，不得再入白名单"
