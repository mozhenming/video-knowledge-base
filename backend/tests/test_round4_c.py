# -*- coding: utf-8 -*-
"""R4.3 学习闭环测试（待学习 + 复习老师全流程）。

覆盖（自测清单 1-14+）：
- 📚 toggle-to-learn 幂等 / to_dict 透出 / 学习状态机流转 / 待学习清单 API
- 老师开场讲解（mock LLM）/ 苏格拉底提示词关键规则断言
- 「已学习完毕」→ 出题流转 / audit 拒收无引用题与幻觉引用
- 答题判分 MCQ+填空+简答 / 错题入 _wrong.md / learner.md 回写 / 学完标记
- 生成学习卡按钮 API / 每日 token 预算校验拦截 / auto_generate 开关接线
- LLM 未配置降级不阻断 / 一键反哺知识页（学习知识页落 WikiPage）
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import app as app_pkg
from app.extensions import db
from app.models import StudyChatSession, StudyCard, StudyGeneration, VideoCard


# ---- 测试数据助手 ----


def _mk_video(aweme: str, title: str = "R4C学习视频", with_chunk: bool = True, **kw) -> int:
    """造一个带字幕材料的视频身份证（含 subtitle chunk 供出题/audit）。"""
    v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme,
                  title=title, video_url="https://x",
                  subtitle_text="Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
                  ai_summary="装饰器与闭包的关系讲解。", **kw)
    db.session.add(v)
    db.session.commit()
    if with_chunk:
        from app.models import KnowledgeChunk

        db.session.add(KnowledgeChunk(
            video_id=v.id, chunk_index=0,
            content="Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
            source_type="subtitle", start_ts_ms=1000, end_ts_ms=5000))
        db.session.commit()
    return v.id


def _cleanup(vid: int) -> None:
    v = db.session.get(VideoCard, vid)
    if v is not None:
        StudyChatSession.query.filter_by(video_id=vid).delete()
        from app.models import StudyChatMessage

        StudyChatMessage.query.delete()
        StudyGeneration.query.filter_by(video_id=vid).delete()
        StudyCard.query.filter_by(video_id=vid).delete()
        db.session.delete(v)
        db.session.commit()


class _Ctx:
    """app_context 上下文管理器（测试内服务层直调用）。"""

    def __enter__(self):
        self._ctx = app_pkg._current_app.app_context()
        self._ctx.__enter__()
        return self

    def __exit__(self, *a):
        return self._ctx.__exit__(*a)


def _fake_chat(reply: str = "## 学习框架\n装饰器模块。"):
    """mock llm_client.chat（固定回复 + token 计数）。"""
    def _fn(messages, **kw):
        return {"content": reply, "prompt_tokens": 10, "completion_tokens": 20,
                "total_tokens": 30}
    return _fn


def _mock_llm(monkeypatch, reply: str = "## 学习框架\n装饰器模块。"):
    from app.services import llm_client

    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(llm_client, "chat", _fake_chat(reply))


# ---- 1. 📚 待学习按钮：toggle 幂等 / to_dict ----


def test_toggle_to_learn_idempotent(client):
    """toggle-to-learn 幂等切换：开→关→开，返回新状态，与⭐互不绑定。"""
    with _Ctx():
        vid = _mk_video("7500000000000096101")
    try:
        r1 = client.post(f"/api/videos/{vid}/toggle-to-learn").get_json()
        assert r1["code"] == 0 and r1["data"]["to_learn"] is True
        assert r1["data"]["learn_state"] == "queued" and "加入" in r1["msg"]
        r2 = client.post(f"/api/videos/{vid}/toggle-to-learn").get_json()
        assert r2["data"]["to_learn"] is False
        r3 = client.post(f"/api/videos/{vid}/toggle-to-learn").get_json()
        assert r3["data"]["to_learn"] is True
        # 与⭐收藏互不绑定：收藏开关不动 to_learn
        client.post(f"/api/videos/{vid}/toggle-star")
        with _Ctx():
            d = db.session.get(VideoCard, vid).to_dict()
            assert d["to_learn"] is True and d["learn_state"] == "queued"
            assert d["starred"] is True
    finally:
        with _Ctx():
            _cleanup(vid)


def test_toggle_to_learn_missing_404(client):
    """不存在的视频 → 404。"""
    r = client.post("/api/videos/999999/toggle-to-learn").get_json()
    assert r["code"] == 404


def test_to_dict_learn_fields(client):
    """to_dict 恒输出 to_learn/learn_state（两态）。"""
    with _Ctx():
        on = _mk_video("7500000000000096102", title="待学透出", to_learn=True, learn_state="queued")
        off = _mk_video("7500000000000096103", title="未学透出")
        d_on = db.session.get(VideoCard, on).to_dict()
        d_off = db.session.get(VideoCard, off).to_dict()
        assert d_on["to_learn"] is True and d_on["learn_state"] == "queued"
        assert d_off["to_learn"] is False and d_off["learn_state"] == "none"
        _cleanup(on)
        _cleanup(off)


# ---- 2. 学习状态机 ----


def test_learn_state_machine(client):
    """状态机：none→queued→learning→done；移出/重进语义正确。"""
    from app.services import study_service

    with _Ctx():
        vid = _mk_video("7500000000000096104", title="状态机")
    try:
        with _Ctx():
            assert db.session.get(VideoCard, vid).learn_state == "none"
            study_service.toggle_to_learn(db.session.get(VideoCard, vid))
            assert db.session.get(VideoCard, vid).learn_state == "queued"
            study_service.mark_learning(vid)  # 进老师界面
            v = db.session.get(VideoCard, vid)
            assert v.learn_state == "learning" and v.to_learn is True
            study_service.mark_done(vid)  # 完毕+答题完成
            v = db.session.get(VideoCard, vid)
            assert v.learn_state == "done" and v.to_learn is False
            # 已学完再加入 = 重新学（回 queued）
            study_service.toggle_to_learn(db.session.get(VideoCard, vid))
            assert db.session.get(VideoCard, vid).learn_state == "queued"
            # queued 时移出 → 回 none（不留 learning 残影）
            study_service.toggle_to_learn(db.session.get(VideoCard, vid))
            v = db.session.get(VideoCard, vid)
            assert v.to_learn is False and v.learn_state == "none"
    finally:
        with _Ctx():
            _cleanup(vid)


def test_learn_queue_api(client):
    """待学习清单 API：to_learn=True 入列（含 card_count），已学完出列。"""
    from app.services import study_service

    with _Ctx():
        v1 = _mk_video("7500000000000096105", title="清单甲")
        v2 = _mk_video("7500000000000096106", title="清单乙")
        for vid in (v1, v2):
            study_service.toggle_to_learn(db.session.get(VideoCard, vid))
    try:
        r = client.get("/api/study/learn/queue").get_json()
        assert r["code"] == 0
        titles = [x["title"] for x in r["data"]]
        assert "清单甲" in titles and "清单乙" in titles
        assert all("card_count" in x for x in r["data"])
        with _Ctx():
            study_service.mark_done(v1)
        r2 = client.get("/api/study/learn/queue").get_json()
        titles2 = [x["title"] for x in r2["data"]]
        assert "清单甲" not in titles2 and "清单乙" in titles2
    finally:
        with _Ctx():
            _cleanup(v1)
            _cleanup(v2)


# ---- 3. 复习老师：开场讲解 / 提示词 / 对话 ----


def test_teacher_opening_mock_llm(client, monkeypatch):
    """老师开场讲解（mock LLM）：建会话 + 结构化讲解落消息 + 状态→learning。"""
    _mock_llm(monkeypatch, "## 学习框架\n装饰器模块。\n## 分模块讲解\n……")
    with _Ctx():
        vid = _mk_video("7500000000000096107", title="开场讲解")
    try:
        r = client.post("/api/study/learn/start",
                        json={"video_id": vid, "difficulty": "intermediate"}).get_json()
        assert r["code"] == 0, r
        assert "## 学习框架" in r["data"]["opening"]
        assert r["data"]["stage"] == "lecturing"
        sid = r["data"]["session_id"]
        # 消息持久化：opening 消息落库
        rs = client.get(f"/api/study/learn/session/{sid}").get_json()
        kinds = [m["kind"] for m in rs["data"]["messages"]]
        assert "opening" in kinds
        assert rs["data"]["difficulty"] == "intermediate"
        # 状态机 → learning
        with _Ctx():
            assert db.session.get(VideoCard, vid).learn_state == "learning"
    finally:
        with _Ctx():
            _cleanup(vid)


def test_teacher_prompt_socratic_rules(client):
    """苏格拉底提示词关键规则断言（v2 自适应教学契约：人设/职责/四规则/自适应流程）。

    v1.6.0 起难度三档不再硬编码在模板里（改由 {{difficulty}} 变量注入，
    档位映射在 study_chat.DIFFICULTIES）——本测试同步 v2 契约。
    """
    prompt_path = Path(__file__).resolve().parents[1] / "app" / "prompts" / "study_teacher.md"
    text = prompt_path.read_text(encoding="utf-8")
    # 人设与职责
    for kw in ("系统学习", "学习框架", "专业解答", "出题考察"):
        assert kw in text, f"提示词缺少职责关键词：{kw}"
    # 苏格拉底规则块
    for kw in ("不直给答案", "脚手架", "元认知", "你会怎么验证这个"):
        assert kw in text, f"提示词缺少苏格拉底规则：{kw}"
    # v2 自适应教学流程（首次入门带学→讲完必问反馈→按反馈拓展→出题仅学生要求）
    for kw in ("version: 2", "自适应教学流程", "不自动出题"):
        assert kw in text, f"提示词缺少 v2 自适应教学规则：{kw}"
    # 注入变量齐备（difficulty 变量承担三档难度注入）
    for kw in ("{{video_meta}}", "{{materials}}", "{{learner_profile}}", "{{difficulty}}"):
        assert kw in text, f"提示词缺少注入变量：{kw}"
    # 三档映射仍在服务层（start_session 的难度参数合法值）
    from app.services import study_chat as _sc

    assert set(_sc.DIFFICULTIES) == {"beginner", "intermediate", "advanced"}
    # 渲染后系统提示含材料与难度
    with _Ctx():
        vid = _mk_video("7500000000000096108", title="提示词渲染")
    try:
        from app.services import study_chat

        with _Ctx():
            from app.extensions import db as _db

            video = _db.session.get(VideoCard, vid)
            sp = study_chat.build_system_prompt(video, "advanced")
        assert "Python 的装饰器" in sp  # 字幕材料已注入
        assert "深度" in sp  # 档位已注入
    finally:
        with _Ctx():
            _cleanup(vid)


def test_chat_and_no_llm_degrade(client, monkeypatch):
    """多轮答疑（mock LLM）+ 未配置 LLM 时降级提示不阻断。"""
    with _Ctx():
        vid = _mk_video("7500000000000096109", title="答疑降级")
    try:
        # 未配置 LLM：开场降级提示，不崩
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        assert r0["code"] == 0
        assert "未配置大模型" in r0["data"]["opening"]
        sid = r0["data"]["session_id"]
        r1 = client.post("/api/study/learn/chat",
                         json={"session_id": sid, "message": "装饰器是什么？"}).get_json()
        assert r1["code"] == 0 and "未配置大模型" in r1["data"]["answer"]
        # mock LLM 后多轮答疑
        _mock_llm(monkeypatch, "装饰器是给函数穿外衣的语法糖。你先想想它和闭包的关系？")
        r2 = client.post("/api/study/learn/chat",
                         json={"session_id": sid, "message": "再讲讲闭包"}).get_json()
        assert r2["code"] == 0 and "闭包" in r2["data"]["answer"]
    finally:
        with _Ctx():
            _cleanup(vid)


# ---- 4. 完毕→出题→判分 全流程 ----


def test_finish_then_quiz_flow(client):
    """「已学习完毕」→ 老师问是否出题 → 出题（答案不外泄）→ stage=quizzing。"""
    with _Ctx():
        vid = _mk_video("7500000000000096110", title="完毕出题")
    try:
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        sid = r0["data"]["session_id"]
        r1 = client.post("/api/study/learn/finish", json={"session_id": sid}).get_json()
        assert r1["code"] == 0 and r1["data"]["stage"] == "quiz_pending"
        assert "出几道题" in r1["data"]["ask_quiz"]
        rq = client.post("/api/study/learn/quiz",
                         json={"session_id": sid, "count": 3}).get_json()
        assert rq["code"] == 0, rq
        assert rq["data"]["stage"] == "quizzing"
        assert rq["data"]["count"] >= 1
        # 题目对外不带答案（判分依据只存服务端 quiz_json）
        for q in rq["data"]["questions"]:
            assert "back" not in q and "answer_index" not in q
        with _Ctx():
            sess = StudyChatSession.query.filter_by(session_id=sid).first()
            assert sess.stage == "quizzing"
            stored = json.loads(sess.quiz_json or "[]")
            assert stored and all("back" in s for s in stored)  # 服务端留判分依据
    finally:
        with _Ctx():
            _cleanup(vid)


def test_audit_rejects_no_evidence(client):
    """audit 质量门：无引用题/幻觉引用拒收、原文引用放行、重复题过滤。"""
    from app.services import study_service

    texts = {1: "Python 的装饰器是闭包的一种应用"}
    good_ev = [{"chunk_id": 1, "quote": "装饰器是闭包的一种应用"}]
    items = [
        {"card_type": "cloze", "front": "无引用题", "back": "x", "evidence": []},
        {"card_type": "cloze", "front": "幻觉引用题", "back": "x",
         "evidence": [{"chunk_id": 1, "quote": "量子力学测不准原理"}]},
        {"card_type": "cloze", "front": "原文引用题", "back": "x", "evidence": good_ev},
        {"card_type": "cloze", "front": "原文引用题", "back": "y", "evidence": good_ev},
    ]
    accepted, stats = study_service.audit_quiz(items, texts)
    assert stats["rejected_no_evidence"] == 1
    assert stats["rejected_bad_quote"] == 1
    assert stats["rejected_dup"] == 1
    assert len(accepted) == 1 and accepted[0]["front"] == "原文引用题"
    assert stats["coverage"] == pytest.approx(0.25)


def test_grade_mcq_cloze_short(client):
    """答题判分：MCQ 对 answer_index；填空归一包含；简答 bigram 覆盖率。"""
    from app.services import study_service

    cards = [
        {"id": 1, "card_type": "mcq", "front": "单选题", "back": "B",
         "options": ["甲", "乙"], "answer_index": 1, "evidence": []},
        {"id": 2, "card_type": "cloze", "front": "填空题", "back": "装饰器",
         "options": [], "answer_index": None, "evidence": []},
        {"id": 3, "card_type": "short", "front": "简答题", "back": "装饰器是闭包的应用",
         "options": [], "answer_index": None, "evidence": []},
    ]
    answers = [
        {"card_id": 1, "answer": 1},           # MCQ 对
        {"card_id": 2, "answer": "装饰器 "},    # 填空归一后对
        {"card_id": 3, "answer": "装饰器其实是闭包的一种应用方式"},  # 简答覆盖足够
    ]
    g = study_service.grade_answers(cards, answers)
    assert g["correct"] == 3 and g["wrong"] == 0 and g["score_text"] == "3/3"
    # 错一轮：MCQ 选错 / 填空错 / 简答空白
    g2 = study_service.grade_answers(cards, [
        {"card_id": 1, "answer": 0}, {"card_id": 2, "answer": "闭包"}, {"card_id": 3, "answer": ""}])
    assert g2["correct"] == 0 and len(g2["wrong_items"]) == 3
    assert g2["wrong_items"][0]["user_answer"] == "0"


def test_submit_marks_done_and_wrong_book(client, tmp_path):
    """提交答卷：判分 + 错题入 _wrong.md + learner.md 回写 + 学完标记。"""
    with _Ctx():
        vid = _mk_video("7500000000000096111", title="错题沉淀")
    try:
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        sid = r0["data"]["session_id"]
        client.post("/api/study/learn/finish", json={"session_id": sid})
        rq = client.post("/api/study/learn/quiz", json={"session_id": sid, "count": 2}).get_json()
        questions = rq["data"]["questions"]
        # 全部故意答错（MCQ 选错下标/填空乱写）
        answers = []
        for q in questions:
            if q["card_type"] == "mcq":
                answers.append({"card_id": q["id"], "answer": 99})
            else:
                answers.append({"card_id": q["id"], "answer": "完全不相关的回答"})
        rs = client.post("/api/study/learn/submit",
                         json={"session_id": sid, "answers": answers}).get_json()
        assert rs["code"] == 0, rs
        assert rs["data"]["learn_state"] == "done"
        g = rs["data"]["grade"]
        assert g["wrong"] == g["total"] >= 1
        # 学完标记：done + 移出待学习清单
        with _Ctx():
            v = db.session.get(VideoCard, vid)
            assert v.learn_state == "done" and v.to_learn is False
        # 错题本 + 学情档案已写（测试库 DATA_DIR 下的 library/learning/）
        from app.config import DATA_DIR

        wrong_f = DATA_DIR / "library" / "learning" / "_wrong.md"
        learner_f = DATA_DIR / "library" / "learning" / "learner.md"
        assert wrong_f.exists() and "错题" in wrong_f.read_text(encoding="utf-8")
        assert learner_f.exists()
        ltext = learner_f.read_text(encoding="utf-8")
        assert "累计学完" in ltext and "错题率" in ltext
    finally:
        with _Ctx():
            _cleanup(vid)


def test_complete_without_quiz(client):
    """不出题直接完成：stage=finished + 学完标记 + 学情回写。"""
    with _Ctx():
        vid = _mk_video("7500000000000096112", title="不出题完成")
    try:
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        sid = r0["data"]["session_id"]
        client.post("/api/study/learn/finish", json={"session_id": sid})
        rc = client.post("/api/study/learn/complete", json={"session_id": sid}).get_json()
        assert rc["code"] == 0 and rc["data"]["stage"] == "finished"
        with _Ctx():
            v = db.session.get(VideoCard, vid)
            assert v.learn_state == "done" and v.to_learn is False
        # 结束后提问被拒
        r2 = client.post("/api/study/learn/chat",
                         json={"session_id": sid, "message": "还能问吗"}).get_json()
        assert r2["code"] != 0
    finally:
        with _Ctx():
            _cleanup(vid)


# ---- 5. learning/ 文件沉淀（tmp out_dir 隔离） ----


def test_wrong_md_append_format(client, tmp_path):
    """错题本追加式格式：题目/你的答案/正确答案/来源时间点。"""
    from app.services import library_learning

    with _Ctx():
        vid = _mk_video("7500000000000096113", title="错题格式")
        video = db.session.get(VideoCard, vid)
        item = {"front": "装饰器是什么的应用？", "user_answer": "不知道",
                "correct_answer": "闭包", "start_ms": 65000, "video_id": vid}
        assert library_learning.append_wrong(video, item, out_dir=tmp_path) is True
        # 追加式：两次写都保留
        library_learning.append_wrong(video, {**item, "front": "第二题"}, out_dir=tmp_path)
        text = (tmp_path / "learning" / "_wrong.md").read_text(encoding="utf-8")
        assert text.count("## 错题") == 2
        assert "装饰器是什么的应用？" in text and "你的答案：不知道" in text
        assert "正确答案：闭包" in text and "01:05" in text  # 来源时间点
        _cleanup(vid)


def test_learner_md_roundtrip(client, tmp_path):
    """learner.md 回写：累计/错题率/薄弱概念 + 学情摘要可注入。"""
    from app.services import library_learning

    with _Ctx():
        vid = _mk_video("7500000000000096114", title="学情档案")
        video = db.session.get(VideoCard, vid)
        ok1 = library_learning.update_learner(video, {
            "quiz_total": 3, "quiz_wrong": 1, "weak_concepts": ["装饰器", "闭包"],
            "finished": True, "score_text": "2/3"}, out_dir=tmp_path)
        assert ok1 is True
        library_learning.update_learner(video, {
            "quiz_total": 2, "quiz_wrong": 0, "weak_concepts": ["装饰器"],
            "finished": True, "score_text": "2/2"}, out_dir=tmp_path)
        text = (tmp_path / "learning" / "learner.md").read_text(encoding="utf-8")
        assert "累计学完：2 篇" in text
        assert "5 题 / 错 1 题" in text
        assert "装饰器" in text and "闭包" in text
        # 下次注入：摘要非空且含错题率
        summary = library_learning.learner_summary(out_dir=tmp_path)
        assert "错题率" in summary
        _cleanup(vid)


def test_queue_snapshot(client, tmp_path):
    """待学习清单快照 _queue.md。"""
    from app.services import library_learning

    with _Ctx():
        v1 = _mk_video("7500000000000096115", title="快照甲")
        v2 = _mk_video("7500000000000096116", title="快照乙", learn_state="learning")
        assert library_learning.refresh_queue(
            [db.session.get(VideoCard, v1), db.session.get(VideoCard, v2)],
            out_dir=tmp_path) is True
        text = (tmp_path / "learning" / "_queue.md").read_text(encoding="utf-8")
        assert "快照甲" in text and "快照乙" in text
        assert "待学习" in text and "学习中" in text
        _cleanup(v1)
        _cleanup(v2)


# ---- 6. 设置接线：生成学习卡 API / 预算拦截 / auto_generate ----


def test_generate_cards_button_api(client):
    """「生成学习卡」按钮 API：POST /study/generate 出卡 + 幂等缓存。"""
    with _Ctx():
        vid = _mk_video("7500000000000096117", title="生成卡按钮")
    try:
        r = client.post("/api/study/generate", json={"video_id": vid}).get_json()
        assert r["code"] == 0 and r["data"]["card_count"] >= 1, r
        # 再点一次（内容未变）→ 缓存跳过
        r2 = client.post("/api/study/generate", json={"video_id": vid}).get_json()
        assert r2["code"] == 0 and r2["data"].get("cached") is True
    finally:
        with _Ctx():
            _cleanup(vid)


def test_daily_token_budget_blocks(client):
    """study_daily_token_budget 预算校验：今日用量超预算 → 拦截出题。"""
    from datetime import datetime

    from app.services import study_service

    with _Ctx():
        vid = _mk_video("7500000000000096118", title="预算拦截")
        # 造今日已耗 token 记录（3+4=7 ≥ 预算 5）
        gen = StudyGeneration(user_id=1, video_id=vid, source_hash="budget-test",
                              prompt_version="v1", model="", status="done",
                              prompt_tokens=3, completion_tokens=4,
                              created_at=datetime.now())
        db.session.add(gen)
        db.session.commit()
    try:
        client.put("/api/settings", json={"study_daily_token_budget": "5"})
        with _Ctx():
            r = study_service.generate_for_video(vid)
        assert r["ok"] is False and "预算" in r["msg"]
        # 调高预算 → 放行
        client.put("/api/settings", json={"study_daily_token_budget": "100000"})
        with _Ctx():
            r2 = study_service.generate_for_video(vid)
        assert r2["ok"] is True, r2
    finally:
        with _Ctx():
            _cleanup(vid)


def test_auto_generate_toggle(client, monkeypatch):
    """study_auto_generate 接线：开= set_kb included 后自动生成；关=不动。"""
    from app.services import embedding_service, study_service, video_service

    calls: list[int] = []
    monkeypatch.setattr(study_service, "generate_for_video",
                        lambda vid, uid=1, **kw: calls.append(vid) or {"ok": True, "card_count": 1})
    monkeypatch.setattr(embedding_service, "index_video", lambda v: v)
    with _Ctx():
        vid_off = _mk_video("7500000000000096119", title="自动出题关", kb_status="excluded")
        vid_on = _mk_video("7500000000000096120", title="自动出题开", kb_status="excluded")
    try:
        # 默认关：set-kb included 不触发
        client.put("/api/settings", json={"study_auto_generate": "0"})
        r1 = client.post(f"/api/videos/{vid_off}/set-kb",
                         json={"kb_status": "included"}).get_json()
        assert r1["code"] == 0
        assert calls == []
        # 打开开关：set-kb included 触发自动生成（含 auto_generate 判断）
        client.put("/api/settings", json={"study_auto_generate": "1"})
        r2 = client.post(f"/api/videos/{vid_on}/set-kb",
                         json={"kb_status": "included"}).get_json()
        assert r2["code"] == 0
        assert calls == [vid_on]
    finally:
        with _Ctx():
            _cleanup(vid_off)
            _cleanup(vid_on)


# ---- 7. 反哺知识页 ----


def test_learning_note_backfeed(client, monkeypatch):
    """一键反哺知识页：讲解要点+错题 → WikiPage（无 LLM 降级拼接也落档）。"""
    with _Ctx():
        from app.models import Folder

        f = Folder(user_id=1, name="学习笔记分类", path="技术/学习笔记",
                   level=1, view_scope="real")
        db.session.add(f)
        db.session.commit()
        vid = _mk_video("7500000000000096121", title="反哺知识页",
                        folder_id=f.id, folder_status="confirmed")
        fid = f.id
    try:
        r0 = client.post("/api/study/learn/start", json={"video_id": vid}).get_json()
        sid = r0["data"]["session_id"]
        client.post("/api/study/learn/chat",
                    json={"session_id": sid, "message": "讲讲装饰器"})
        rn = client.post("/api/study/learn/note", json={"session_id": sid}).get_json()
        assert rn["code"] == 0, rn
        assert rn["data"]["archived_md"] or rn["data"]["content_md"]
        with _Ctx():
            from app.models import WikiPage

            wiki = WikiPage.query.filter_by(folder_id=fid).first()
            assert wiki is not None
            assert "学习总结" in (wiki.archived_md or "")
        # 无分类视频 → 明确报错
        with _Ctx():
            vid2 = _mk_video("7500000000000096122", title="无分类反哺")
        r2 = client.post("/api/study/learn/start", json={"video_id": vid2}).get_json()
        rn2 = client.post("/api/study/learn/note",
                          json={"session_id": r2["data"]["session_id"]}).get_json()
        assert rn2["code"] != 0 and "分类" in rn2["msg"]
        with _Ctx():
            _cleanup(vid2)
    finally:
        with _Ctx():
            _cleanup(vid)
            from app.models import Folder

            f = db.session.get(Folder, fid)
            if f is not None:
                db.session.delete(f)
                db.session.commit()
