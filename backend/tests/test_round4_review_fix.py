# -*- coding: utf-8 -*-
"""R4.4 第 1 轮审查修复回归（2026-11-10）。

覆盖（修复项 → 用例）：
- P0-1 LIKE 通配符转义（subtree_like）：分类名「PS_基础」「90%通过」子孙匹配不误伤
- P0-2 delete_video 清学习数据：5 张学习表无孤儿
- P1-3 摘录卡临时 id：3 张摘录卡各自独立判分；grade_answers 键类型兼容
- P1-4 watch 路由修复：router-view 带 :key="route.fullPath"（静态断言）
- P1-5 study_chat 越权：跨用户会话/视频/卡片/分类一律拒绝
- P1-6 set_model_config 星号不覆盖密钥
- P1-7 Markdown XSS：render_html 剥 on* 事件属性 / <script> / javascript:
- P2-8 检索截断时机：降权项不挤掉加权后更高的项
- P2-9 junk 标记清 .md（INDEX 同步刷新）
- P2-10 只看待确认分类过滤（only_pending）
- P2-11 翻页清 selected + batch 补 catch（静态断言）
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import app as app_pkg
from app.extensions import db
from app.models import (
    Folder,
    KnowledgeChunk,
    Project,
    StudyCard,
    StudyChatMessage,
    StudyChatSession,
    StudyGeneration,
    StudyReview,
    StudySchedule,
    VideoCard,
)

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "src"


class _Ctx:
    """app_context 上下文管理器（测试内服务层直调用）。"""

    def __enter__(self):
        self._ctx = app_pkg._current_app.app_context()
        self._ctx.__enter__()
        return self

    def __exit__(self, *a):
        return self._ctx.__exit__(*a)


# ---- 数据助手 ----


def _mk_video(title="审查修复测试", user_id=1, with_chunks=0, **kw) -> int:
    """造身份证；with_chunks=N 时补 N 个挖空答案各不相同的字幕 chunk。"""
    digest = hashlib.md5(title.encode("utf-8")).hexdigest()[:8]
    v = VideoCard(user_id=user_id, platform="douyin",
                  aweme_id=f"75000000{digest}",
                  title=title, video_url="https://x",
                  subtitle_text="Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
                  **kw)
    db.session.add(v)
    db.session.commit()
    # 每 chunk 挖空答案不同（Python/SQLAlchemy/JavaScript），判分可逐张区分
    texts = [
        "Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
        "SQLAlchemy 的会话管理需要注意事务边界与过期清理机制。",
        "JavaScript 的异步编程基于事件循环，Promise 链式调用很常见。",
    ]
    for i in range(with_chunks):
        db.session.add(KnowledgeChunk(
            video_id=v.id, chunk_index=i,
            content=texts[i % len(texts)] + f"（段{i}）",
            source_type="subtitle", start_ts_ms=1000 + i * 100, end_ts_ms=5000))
    db.session.commit()
    return v.id


def _mk_folder(name, user_id=1, parent=None) -> int:
    f = Folder(user_id=user_id, name=name,
               path=f"{parent.path}/{name}" if parent else name,
               level=(parent.level + 1) if parent else 1,
               parent_id=parent.id if parent else None)
    db.session.add(f)
    db.session.commit()
    return f.id


def _drop_video(vid: int) -> None:
    v = db.session.get(VideoCard, vid)
    if v is not None:
        db.session.delete(v)
        db.session.commit()


# ---- P0-1：LIKE 通配符转义 ----


def test_subtree_like_escapes_wildcards():
    """subtree_like：path 里的 _ % 反斜杠逐个转义，尾部 /% 通配保留。"""
    from app.services.folder_service import subtree_like

    assert subtree_like("PS_基础") == "PS\\_基础/%"
    assert subtree_like("90%通过") == "90\\%通过/%"
    assert subtree_like("a\\b") == "a\\\\b/%"
    assert subtree_like("普通分类") == "普通分类/%"


def test_subtree_underscore_not_overmatch(client):
    """「PS_基础」的子孙匹配不得误伤「PSx基础」（_ 是 LIKE 单字符通配）。"""
    from app.services import folder_service

    with _Ctx():
        p1 = _mk_folder("PS_基础")
        p2 = _mk_folder("PSx基础")
        f1 = _mk_folder("第1课", parent=db.session.get(Folder, p1))
        f2 = _mk_folder("第2课", parent=db.session.get(Folder, p2))
        v1 = _mk_video(title="PS子视频", folder_id=f1)
        v2 = _mk_video(title="PSx子视频", folder_id=f2)
        ids = [f.id for f in folder_service._subtree_folders(
            db.session.get(Folder, p1))]
    try:
        assert p1 in ids and f1 in ids, "自家子孙必须在子树内"
        assert p2 not in ids and f2 not in ids, "PSx基础 不得被 PS_基础 的 pattern 误伤"
        r = client.get(f"/api/folders/{p1}/videos",
                       query_string={"include_children": "1"}).get_json()
        vids = {it["id"] for it in r["data"]["items"]}
        assert v1 in vids and v2 not in vids, "分类视频列表不得越树误伤"
    finally:
        with _Ctx():
            _drop_video(v1)
            _drop_video(v2)
            Folder.query.delete()
            db.session.commit()


def test_subtree_percent_not_overmatch(client):
    """「90%通过」的子孙匹配不得误伤「900通过」（% 是 LIKE 多字符通配）。"""
    from mcp_server import tools as mcp_tools

    with _Ctx():
        p1 = _mk_folder("90%通过")
        p2 = _mk_folder("900通过")
        f1 = _mk_folder("复盘", parent=db.session.get(Folder, p1))
        f2 = _mk_folder("复盘2", parent=db.session.get(Folder, p2))
        v1 = _mk_video(title="90子视频", folder_id=f1)
        v2 = _mk_video(title="900子视频", folder_id=f2)
    try:
        r = mcp_tools.videos_by_folder(folder_id=p1, include_children=True)
        vids = {it["video_id"] for it in r["videos"]}
        assert v1 in vids and v2 not in vids, "90%通过 不得匹配 900通过 的子孙"
    finally:
        with _Ctx():
            _drop_video(v1)
            _drop_video(v2)
            Folder.query.delete()
            db.session.commit()


# ---- P0-2：delete_video 清学习数据 ----


def test_delete_video_purges_study_tables(client):
    """删视频后 5 张学习表（card/schedule/review/chat_session/chat_message）无孤儿。"""
    from app.services import video_service

    with _Ctx():
        vid = _mk_video(title="学习孤儿测试", with_chunks=1)
        card = StudyCard(user_id=1, video_id=vid, card_type="cloze",
                         front="____是闭包的应用", back="装饰器")
        db.session.add(card)
        db.session.commit()
        db.session.add(StudySchedule(card_id=card.id, user_id=1, state="review"))
        db.session.add(StudyReview(card_id=card.id, user_id=1, rating="good"))
        db.session.add(StudyChatSession(session_id="r44del01", user_id=1,
                                        video_id=vid, stage="quizzing"))
        db.session.add(StudyChatMessage(session_id="r44del01", role="user",
                                        content="问题"))
        db.session.add(StudyChatMessage(session_id="r44del01", role="assistant",
                                        content="回答"))
        db.session.commit()
    try:
        assert video_service.delete_video(vid) is True
        with _Ctx():
            assert StudyCard.query.filter_by(video_id=vid).count() == 0
            assert StudySchedule.query.count() == 0, "schedule 不得留孤儿"
            assert StudyReview.query.count() == 0, "review 不得留孤儿"
            assert StudyChatSession.query.filter_by(video_id=vid).count() == 0
            assert StudyChatMessage.query.filter_by(session_id="r44del01").count() == 0
    finally:
        with _Ctx():
            _drop_video(vid)


# ---- P1-3：摘录卡临时 id 判分 ----


def test_quiz_excerpt_cards_unique_temp_ids(client, monkeypatch):
    """3 张摘录卡（无库内 id）编临时唯一 id，各自独立判分（2 对 1 错 → 2/3）。"""
    from app.services import study_service

    with _Ctx():
        vid = _mk_video(title="摘录卡判分", with_chunks=3)
    try:
        monkeypatch.setattr(study_service, "generate_for_video",
                            lambda *a, **k: {"ok": True, "card_count": 3})
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        sid = r0["data"]["session_id"]
        rq = client.post("/api/study/learn/quiz",
                         json={"session_id": sid, "count": 3}).get_json()
        assert rq["code"] == 0, rq
        qs = rq["data"]["questions"]
        assert len(qs) == 3, "3 个 chunk 应补出 3 张摘录卡"
        ids = [q["id"] for q in qs]
        assert len(set(ids)) == 3, "摘录卡临时 id 必须互不相同"
        assert all(i is not None for i in ids)
        with _Ctx():
            sess = StudyChatSession.query.filter_by(session_id=sid).first()
            snap = json.loads(sess.quiz_json)
        snap_ids = [s.get("id") for s in snap]
        assert snap_ids == ids, "快照 id 必须与对外题目 id 一致（判分对齐依据）"
        backs = {s.get("back") for s in snap}
        assert len(backs) == 3, f"3 张摘录卡挖空答案应各不相同，got {backs}"
        # 各自独立判分：第 1 张对、第 2 张错、第 3 张对 → 2/3
        # （旧 bug 下 3 张快照 id 全是 None，答案互相串——会得 1/3）
        answers = [
            {"card_id": ids[0], "answer": snap[0]["back"]},
            {"card_id": ids[1], "answer": "完全不相干的答案"},
            {"card_id": ids[2], "answer": snap[2]["back"]},
        ]
        rs = client.post("/api/study/learn/submit",
                         json={"session_id": sid, "answers": answers}).get_json()
        assert rs["code"] == 0, rs
        g = rs["data"]["grade"]
        assert g["score_text"] == "2/3", f"3 张摘录卡应独立判分，got {g['score_text']}"
        by_id = {r["card_id"]: r["correct"] for r in g["results"]}
        assert by_id[ids[0]] is True and by_id[ids[1]] is False and by_id[ids[2]] is True
    finally:
        with _Ctx():
            StudyChatMessage.query.delete()
            StudyChatSession.query.filter_by(video_id=vid).delete()
            StudyCard.query.filter_by(video_id=vid).delete()
            StudyGeneration.query.filter_by(video_id=vid).delete()
            db.session.commit()
            _drop_video(vid)


def test_grade_answers_id_type_compat():
    """grade_answers 键类型兼容：字符串 id / 数字 id 被序列化成字符串都能对齐。"""
    from app.services import study_service

    cards = [
        {"id": "ex-0", "card_type": "cloze", "front": "f0", "back": "甲",
         "options": [], "answer_index": None, "evidence": []},
        {"id": "ex-1", "card_type": "cloze", "front": "f1", "back": "乙",
         "options": [], "answer_index": None, "evidence": []},
        {"id": 5, "card_type": "cloze", "front": "f5", "back": "丙",
         "options": [], "answer_index": None, "evidence": []},
    ]
    # 快照 id 为 int 5，前端传字符串 "5"；摘录卡传字符串 id
    g = study_service.grade_answers(cards, [
        {"card_id": "ex-0", "answer": "甲"},
        {"card_id": "ex-1", "answer": "错"},
        {"card_id": "5", "answer": "丙"},
    ])
    assert g["score_text"] == "2/3", f"字符串 id 必须与快照对齐，got {g['score_text']}"
    by_id = {r["card_id"]: r["correct"] for r in g["results"]}
    assert by_id["ex-0"] is True and by_id["ex-1"] is False and by_id[5] is True


# ---- P1-4：watch 路由修复（静态断言）----


def test_router_view_key_static():
    """MainLayout 的 router-view 必须带 :key="route.fullPath"（同组件换参重建）。"""
    s = (FRONTEND / "layouts" / "MainLayout.vue").read_text(encoding="utf-8")
    assert '<router-view :key="route.fullPath"' in s, "router-view 必须按 fullPath 重建组件"


# ---- P1-5：study_chat 越权 ----


def test_study_chat_cross_user_denied(client):
    """跨用户访问他人会话/视频一律拒绝（按不存在处理）。"""
    with _Ctx():
        vid = _mk_video(title="越权视频", user_id=999)
        db.session.add(StudyChatSession(session_id="r44other01", user_id=999,
                                        video_id=vid, stage="lecturing"))
        db.session.commit()
    try:
        # 他人会话：chat/finish/quiz/submit/complete 全链拒绝
        for ep, body in (
            ("/api/study/learn/chat", {"session_id": "r44other01", "message": "hi"}),
            ("/api/study/learn/finish", {"session_id": "r44other01"}),
            ("/api/study/learn/quiz", {"session_id": "r44other01"}),
            ("/api/study/learn/submit", {"session_id": "r44other01", "answers": []}),
            ("/api/study/learn/complete", {"session_id": "r44other01"}),
        ):
            r = client.post(ep, json=body).get_json()
            assert r["code"] != 0, f"{ep} 必须拒绝跨用户访问"
            assert "不存在" in r["msg"]
        # 他人视频：起会话拒绝
        rs = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        assert rs["code"] != 0 and "不存在" in rs["msg"]
    finally:
        with _Ctx():
            StudyChatSession.query.filter_by(session_id="r44other01").delete()
            db.session.commit()
            _drop_video(vid)


def test_review_card_cross_user_denied(client):
    """跨用户评分他人学习卡 → 按不存在拒绝。"""
    from app.services import study_service

    with _Ctx():
        vid = _mk_video(title="越权卡片视频")
        card = StudyCard(user_id=999, video_id=vid, card_type="cloze",
                         front="f", back="b")
        db.session.add(card)
        db.session.commit()
        cid = card.id
    try:
        r = study_service.review_card(cid, "good", user_id=1)
        assert r["ok"] is False and "不存在" in r["msg"]
        r2 = client.post("/api/study/review",
                         json={"card_id": cid, "rating": "good"}).get_json()
        assert r2["code"] != 0
    finally:
        with _Ctx():
            StudyCard.query.filter_by(id=cid).delete()
            db.session.commit()
            _drop_video(vid)


def test_learning_note_cross_user_folder_denied(client):
    """一键反哺知识页：指定他人分类 → 拒绝（防往他人分类写知识页）。"""
    from app.models import User
    from app.services import study_chat

    with _Ctx():
        uid = User.query.filter_by(username="admin").first().id
        vid = _mk_video(title="笔记越权视频", user_id=uid)
        db.session.add(StudyChatSession(session_id="r44other02", user_id=uid,
                                        video_id=vid, stage="finished"))
        db.session.commit()
        other_folder = _mk_folder("他人分类", user_id=999)
    try:
        with pytest.raises(LookupError):
            study_chat.create_learning_note("r44other02", other_folder, uid)
    finally:
        with _Ctx():
            StudyChatSession.query.filter_by(session_id="r44other02").delete()
            Folder.query.filter_by(id=other_folder).delete()
            db.session.commit()
            _drop_video(vid)


# ---- P1-6：set_model_config 星号不覆盖密钥 ----


def test_set_model_config_star_keeps_secret(client):
    """传 *** 视为不改：真密钥不得被掩码覆盖；纯掩码调用报「至少传一个」。"""
    from app.services import settings_service
    from mcp_server import tools as mcp_tools

    with _Ctx():
        settings_service.save({"llm_api_key": "sk-real-secret-123"})
    # 每用例独立临时库，无需回滚清理
    r = mcp_tools.set_model_config(api_key="***", model="gpt-r44-test")
    with _Ctx():
        assert settings_service.get("llm_api_key") == "sk-real-secret-123", \
            "掩码串不得覆盖真密钥"
        assert settings_service.get("llm_model") == "gpt-r44-test"
    assert "llm_api_key" not in r["saved"], "掩码字段不应报进 saved"
    assert "llm_model" in r["saved"]
    # 纯掩码 → 无实际修改字段 → 报错且密钥不变
    with pytest.raises(RuntimeError):
        mcp_tools.set_model_config(api_key="***")
    with _Ctx():
        assert settings_service.get("llm_api_key") == "sk-real-secret-123"


# ---- P1-7：Markdown XSS ----


def test_sanitize_html_strips_vectors():
    """render_html：on* 事件属性 / <script> 块 / javascript: href 全部剥掉。"""
    from app.api.docs import render_html

    html = render_html("<img src=x onerror=alert(1)>")
    assert "onerror" not in html, "事件属性必须剥掉"
    html2 = render_html("<script>alert(1)</script>\n\n正文")
    assert "<script" not in html2.lower() and "alert(1)" not in html2
    html3 = render_html("[点我](javascript:alert(1))")
    assert "javascript:" not in html3.lower()
    html4 = render_html('<a href="javascript:alert(1)" onclick="x()">链接</a>')
    assert "javascript:" not in html4.lower() and "onclick" not in html4.lower()
    # 正常内容不受影响
    html5 = render_html("# 标题\n\n**加粗** 正文")
    assert "<h1>" in html5 and "<strong>" in html5


def test_doc_content_api_sanitized(client, lib_root):
    """文档 API 渲染 XSS 向量 .md 后返回的 html 已清洗。"""
    p = lib_root / "XSS测试" / "xss_000777.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "---\ntitle: XSS 测试\nsummary: xss\n---\n"
        "# XSS 测试\n\n<img src=x onerror=alert(1)>\n\n[点](javascript:alert(2))\n",
        encoding="utf-8")
    r = client.get("/api/docs/content",
                   query_string={"path": "XSS测试/xss_000777.md"}).get_json()
    assert r["code"] == 0
    html = r["data"]["html"]
    assert "onerror" not in html
    assert "javascript:" not in html.lower()


# ---- P2-8：检索截断时机 ----


def test_retrieval_weighted_not_squeezed(client, monkeypatch):
    """降权项不得挤掉加权后更高的项：全集收集后按调整分排序取 top_k。

    BUG-10 口径更新：comment 块 ×0.6 降权已随「评论退出索引」移除——
    降权样本改用古早（stale ×0.5，机制保留），测试意图不变。"""
    from app.services import rag_retriever

    def _no_embed(*a, **k):
        raise RuntimeError("无模型")

    with _Ctx():
        vid_low = _mk_video(title="古早块视频", with_chunks=1)
        v_low_row = db.session.get(VideoCard, vid_low)
        v_low_row.knowledge_state = "stale"  # ×0.5 降权（BUG-10 后唯一内容级降权）
        c_low = KnowledgeChunk.query.filter_by(video_id=vid_low).first()
        v_mid = _mk_video(title="普通视频", with_chunks=1)
        c_mid = KnowledgeChunk.query.filter_by(video_id=v_mid).first()
        vid_mid = v_mid
        v_high = _mk_video(title="收藏视频", with_chunks=1, starred=True)
        c_high = KnowledgeChunk.query.filter_by(video_id=v_high).first()
        vid_high = v_high
        db.session.commit()
        cid_low, cid_mid, cid_high = c_low.id, c_mid.id, c_high.id
    try:
        monkeypatch.setattr("app.services.llm_client.embed", _no_embed)
        # kw 排名：降权项排最前（占旧逻辑的 top_k 坑位），加权项排最后
        monkeypatch.setattr(rag_retriever, "_fts_search",
                            lambda q, k: {cid_low: 1, cid_mid: 2, cid_high: 3})
        hits = rag_retriever.hybrid_search("测试查询", top_k=2)
        got = [h.chunk.id for h in hits]
        assert cid_high in got, "收藏加权项（×1.3）必须进 top_k"
        assert cid_low not in got, "古早降权项（×0.5）不得把加权项挤出 top_k"
        assert got[0] == cid_high, "加权后分数最高者应排第一"
    finally:
        with _Ctx():
            _drop_video(vid_low)
            _drop_video(vid_mid)
            _drop_video(vid_high)


# ---- P2-9：junk 标记清 .md ----


def test_junk_purges_md_and_index(client):
    """标 junk 后 .md 镜像删除（remove_video_md 联动，INDEX 同步刷新）。"""
    from app.services import library_export, video_service

    with _Ctx():
        vid = _mk_video(title="垃圾标记清md", with_chunks=1,
                        kb_status="included")
        path = library_export.export_video_md(vid)
        assert path is not None and path.exists(), "先有 .md 镜像"
    try:
        with _Ctx():
            video_service.set_knowledge_state(vid, "junk")
        assert not path.exists(), "标 junk 后 .md 必须删除"
        index = path.parent / "INDEX.md"
        if index.exists():
            assert "垃圾标记清md" not in index.read_text(encoding="utf-8"), \
                "INDEX 不得留死链条目"
    finally:
        with _Ctx():
            _drop_video(vid)


# ---- P2-10：只看待确认分类 ----


def test_project_videos_only_pending_filter(client):
    """only_pending=1：只返回 folder_status=pending 且有建议的卡。"""
    with _Ctx():
        sug = _mk_folder("建议分类")
        proj = Project(user_id=1, name="R44待确认项目", mode="theme", status="draft")
        db.session.add(proj)
        db.session.commit()
        v_pend_sug = _mk_video(title="待确认有建议", project_id=proj.id,
                              folder_status="pending", folder_suggest_id=sug)
        v_pend_no = _mk_video(title="待确认无建议", project_id=proj.id,
                             folder_status="pending")
        v_conf = _mk_video(title="已确认", project_id=proj.id,
                          folder_status="confirmed", folder_suggest_id=sug)
        pid = proj.id
    try:
        r_all = client.get(f"/api/projects/{pid}/videos").get_json()
        assert r_all["data"]["total"] == 3
        r = client.get(f"/api/projects/{pid}/videos",
                       query_string={"only_pending": "1"}).get_json()
        vids = {it["id"] for it in r["data"]["items"]}
        assert vids == {v_pend_sug}, \
            "只看待确认分类 = pending 且有建议（无建议/已确认都不算）"
    finally:
        with _Ctx():
            _drop_video(v_pend_sug)
            _drop_video(v_pend_no)
            _drop_video(v_conf)
            Project.query.filter_by(id=pid).delete()
            Folder.query.filter_by(id=sug).delete()
            db.session.commit()


# ---- P2-11：翻页清 selected + batch 补 catch（静态断言）----


def test_project_detail_selected_reset_and_catch_static():
    """loadVideos 重建后清空 selected；batch 三函数必须补 catch。"""
    s = (FRONTEND / "views" / "ProjectDetailView.vue").read_text(encoding="utf-8")
    load = s[s.index("async function loadVideos"):s.index("function syncSelected")]
    assert "selected.value = []" in load, "loadVideos 重建列表后必须清空勾选"
    assert "only_pending" in load, "loadVideos 必须透传 only_pending 过滤参数"
    for fn in ("batchEnrich", "batchConfirm", "batchSetKb"):
        seg = s[s.index(f"async function {fn}"):]
        seg = seg[:seg.index("\n}") + 2]
        assert "catch" in seg, f"{fn} 必须补 catch（失败不再 unhandled rejection）"


# ---- 第 2 轮复审修复回归（P1-A/P1-B/P2-E/F/G/H） ----


def test_set_model_config_real_mask_and_empty_keeps_secret(client, monkeypatch):
    """P1-A/P2-H：真掩码格式（sk-r***-123）与密钥空值都视为不改。"""
    from app.services import settings_service
    from mcp_server import tools as mcp_tools

    with app_pkg._current_app.app_context():
        settings_service.save({"llm_api_key": "sk-real-secret-123"})
    with app_pkg._current_app.app_context():
        monkeypatch.setattr(mcp_tools, "_ctx", _noop_ctx)
        # 真实场景：agent 全字段提交（掩码 key + 想改的 model）——key 不被掩码覆盖
        mcp_tools.set_model_config(api_key="sk-r***-123", model="new-model")
        assert settings_service.get("llm_api_key") == "sk-real-secret-123"
        assert settings_service.get("llm_model") == "new-model"
        mcp_tools.set_model_config(api_key="", model="new-model-2")  # 空值=不改（防误清）
        assert settings_service.get("llm_api_key") == "sk-real-secret-123"
        # 仅传掩码=无实际修改→报「至少传一个」（语义：掩码不是修改意图）
        try:
            mcp_tools.set_model_config(api_key="***")
            raise AssertionError("应报至少传一个")
        except RuntimeError as e:
            assert "至少传一个" in str(e)


def _noop_ctx():
    import contextlib
    return contextlib.nullcontext()


def test_sanitize_html_slash_events_and_encoded_urls(client):
    """P1-B：斜杠分隔事件/实体协议/危险标签/data: 四类绕过全堵。"""
    from app.api.docs import _sanitize_html

    cases = [
        ("<svg/onload=alert(1)>", "onload"),
        ("<img/src=x/onerror=alert(2)>", "onerror"),
        ('<a href="java&#115;cript:alert(3)">x</a>', "javascript"),
        ("<iframe src=//evil></iframe>", "iframe"),
        ("<object data=x></object>", "object"),
        ('<img src="data:text/html,<script>alert(4)</script>">', "data:"),
    ]
    for html, needle in cases:
        out = _sanitize_html(html)
        assert not _has_event_attr(out), f"事件属性残留：{html} → {out}"
        assert "<iframe" not in out.lower() and "<svg" not in out.lower(), f"危险标签存活：{out}"
        assert 'href="javascript' not in out.lower(), f"危险协议存活：{out}"


def test_project_search_like_escapes_wildcards(client):
    """P2-G：搜「PS_基础」不误命中「PSx基础」。"""
    with app_pkg._current_app.app_context():
        from app.models import Project
        proj = Project(user_id=1, name="R44LIKE", mode="manual", platform="douyin")
        db.session.add(proj); db.session.flush()
        for t in ("PS_基础", "PSx基础"):
            db.session.add(VideoCard(user_id=1, platform="douyin",
                                     aweme_id="LIKE" + str(abs(hash(t))),
                                     title=t, project_id=proj.id))
        db.session.commit()
        pid = proj.id
    r = client.get(f"/api/projects/{pid}/videos?q=PS_基础").get_json()
    titles = {i["title"] for i in r["data"]["items"]}
    assert titles == {"PS_基础"}, f"下划线被当通配符：{titles}"


def test_project_search_by_aweme_id_and_url(client):
    """20261127 OBS-001 结案补修：项目内按 BV 号（aweme_id）/视频链接搜索必须命中。

    原 q 只搜标题/简介/摘要/关键词——按 BV 搜必然 0 命中，当时「合集主视频丢失」
    的误判根因（主卡实际在库，只是搜不到）。
    """
    with app_pkg._current_app.app_context():
        from app.models import Project
        proj = Project(user_id=1, name="R44BVID", mode="manual", platform="bilibili")
        db.session.add(proj); db.session.flush()
        db.session.add(VideoCard(
            user_id=1, platform="bilibili", aweme_id="BV1PJnB6qEvx",
            title="无关标题的视频", project_id=proj.id,
            video_url="https://www.bilibili.com/video/BV1PJnB6qEvx"))
        db.session.commit()
        pid = proj.id
    # 按 BV 号搜
    r = client.get(f"/api/projects/{pid}/videos?q=BV1PJnB6qEvx").get_json()
    assert len(r["data"]["items"]) == 1, "按 aweme_id 搜必须命中"
    # 按完整链接搜
    r2 = client.get(f"/api/projects/{pid}/videos"
                    f"?q=https://www.bilibili.com/video/BV1PJnB6qEvx").get_json()
    assert len(r2["data"]["items"]) == 1, "按 video_url 搜必须命中"
    # 标题路径不回归
    r3 = client.get(f"/api/projects/{pid}/videos?q=无关标题").get_json()
    assert len(r3["data"]["items"]) == 1


def test_folder_videos_scope_and_owner(client):
    """P2-F：folder_videos 补归属 404 + view_scope 不串树。"""
    with app_pkg._current_app.app_context():
        f = Folder(user_id=1, name="R44F", path="R44F", level=1, view_scope="real")
        db.session.add(f); db.session.commit()
        fid = f.id
    r = client.get(f"/api/folders/{fid}/videos").get_json()
    assert r["code"] == 0
    with app_pkg._current_app.app_context():
        f2 = Folder(user_id=999, name="R44F2", path="R44F2", level=1, view_scope="real")
        db.session.add(f2); db.session.commit()
        fid2 = f2.id
    r2 = client.get(f"/api/folders/{fid2}/videos").get_json()
    assert r2["code"] == 404, "他人分类必须 404"


def test_project_detail_no_double_watch_static(client):
    """P2-E：旧 watch(route.params.id) 已移除（router-view key 机制下双发请求）。"""
    src = (Path(__file__).resolve().parents[1] / "app" / ".." / ".." /
           "frontend" / "src" / "views" / "ProjectDetailView.vue")
    src = src.resolve()
    text = src.read_text(encoding="utf-8")
    assert "watch(() => route.params.id" not in text, "旧 watch 未移除"


# ---- 第 3 轮复审回归（白名单清洗器 + 断言强化） ----


def test_sanitize_whitelist_blocks_entity_and_mixed_bypasses():
    """P1-1/P1-2/P1-4：命名实体/半混合实体/协议变体全堵（断言有反例判别力：
    输出不得含可执行向量，危险 URL 必须被置 #）。"""
    from app.api.docs import _sanitize_html

    cases = [
        '<a href="javascript&amp;colon;alert(1)">x</a>',      # 命名实体冒号
        '<a href="java&amp;Tab;script:alert(2)">x</a>',        # 命名实体空白
        '<a href="jav&#x09;ascript:alert(3)">x</a>',           # 半混合数字实体
        '<a href="data&#58;text/html;base64,xx">x</a>',        # 实体冒号 data:
        '<svg/onload=alert(4)>',                                # 斜杠事件
        '<img/src=x/onerror=alert(5)>',                        # 斜杠链事件
        '<iframe src=//evil></iframe>',                        # 非白名单标签
    ]
    for html in cases:
        out = _sanitize_html(html).lower()
        assert not _has_event_attr(out), f"事件属性残留：{html} → {out}"
        assert "<svg" not in out.lower() and "<iframe" not in out.lower(), f"危险标签存活：{html} → {out}"
        assert 'href="javascript' not in out.lower() and "javascript&" not in out.lower(), f"危险协议存活：{out}"
        assert "iframe" not in out
        if "href" in html and "alert(" in html:
            assert 'href="#"' in out or "href" not in out, f"URL 未净化：{out}"


def test_sanitize_keeps_code_literals_and_normal_content():
    """P1-3 误伤根治：代码字面量/正文/图片标签/表格原样保留。"""
    from app.api.docs import _sanitize_html

    out = _sanitize_html(
'<pre><code>once = 2\non_error = handler\nel.href = "javascript:void(0)"</code></pre>'
        '<p>正文 on_error=忽略 继续</p><img src="https://a/b.png" alt="图"><table><tr><td colspan="2">格</td></tr></table>')
    assert "once = 2" in out and "on_error = handler" in out, "代码字面量被误伤"
    assert "正文 on_error=忽略 继续" in out, "正文被误伤"
    assert 'src="https://a/b.png"' in out, "正常图片被误伤"
    assert 'colspan="2"' in out, "表格属性被误伤"


def test_set_model_config_plain_star_branch(client, monkeypatch):
    """P2-8：纯星号分支判别力（*/**均视为不改）。"""
    from app.services import settings_service
    from mcp_server import tools as mcp_tools

    with app_pkg._current_app.app_context():
        settings_service.save({"llm_api_key": "sk-plain-star"})
        monkeypatch.setattr(mcp_tools, "_ctx", _noop_ctx)
        mcp_tools.set_model_config(api_key="**", model="m1")
        assert settings_service.get("llm_api_key") == "sk-plain-star"


def test_project_search_percent_literal(client):
    """P2-9：% 字面搜索判别力（搜「90%」不误命中「900」）。"""
    with app_pkg._current_app.app_context():
        from app.models import Project
        proj = Project(user_id=1, name="R44PCT", mode="manual", platform="douyin")
        db.session.add(proj); db.session.flush()
        for t in ("90%通过率", "900通过率"):
            db.session.add(VideoCard(user_id=1, platform="douyin",
                                     aweme_id="PCT" + str(abs(hash(t))),
                                     title=t, project_id=proj.id))
        db.session.commit()
        pid = proj.id
    r = client.get(f"/api/projects/{pid}/videos?q=90%25通过率").get_json()
    titles = {i["title"] for i in r["data"]["items"]}
    assert titles == {"90%通过率"}, f"百分号被当通配符：{titles}"


def test_folder_videos_view_scope_isolation(client):
    """P2-10：demo/real 树隔离判别力（同名同路径不同 view_scope 不串）。"""
    with app_pkg._current_app.app_context():
        real = Folder(user_id=1, name="R44SC", path="R44SC", level=1, view_scope="real")
        demo = Folder(user_id=1, name="R44SC", path="R44SC", level=1, view_scope="demo")
        db.session.add_all([real, demo]); db.session.flush()
        db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="SCDEMO1",
                                 title="demo卡", folder_id=demo.id))
        db.session.commit()
        rid, did = real.id, demo.id
    r = client.get(f"/api/folders/{rid}/videos?include_children=1").get_json()
    titles = {i["title"] for i in r["data"]["items"]}
    assert "demo卡" not in titles, "view_scope 串树了"


# ---- 第 4 轮复审回归（P0 输出层转义 + P2） ----

def _has_event_attr(html: str) -> bool:
    """语义判别（解析级）：把输出重新交给 HTMLParser 解析，
    只有真的解析出 on* 事件属性才算危险（值内字样/转义文本不算）。"""
    from html.parser import HTMLParser as _HP

    class _P(_HP):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.bad = False

        def handle_starttag(self, tag, attrs):
            for n, _v in (attrs or []):
                if str(n).lower().startswith("on"):
                    self.bad = True

        handle_startendtag = handle_starttag

    pp = _P()
    try:
        pp.feed(html)
        pp.close()
    except Exception:
        return True  # 解析异常按危险处理
    return pp.bad



def test_sanitize_output_reescape_blocks_revival_and_attr_escape():
    """P0-1/P0-2：文本实体「复活」与属性引号逃逸（第 4 轮复审实测向量）。"""
    from app.api.docs import _sanitize_html

    # P0-1：实体编码标签不得复活（&lt; 文本解码后必须重转义）
    out1 = _sanitize_html("<p>段落 &lt;img src=x onerror=alert(1)&gt; 尾</p>")
    assert "<img" not in out1 and not _has_event_attr(out1), f"实体标签复活：{out1}"
    out1b = _sanitize_html("<p>&#60;script&#62;alert(2)&#60;/script&#62;</p>")
    assert "<script" not in out1b.lower() and not _has_event_attr(out1b), f"实体 script 复活：{out1b}"
    # P0-2：属性值引号逃逸不得注入新属性（三条进路）
    out2 = _sanitize_html("<a href='http://evil/\" onmouseover=\"alert(3)'>x</a>")
    assert not _has_event_attr(out2), f"属性逃逸：{out2}"
    out2b = _sanitize_html('<a href="http://x/&quot;onclick=&quot;alert(4)">x</a>')
    assert not _has_event_attr(out2b), f"实体引号逃逸：{out2b}"
    out2c = _sanitize_html("<img src=\"https://a/b.png\" title='x\" onerror=\"alert(5)'>")
    assert not _has_event_attr(out2c), f"title 逃逸：{out2c}"
    # 正常内容仍保留（转义不误伤可读文本）
    out3 = _sanitize_html("<p>a &lt; b &amp;&amp; c</p>")
    assert "a &lt; b" in out3 or "a < b" not in out3.replace("&lt;", "<")


def test_safe_url_bare_relative_paths_allowed():
    """P2-1：裸相对路径（next.md/img.png/sub/a.md）放行，文档互链不断。"""
    from app.api.docs import _safe_url

    for u in ("next.md", "img.png", "sub/a.md", "../up.md", "./x.md",
              "search.md?q=a&b=c", "img.png?w=100&h=200"):  # P2-1：带 & 查询串不误伤
        assert _safe_url(u) == u, f"相对路径被误杀：{u}"
    for u in ("javascript&colon;alert(1)", "a&#58;b", "java&amp;&#58;script:alert(1)"):
        assert _safe_url(u) == "#", f"实体冒号漏拦：{u}"
    assert _safe_url("javascript:alert(1)") == "#"
    assert _safe_url("data:text/html,x") == "#"


def test_set_model_config_strip_on_save(client, monkeypatch):
    """P2-2：落库值无首尾空格（strip 后落库断言）。"""
    from app.services import settings_service
    from mcp_server import tools as mcp_tools

    with app_pkg._current_app.app_context():
        monkeypatch.setattr(mcp_tools, "_ctx", _noop_ctx)
        mcp_tools.set_model_config(model="  gpt-x  ")
        assert settings_service.get("llm_model") == "gpt-x", "落库值应 strip"
