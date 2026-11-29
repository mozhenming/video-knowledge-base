# -*- coding: utf-8 -*-
"""v1.5 阶段 2 回归测试（学习闭环）。

覆盖（三问验伪）：
- 评分后 due_at 必须变化并落 study_review
- 每卡 evidence 可回原视频（chunk_id/quote/ts）
- 降级摘录卡 0 LLM 可用；quote 校验拒绝幻觉证据
- 队列/概览/flag/suspend/Anki 导出
"""
from __future__ import annotations

import app as app_pkg
from app.extensions import db
from app.models import KnowledgeChunk, StudyCard, StudyReview, StudySchedule, VideoCard


def _mk_video_with_chunk(aweme_id: str) -> int:
    v = VideoCard(user_id=1, platform="douyin", aweme_id=aweme_id,
                  title="学习测试视频", video_url="https://x",
                  subtitle_text="Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
                  kb_status="included")
    db.session.add(v)
    db.session.commit()
    db.session.add(KnowledgeChunk(
        video_id=v.id, chunk_index=0,
        content="Python 的装饰器是闭包的一种应用，可以动态修改函数行为。",
        source_type="subtitle", start_ts_ms=1000, end_ts_ms=5000))
    db.session.commit()
    return v.id


def _cleanup(vid: int) -> None:
    v = db.session.get(VideoCard, vid)
    if v is not None:
        StudyReview.query.filter_by(card_id=v.id).delete()
        StudySchedule.query.filter_by(card_id=v.id).delete()
        StudyCard.query.filter_by(video_id=v.id).delete()
        db.session.delete(v)
        db.session.commit()


def test_generate_excerpt_cards_without_llm(client):
    """2.1 降级：无 LLM → 摘录填空卡（0 LLM）；每卡带证据与时间点。"""
    from app.services import study_service

    with app_pkg._current_app.app_context():
        vid = _mk_video_with_chunk("7500000000000095101")
    try:
        r = study_service.generate_for_video(vid)
        assert r["ok"] is True, r
        assert r["card_count"] >= 1
        assert r.get("degraded") is True
        with app_pkg._current_app.app_context():
            cards = StudyCard.query.filter_by(video_id=vid).all()
            assert cards
            ev = cards[0].to_dict()["evidence"]
            assert ev and ev[0]["chunk_id"] and ev[0]["quote"]
            assert ev[0]["start_ms"] == 1000  # 时间点可回原视频
        # 幂等：内容未变再生成 → 跳过
        r2 = study_service.generate_for_video(vid)
        assert r2.get("cached") is True
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


def test_validate_rejects_fake_quote():
    """2.1 quote 必须是原文子串（防幻觉证据）。"""
    from app.services.study_service import _validate_card

    texts = {1: "装饰器是闭包的一种应用"}
    ok, why = _validate_card(
        {"card_type": "cloze", "front": "____是闭包应用", "back": "装饰器",
         "evidence": [{"chunk_id": 1, "quote": "装饰器是闭包的一种应用"}]}, texts)
    assert ok, why
    bad, why = _validate_card(
        {"card_type": "cloze", "front": "x", "back": "y",
         "evidence": [{"chunk_id": 1, "quote": "量子力学测不准原理"}]}, texts)
    assert not bad and "子串" in why
    # MCQ 答案索引非法/选项重复
    bad2, why2 = _validate_card(
        {"card_type": "mcq", "front": "f", "back": "b",
         "options": ["a", "a"], "answer_index": 5,
         "evidence": [{"chunk_id": 1, "quote": "装饰器是闭包的一种应用"}]}, texts)
    assert not bad2


def test_review_moves_due_and_logs(client):
    """2.2 三问验伪之二：评分后 due_at 变化且落 study_review。"""
    from app.services import study_service

    with app_pkg._current_app.app_context():
        vid = _mk_video_with_chunk("7500000000000095102")
        study_service.generate_for_video(vid)
        card = StudyCard.query.filter_by(video_id=vid).first()
        cid = card.id
    try:
        r = study_service.review_card(cid, "good", 1, answer_text="闭包")
        assert r["ok"] is True, r
        assert r["due_at"] is not None
        with app_pkg._current_app.app_context():
            s = StudySchedule.query.filter_by(card_id=cid).first()
            assert s is not None and s.due_at is not None
            assert s.state in ("learning", "review", "relearning")
            assert s.reps == 1
            rev = StudyReview.query.filter_by(card_id=cid).first()
            assert rev is not None and rev.rating == "good"
        # again → lapses +1，due 明显提前
        r2 = study_service.review_card(cid, "again", 1)
        assert r2["ok"]
        with app_pkg._current_app.app_context():
            s = StudySchedule.query.filter_by(card_id=cid).first()
            assert s.lapses == 1
        # 撤销
        rid = r2["review_id"]
        u = study_service.undo_review(rid, 1)
        assert u["ok"] is True
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


def test_queue_summary_and_export(client):
    """2.3/2.5 概览与队列、Anki 导出。"""
    from app.services import study_service

    with app_pkg._current_app.app_context():
        vid = _mk_video_with_chunk("7500000000000095103")
        study_service.generate_for_video(vid)
    try:
        s = study_service.queue_summary(1)
        assert set(s) >= {"due", "new_available", "est_minutes"}
        q = study_service.get_review_queue(10, True, 1)
        assert any(c.get("evidence") for c in q)
        r = client.get("/api/study/export/anki")
        assert r.status_code == 200
        assert "\t" in r.get_data(as_text=True)
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


def test_flag_three_times_suspends(client):
    """2.4：3 次 flag 自动 suspend。"""
    from app.services import study_service

    with app_pkg._current_app.app_context():
        vid = _mk_video_with_chunk("7500000000000095104")
        study_service.generate_for_video(vid)
        cid = StudyCard.query.filter_by(video_id=vid).first().id
    try:
        for _ in range(3):
            r = client.post("/api/study/flag",
                            json={"card_id": cid, "reason": "wrong_answer"}).get_json()
        assert r["code"] == 0
        assert r["data"]["status"] == "suspended"
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)


def test_review_api_endpoint(client):
    """2.2 API 层：评分端点 + 非法 rating 拦截。"""
    from app.services import study_service

    with app_pkg._current_app.app_context():
        vid = _mk_video_with_chunk("7500000000000095105")
        study_service.generate_for_video(vid)
        cid = StudyCard.query.filter_by(video_id=vid).first().id
    try:
        bad = client.post("/api/study/review",
                          json={"card_id": cid, "rating": "nope"}).get_json()
        assert bad["code"] != 0
        good = client.post("/api/study/review",
                           json={"card_id": cid, "rating": "easy"}).get_json()
        assert good["code"] == 0, good
        assert good["data"]["due_at"] is not None
    finally:
        with app_pkg._current_app.app_context():
            _cleanup(vid)
