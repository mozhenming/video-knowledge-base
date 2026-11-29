# -*- coding: utf-8 -*-
"""U1 重练与判分幂等回归（20261111）。

固化两类隐藏 bug：
- retry-wrong 假成功：原实现给 StudyCard 赋幽灵字段 due_at/suspended（模型无此列，
  不落库），接口报成功实际零效果——断言 StudySchedule.due_at 真的变化。
- 判分失败仍占幂等位：原实现 submit_answers 失败后 _GRADED_SESSIONS 不回滚，
  用户重试被 409 拒绝——断言失败后可原会话重试。

另覆盖：错题口径含判分答错卡（is_correct=0，docstring 承诺原实现缺失）、
card_id 归属校验 404（与 /flag 口径一致）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import app as app_pkg
from app.extensions import db
from app.models import StudyCard, StudyReview, StudySchedule, VideoCard


def _mk_card(flagged: bool, wrong_review: bool, user_id: int = 1):
    """造卡 + 调度行（due 设到过去便于断言变化）；可选拖 flag / 答错记录。"""
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin",
                      aweme_id="750" + uuid.uuid4().hex[:13],
                      title="重练测试", video_url="https://x")
        db.session.add(v)
        db.session.commit()
        c = StudyCard(user_id=user_id, video_id=v.id, front="Q", back="A",
                      flags_json='[{"reason":"wrong"}]' if flagged else "[]")
        db.session.add(c)
        db.session.commit()
        s = StudySchedule(card_id=c.id, user_id=user_id,
                          due_at=datetime.now() - timedelta(days=2))
        db.session.add(s)
        if wrong_review:
            r = StudyReview(card_id=c.id, user_id=user_id, rating="again",
                            is_correct=0)
            db.session.add(r)
        db.session.commit()
        return v.id, c.id, s.id


def _cleanup(vid, cid):
    with app_pkg._current_app.app_context():
        StudyReview.query.filter_by(card_id=cid).delete()
        StudySchedule.query.filter_by(card_id=cid).delete()
        c = db.session.get(StudyCard, cid)
        if c is not None:
            db.session.delete(c)
        v = db.session.get(VideoCard, vid)
        if v is not None:
            db.session.delete(v)
        db.session.commit()


def _now_utc():
    from datetime import UTC

    return datetime.now(UTC).replace(tzinfo=None)


def test_retry_wrong_persists_schedule(client):
    """假成功回归：重练必须真正写 StudySchedule.due_at（原幽灵字段零效果）。"""
    vid, cid, sid = _mk_card(flagged=True, wrong_review=False)
    try:
        r = client.post("/api/study/retry-wrong").get_json()
        assert r["code"] == 0 and r["data"]["requeued"] >= 1
        with app_pkg._current_app.app_context():
            s = db.session.get(StudySchedule, sid)
            # due_at 已从 2 天前推进到「1 小时内」（naive UTC 口径）——证明真落库了
            assert s.due_at is not None
            assert _now_utc() - s.due_at < timedelta(hours=1)
    finally:
        _cleanup(vid, cid)


def test_retry_wrong_includes_wrong_review_cards(client):
    """错题口径补全：无 flag 但判分答错（is_correct=0）的卡也进重练队列。"""
    vid, cid, sid = _mk_card(flagged=False, wrong_review=True)
    try:
        r = client.post("/api/study/retry-wrong", json={"card_id": cid}).get_json()
        assert r["code"] == 0 and r["data"]["requeued"] == 1
        with app_pkg._current_app.app_context():
            s = db.session.get(StudySchedule, sid)
            assert _now_utc() - s.due_at < timedelta(hours=1)
    finally:
        _cleanup(vid, cid)


def test_retry_wrong_unsuspends(client):
    """重练顺带解除挂起（原实现 c.suspended 幽灵字段，status 从未恢复）。"""
    vid, cid, sid = _mk_card(flagged=True, wrong_review=False)
    with app_pkg._current_app.app_context():
        db.session.get(StudyCard, cid).status = "suspended"
        db.session.commit()
    try:
        r = client.post("/api/study/retry-wrong", json={"card_id": cid}).get_json()
        assert r["code"] == 0
        with app_pkg._current_app.app_context():
            assert db.session.get(StudyCard, cid).status == "active"
    finally:
        _cleanup(vid, cid)


def test_retry_wrong_ownership_404(client):
    """card_id 归属校验（与 /flag 口径一致）：他人资源 404。"""
    vid, cid, sid = _mk_card(flagged=True, wrong_review=False, user_id=2)
    try:
        r = client.post("/api/study/retry-wrong", json={"card_id": cid}).get_json()
        assert r["code"] == 404  # 项目契约：HTTP 恒 200 + body.code 区分
    finally:
        _cleanup(vid, cid)


def test_learn_start_auto_downgrades(client):
    """U8 学情调档回归（20261111）：错题率 ≥50% 自动降一档。
    原 c.lapse_count 幽灵字段（lapses 在 StudySchedule 上）必抛 AttributeError
    被 except 静默吞——调档从未生效。"""
    from app.models import StudyChatSession

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="douyin",
                      aweme_id="750" + uuid.uuid4().hex[:13],
                      title="调档测试", video_url="https://x")
        db.session.add(v)
        db.session.commit()
        vid = v.id
        cids = []
        for flagged in (True, False):  # 两卡一错：错题率 50% 达阈值
            c = StudyCard(user_id=1, video_id=vid, front="Q", back="A",
                          flags_json='[{"reason":"wrong"}]' if flagged else "[]")
            db.session.add(c)
            db.session.commit()
            db.session.add(StudySchedule(card_id=c.id, user_id=1,
                                         due_at=datetime.now()))
            db.session.commit()
            cids.append(c.id)
    try:
        r = client.post("/api/study/learn/start",
                        json={"video_id": vid, "difficulty": "intermediate"}).get_json()
        assert r["code"] == 0
        with app_pkg._current_app.app_context():
            sess = (StudyChatSession.query.filter_by(video_id=vid)
                    .order_by(StudyChatSession.id.desc()).first())
            assert sess is not None
            assert sess.difficulty == "beginner"  # intermediate → 降一档
    finally:
        with app_pkg._current_app.app_context():
            StudyChatSession.query.filter_by(video_id=vid).delete()
            for cid in cids:
                StudyReview.query.filter_by(card_id=cid).delete()
                StudySchedule.query.filter_by(card_id=cid).delete()
                c = db.session.get(StudyCard, cid)
                if c is not None:
                    db.session.delete(c)
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


def test_learn_submit_failure_allows_retry(client, monkeypatch):
    """判分失败必须回滚幂等位：失败后原会话可重试（原 bug 重试被 409 拒绝）。"""
    from app.services import study_chat

    sid = "retry-sid-" + uuid.uuid4().hex[:8]
    monkeypatch.setattr(study_chat, "submit_answers",
                        lambda *a, **k: {"ok": False, "msg": "LLM 挂了"})
    r1 = client.post("/api/study/learn/submit",
                     json={"session_id": sid, "answers": []}).get_json()
    assert r1["code"] == 1002  # 第一次失败
    # 重试：不得被 409 拦（幂等位已回滚）
    r2 = client.post("/api/study/learn/submit",
                     json={"session_id": sid, "answers": []}).get_json()
    assert r2["code"] != 409
    assert r2["code"] == 1002
    # 成功后仍应拦截重复提交（幂等语义保留）
    monkeypatch.setattr(study_chat, "submit_answers",
                        lambda *a, **k: {"ok": True, "msg": "已判分"})
    r3 = client.post("/api/study/learn/submit",
                     json={"session_id": sid, "answers": []}).get_json()
    assert r3["code"] == 0
    r4 = client.post("/api/study/learn/submit",
                     json={"session_id": sid, "answers": []}).get_json()
    assert r4["code"] == 409
