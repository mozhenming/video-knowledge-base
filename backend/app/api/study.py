# -*- coding: utf-8 -*-
"""学习闭环 API（v1.5 阶段 2）。

职责：今日学习概览、复习队列、评分/撤销、出题任务、flag/挂起、Anki 导出。
原则：评分必落 study_review 且 due_at 变化；每卡证据可回原视频时间点。
"""
from __future__ import annotations

import logging
import threading

from flask import Blueprint, request
from flask_login import current_user

from app.models import StudyCard
from app.extensions import db
from app.services import study_service
from app.api.common import int_param, strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("study", __name__)

# P2-8（20261111）：进程级判分幂等（并发双标签提交防 FSRS 双跳）
_GRADED_SESSIONS: set[str] = set()
_GRADED_LOCK = threading.Lock()
logger = logging.getLogger(__name__)


@bp.get("/summary")
def summary():
    """今日学习概览（due/新卡限额/预计分钟）。"""
    return ok(study_service.queue_summary(current_user.id))


@bp.get("/queue")
def queue():
    """复习队列（到期优先，其次新卡）。"""
    try:
        limit = min(50, max(1, int(request.args.get("limit", 20))))
    except ValueError:
        limit = 20
    include_new = request.args.get("include_new", "1") != "0"
    return ok(study_service.get_review_queue(limit, include_new, current_user.id))


@bp.post("/review")
def review():
    """评分一张卡。body {"card_id", "rating": again|hard|good|easy,
    "answer_text"?, "is_correct"?}"""
    payload = strict_json_payload()
    card_id = payload.get("card_id")
    if not card_id:
        return fail("缺少 card_id", code=400)
    result = study_service.review_card(
        int_param(card_id), payload.get("rating", ""), current_user.id,
        answer_text=payload.get("answer_text", ""),
        is_correct=payload.get("is_correct"),
    )
    if not result.get("ok"):
        return fail(result.get("msg", "评分失败"), code=1002)
    return ok(result, msg=result.get("msg", ""))


@bp.post("/undo")
def undo():
    """撤销上一评。body {"review_id"}"""
    payload = strict_json_payload()
    rid = payload.get("review_id")
    if not rid:
        return fail("缺少 review_id", code=400)
    result = study_service.undo_review(int_param(rid), current_user.id)
    if not result.get("ok"):
        return fail(result.get("msg", "撤销失败"), code=1002)
    return ok(result, msg=result.get("msg", ""))


@bp.post("/generate")
def generate():
    """为视频生成学习卡。body {"video_id"}（幂等 + 成本约束见服务层）。"""
    payload = strict_json_payload()
    vid = payload.get("video_id")
    if not vid:
        return fail("缺少 video_id", code=400)
    result = study_service.generate_for_video(int_param(vid), current_user.id)
    if not result.get("ok"):
        return fail(result.get("msg", "生成失败"), code=1002)
    return ok(result, msg=result.get("msg", ""))


@bp.post("/retry-wrong")
def retry_wrong():
    """U1（P1-8）：错题重练——把错题卡移回今日队列（due=现在）。

    错题口径：flag 过的卡（flags_json 非空）或判分答错的卡（is_correct=0）。
    body 可选 {"card_id"}：只重练一张（须属当前用户，否则 404）；缺省重练全部错题卡。

    20261111 修复（假成功 bug）：原实现给 StudyCard 赋幽灵字段 due_at/suspended——
    模型无此列，赋值不落库，接口报成功实际零效果。改为写 StudySchedule.due_at
    （naive UTC 口径，与 study_service._naive_utc 一致）+ status 解除挂起；
    同时补「判分答错」口径（原 docstring 承诺但实现只查 flags）与 card_id 归属校验。
    """
    from datetime import UTC, datetime

    from sqlalchemy import or_

    from app.models import StudyReview

    payload = strict_json_payload()
    card_id = payload.get("card_id")
    q = StudyCard.query.filter_by(user_id=current_user.id)
    if card_id:
        card = db.session.get(StudyCard, int_param(card_id))
        if card is None or card.user_id != current_user.id:
            return fail("卡片不存在", code=404)
        cards = [card]
    else:
        has_wrong = db.session.query(StudyReview.id).filter(
            StudyReview.card_id == StudyCard.id,
            StudyReview.is_correct == 0).exists()
        # flags 非空判定（20261111 修复 SQL 三值逻辑陷阱）：原 notin_ 列表含 None
        # 时 NOT IN 恒返回 UNKNOWN——任何卡都匹配不到（恒假条件）。
        # 改为 isnot(None) + notin_(['[]','']) 两段式。
        has_flags = db.and_(StudyCard.flags_json.isnot(None),
                            StudyCard.flags_json.notin_(["[]", ""]))
        cards = q.filter(or_(has_flags, has_wrong)).all()
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    n = 0
    for c in cards:
        if c.schedule is None:
            continue  # 未进入复习流的新卡无调度行，不进重练队列
        c.schedule.due_at = now_utc
        if c.status == "suspended":
            c.status = "active"
        n += 1
    db.session.commit()
    return ok({"requeued": n}, msg=f"已把 {n} 张错题卡移回今日队列")


@bp.post("/flag")
def flag():
    """标记错卡。body {"card_id", "reason"}——3 次 flag 自动 suspend。"""
    from app.extensions import db
    from app.models import StudyCard

    payload = strict_json_payload()
    card_id = payload.get("card_id")
    reason = (payload.get("reason") or "other")[:32]
    card = db.session.get(StudyCard, int_param(card_id)) if card_id else None
    if card is None or card.user_id != current_user.id:
        return fail("卡片不存在", code=404)
    import json

    try:
        flags = json.loads(card.flags_json or "[]")
    except Exception:
        flags = []
    flags.append({"reason": reason})
    card.flags_json = json.dumps(flags, ensure_ascii=False)
    if len(flags) >= 3 and card.status == "active":
        card.status = "suspended"
    db.session.commit()
    return ok({"flag_count": len(flags), "status": card.status},
              msg="已标记" + ("（累计 3 次，已自动挂起）" if card.status == "suspended" else ""))


@bp.post("/suspend")
def suspend():
    """手动挂起/恢复一张卡。body {"card_id", "active": bool}"""
    from app.extensions import db
    from app.models import StudyCard

    payload = strict_json_payload()
    card_id = payload.get("card_id")
    card = db.session.get(StudyCard, int_param(card_id)) if card_id else None
    if card is None or card.user_id != current_user.id:
        return fail("卡片不存在", code=404)
    card.status = "active" if payload.get("active", True) else "suspended"
    db.session.commit()
    return ok({"status": card.status})


@bp.get("/export/anki")
def export_anki():
    """Anki TSV 导出（front<TAB>back<TAB>tags<TAB>source）。"""
    from app.models import StudyCard

    cards = StudyCard.query.filter_by(user_id=current_user.id, status="active").all()
    lines = []
    for c in cards:
        ev = c.to_dict().get("evidence") or []
        src = ev[0].get("video_id") if ev else ""
        lines.append("\t".join([
            (c.front or "").replace("\t", " ").replace("\n", " "),
            (c.back or "").replace("\t", " ").replace("\n", " "),
            f"video{src}" if src else "",
            "",
        ]))
    from flask import Response

    return Response("\n".join(lines), mimetype="text/plain; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=study_cards.tsv"})


# ---- R4.3 学习闭环（待学习清单 + 复习老师全流程）----


@bp.get("/learn/queue")
def learn_queue():
    """待学习清单（to_learn=True 的身份证列表，含 learn_state 与卡数）。"""
    return ok(study_service.learning_queue(current_user.id))


@bp.post("/learn/start")
def learn_start():
    """进入老师界面：建会话 + 开场讲解。body {"video_id", "difficulty"?}"""
    from app.services import study_chat

    payload = strict_json_payload()
    vid = payload.get("video_id")
    if not vid:
        return fail("缺少 video_id", code=400)
    try:
        result = study_chat.start_session(
            int_param(vid), current_user.id, payload.get("difficulty") or "beginner")
    except Exception as exc:
        logger.exception("学习会话启动失败")
        return fail(f"启动失败：{str(exc)[:100]}", code=1001)
    if not result.get("ok"):
        return fail(result.get("msg", "启动失败"), code=1002)
    return ok(result, msg="学习开始")


@bp.get("/learn/sessions")
def learn_sessions():
    """历史学习会话列表（报告⑪：切页/刷新后可回访；前端下拉用）。"""
    from app.services import study_chat

    return ok(study_chat.list_sessions(current_user.id))


@bp.get("/learn/session/<session_id>")
def learn_session(session_id: str):
    """会话详情（元数据 + 消息流）。"""
    from app.models import StudyChatSession
    from app.services import study_chat

    sess = StudyChatSession.query.filter_by(session_id=session_id).first()
    if sess is None or sess.user_id != current_user.id:
        return fail("会话不存在", code=404)
    data = sess.to_dict()
    data["messages"] = study_chat.list_messages(session_id)
    # 全量审核 P1（20261120）：前端读 video_title 但 to_dict 不返回（仅 list_sessions 补加）——
    # 恢复历史学习会话时标题恒显「学习中」。补查 VideoCard 对齐列表端点口径
    if sess.video_id:
        from app.models import VideoCard
        video = db.session.get(VideoCard, sess.video_id)
        data["video_title"] = video.title if video else ""
    return ok(data)


@bp.post("/learn/chat")
def learn_chat():
    """自由提问（多轮）。body {"session_id", "message"}"""
    from app.services import study_chat

    payload = strict_json_payload()
    sid = payload.get("session_id") or ""
    result = study_chat.chat(sid, payload.get("message") or "", current_user.id,
                             images=payload.get("images"))
    if not result.get("ok"):
        return fail(result.get("msg", "提问失败"), code=1002)
    return ok(result)


@bp.post("/learn/finish")
def learn_finish():
    """「已学习完毕」→ 老师询问是否出几道题检验。body {"session_id"}"""
    from app.services import study_chat

    payload = strict_json_payload()
    result = study_chat.finish_learning(payload.get("session_id") or "", current_user.id)
    if not result.get("ok"):
        return fail(result.get("msg", "操作失败"), code=1002)
    return ok(result, msg=result.get("msg", "已学习完毕"))


@bp.post("/learn/quiz")
def learn_quiz():
    """出题考察（audit 质量门）。body {"session_id", "count"?}"""
    from app.services import study_chat

    payload = strict_json_payload()
    result = study_chat.quiz(payload.get("session_id") or "",
                            payload.get("count") or 3, current_user.id)
    if not result.get("ok"):
        return fail(result.get("msg", "出题失败"), code=1002)
    # P2-16（20261111）：空题兜底——0 道题时明确返回（此前前端 quizzing 态空题卡死）
    if not result.get("count") or not result.get("questions"):
        return fail("本次未能生成题目（内容太短或额度用尽）——可点「已学习完毕」直接完成", code=1002)
    return ok(result, msg=f"已出 {result.get('count', 0)} 道题")


@bp.post("/learn/submit")
def learn_submit():
    """答题判分（错题入错题本 + 学完标记）。body {"session_id", "answers": [{card_id, answer}]}"""
    from app.services import study_chat

    payload = strict_json_payload()
    # P2-8（20261111）：并发判分幂等——同会话重复提交拦截（FSRS 不双跳）
    _sid = payload.get("session_id") or ""
    with _GRADED_LOCK:
        if _sid in _GRADED_SESSIONS:
            return fail("本会话已判分，请勿重复提交", code=409)
        if len(_GRADED_SESSIONS) > 4096:  # 20261111 审计修复：无界增长——上限清空兜底
            _GRADED_SESSIONS.clear()  # （幂等窗口重置可接受：单机 4096 会话足够长）
        _GRADED_SESSIONS.add(_sid)
    result = study_chat.submit_answers(_sid,
                                      payload.get("answers") or [], current_user.id)
    if not result.get("ok"):
        with _GRADED_LOCK:
            _GRADED_SESSIONS.discard(_sid)  # 失败回滚幂等位（20261111）：允许重试——
            # 原 bug：失败也占幂等位，用户重试被 409 拒绝，只能换会话
        return fail(result.get("msg", "提交失败"), code=1002)
    return ok(result, msg=result.get("msg", "已判分"))


@bp.post("/learn/complete")
def learn_complete():
    """不出题直接完成本次学习。body {"session_id"}"""
    from app.services import study_chat

    payload = strict_json_payload()
    result = study_chat.complete_session(payload.get("session_id") or "", current_user.id)
    if not result.get("ok"):
        return fail(result.get("msg", "操作失败"), code=1002)
    return ok(result, msg=result.get("msg", "本次学习结束"))


@bp.post("/learn/note")
def learn_note():
    """一键反哺知识页：讲解要点 + 错题生成 WikiPage。body {"session_id", "folder_id"?}"""
    from app.services import study_chat

    payload = strict_json_payload()
    try:
        wiki = study_chat.create_learning_note(
            payload.get("session_id") or "", payload.get("folder_id"), current_user.id)
    except LookupError as exc:
        return fail(str(exc), code=404)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        logger.exception("学习知识页生成失败")
        return fail(f"生成失败：{str(exc)[:100]}", code=1001)
    return ok(wiki, msg="学习知识页已生成")
