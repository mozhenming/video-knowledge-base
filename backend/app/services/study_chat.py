"""复习老师对话服务（R4.3 学习闭环）。

定位：负责系统学习和整理待学习栏知识的助手——梳理学习框架、专业解答、
围绕身份证出题考察。交互流程（用户定案）：
  进入待学习清单 → 选一个身份证进老师界面 → 老师以老师身份分析讲解该身份证
  （可随时提问）→ 「已学习完毕」→ 老师问是否出几道题 → 答题判分 → 本次学习结束。

会话持久化：study_chat_session（元数据/stage）+ study_chat_message（消息流）。
提示词：prompts/study_teacher.md（人设 + 苏格拉底规则 + 难度档位 + 注入材料）。
LLM 统一走 llm_client；失败/未配置降级为固定提示，绝不阻断学习主流程。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

logger = logging.getLogger(__name__)

# 难度档位（前端三档 → 提示词注入文案）
DIFFICULTIES = {
    "beginner": "入门",
    "intermediate": "进阶",
    "advanced": "深度",
}
FINISH_ASK_QUIZ = (
    "本次学习内容到这里就结束啦，你已经完成了系统学习。"
    "要不要我出几道题检验一下掌握程度？（也可以直接完成学习，之后再来测）"
)
NO_LLM_TIP = "（未配置大模型，暂无法生成讲解——可到「设置 → 模型配置」配置后再学；学习材料见下方身份证。）"


# ---- 会话与消息持久化 ----


def _new_session_id() -> str:
    return uuid.uuid4().hex[:16]


def _get_session(session_id: str, user_id: int | None = None):
    """取会话；user_id 非空时按归属过滤（R4.4 P1-5 越权防护——他人的会话视为不存在）。"""
    from app.models import StudyChatSession

    q = StudyChatSession.query.filter_by(session_id=session_id)
    if user_id is not None:
        q = q.filter_by(user_id=user_id)
    return q.first()


def _add_message(session_id: str, role: str, content: str,
                 kind: str = "chat", meta: dict | None = None) -> dict:
    from app.extensions import db
    from app.models import StudyChatMessage

    msg = StudyChatMessage(
        session_id=session_id, role=role, content=content or "",
        kind=kind, meta=json.dumps(meta or {}, ensure_ascii=False))
    db.session.add(msg)
    db.session.commit()
    return msg.to_dict()


def list_messages(session_id: str) -> list[dict]:
    """会话消息流（历史回放用）。"""
    from app.models import StudyChatMessage

    rows = (StudyChatMessage.query.filter_by(session_id=session_id)
            .order_by(StudyChatMessage.id).all())
    return [m.to_dict() for m in rows]


def list_sessions(user_id: int = 1) -> list[dict]:
    """该用户的学习会话（最近在前；带视频标题供前端历史下拉展示，报告⑪）。

    孤儿过滤（20261113 遗留清理）：视频已删/软删的会话无法继续学习（老师要读
    视频材料），不进列表——防「（无标题）」死会话污染历史下拉。
    """
    from app.extensions import db
    from app.models import StudyChatSession, VideoCard

    rows = (StudyChatSession.query.filter_by(user_id=user_id)
            .order_by(StudyChatSession.id.desc()).limit(50).all())
    out = []
    for s in rows:
        video = db.session.get(VideoCard, s.video_id)
        if video is None or video.deleted_at is not None:
            continue  # 孤儿会话：视频已不存在/已删，跳过
        d = s.to_dict()
        d.pop("quiz", None)  # 列表轻量：题目快照不带
        d["video_title"] = video.title or "（无标题）"
        out.append(d)
    return out


# ---- 材料与系统提示 ----


def _video_meta(video) -> str:
    kws = "、".join(video.keywords_list[:8]) or "—"
    return (
        f"标题：{video.title or '（无标题）'}\n"
        f"作者：{video.author_nickname or '—'}\n"
        f"关键词：{kws}\n"
        f"视频链接：{video.video_url or '—'}"
    )


def _materials(video) -> str:
    """注入材料：字幕/摘要/章节（全部从 VideoCard 取，缺失跳过不编造）。"""
    parts = []
    summary = (video.ai_summary or "").strip() or (video.platform_ai_summary or "").strip()
    if summary:
        parts.append(f"### 内容摘要\n{summary[:800]}")
    subs = (video.subtitle_text or "").strip()
    if subs:
        parts.append(f"### 字幕/文案（节选）\n{subs[:3000]}")
    extra = video.extra_dict
    chapters = extra.get("chapters") or []
    if chapters:
        lines = []
        for ch in chapters[:12]:
            if isinstance(ch, dict):
                lines.append(f"- {ch.get('title', '')}：{str(ch.get('summary', ''))[:100]}")
            else:
                lines.append(f"- {str(ch)[:120]}")
        parts.append("### 章节大纲\n" + "\n".join(lines))
    quotes = extra.get("quotes") or []
    if quotes:
        parts.append("### 金句\n" + "\n".join(f"- {str(q)[:120]}" for q in quotes[:6]))
    return "\n\n".join(parts) if parts else "（该身份证暂无字幕/摘要材料，请基于标题与关键词谨慎讲解并说明局限）"


def build_system_prompt(video, difficulty: str = "beginner") -> str:
    """渲染老师系统提示（study_teacher 模板：人设+苏格拉底规则+材料+学情）。"""
    from app.prompts import prompt_loader
    from app.services import library_learning

    return prompt_loader.render(
        "study_teacher",
        video_meta=_video_meta(video),
        materials=_materials(video),
        learner_profile=library_learning.learner_summary() or "（首次学习，暂无学情记录）",
        difficulty=f"{DIFFICULTIES.get(difficulty, '入门')}（{difficulty}）",
    )


def _chat_llm(system_prompt: str, history: list[dict], user_msg: str) -> str:
    """LLM 多轮调用（未配置/失败 → 降级提示文本，不抛）。"""
    from app.services import llm_client

    if not llm_client.is_configured():
        return NO_LLM_TIP
    messages = [{"role": "system", "content": system_prompt}]
    for m in history[-12:]:
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip():
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": user_msg})
    try:
        from app.services import settings_service  # N14：温度分键（默认 0.6 讲解生动）

        result = llm_client.chat(messages,
                                 temperature=settings_service.get_float("study_temperature", 0.6))
        return (result.get("content") or "").strip() or "（老师这次没想好怎么讲，换个说法问我试试）"
    except Exception as exc:
        logger.warning("复习老师 LLM 调用失败（降级提示）：%s", str(exc)[:120])
        return f"（讲解生成失败：{str(exc)[:80]}——学习不受影响，可重试或先看材料自学）"


# ---- 流程工具 ----


def start_session(video_id: int, user_id: int = 1,
                  difficulty: str = "beginner") -> dict:
    """进入老师界面：建会话 + 开场讲解（learn_state→learning）。

    返回 {session_id, opening, stage, difficulty, video}。
    """
    from app.extensions import db
    from app.models import StudyChatSession, VideoCard
    from app.services import study_service

    video = db.session.get(VideoCard, video_id)
    if video is None or video.deleted_at is not None:
        return {"ok": False, "msg": "视频不存在"}
    # R4.4 P1-5：越权防护——他人的身份证视为不存在（防跨用户起会话）
    if user_id is not None and video.user_id != user_id:
        return {"ok": False, "msg": "视频不存在"}
    if difficulty not in DIFFICULTIES:
        difficulty = "beginner"
    # U-8（20261111）：学情驱动自动调档——该视频历史卡错题率 ≥50% 自动降一档
    # （错题率高=内容偏难，老师从更基础讲起；升档保守不自动做）
    # 20261111 修复（静默失效 bug）：原 c.lapse_count 是幽灵字段（StudyCard 无此列，
    # lapses 在 StudySchedule 上）——cards 非空必抛 AttributeError 被 except 吞掉，
    # 调档从未生效。改读 c.schedule.lapses；日志提升 warning 防再静默。
    try:
        from app.models import StudyCard
        cards = StudyCard.query.filter_by(user_id=user_id, video_id=video.id).all()
        if cards:
            bad = sum(1 for c in cards
                      if (c.flags_json or "[]") not in ("[]", "")
                      or (c.schedule is not None and (c.schedule.lapses or 0) > 0))
            if bad / len(cards) >= 0.5:
                order = ["beginner", "intermediate", "advanced"]
                i = order.index(difficulty)
                if i > 0:
                    difficulty = order[i - 1]
    except Exception as _exc:  # 调档失败按用户选择讲
        logger.warning("学情调档失败（按用户选择）：%s", _exc)

    # 报告⑪（备课重复）：同视频存在未结束会话则直接复用——不重复建会话、
    # 不再花 15~55s LLM 重新备课；前端按 resumed=True 拉历史消息续聊
    existing = (StudyChatSession.query
                .filter_by(user_id=user_id, video_id=video_id)
                .filter(StudyChatSession.stage != "finished")
                .order_by(StudyChatSession.id.desc()).first())
    if existing is not None:
        study_service.mark_learning(video_id)
        return {"ok": True, "session_id": existing.session_id, "resumed": True,
                "opening": "", "stage": existing.stage,
                "difficulty": existing.difficulty,
                "video": video.to_dict(with_ai=False)}

    sess = StudyChatSession(
        session_id=_new_session_id(), user_id=user_id, video_id=video_id,
        difficulty=difficulty, stage="lecturing")
    db.session.add(sess)
    db.session.commit()

    study_service.mark_learning(video_id)  # 状态机：→学习中

    opening = explain(sess.session_id, user_id)
    return {"ok": True, "session_id": sess.session_id, "opening": opening,
            "stage": "lecturing", "difficulty": difficulty,
            "video": video.to_dict(with_ai=False)}


def explain(session_id: str, user_id: int | None = None) -> str:
    """开场讲解（LLM 生成结构化讲解；失败降级提示）。"""
    sess = _get_session(session_id, user_id)
    if sess is None:
        return "（会话不存在）"
    from app.extensions import db
    from app.models import VideoCard

    video = db.session.get(VideoCard, sess.video_id)
    if video is None:
        return "（视频不存在）"
    system_prompt = build_system_prompt(video, sess.difficulty)
    opening = _chat_llm(
        system_prompt, [],
        "请开始讲解：按「开场讲解契约」输出这篇内容的结构化讲解，帮我建立学习框架。")
    _add_message(session_id, "assistant", opening, kind="opening",
                 meta={"difficulty": sess.difficulty})
    return opening


# v1.6.3 K6：难度自适应——用户在对话里给反馈就调档（入门起步，下拉选择已取消）。
# 顺序敏感：先查降档词（「简单点」含「简单」，先命中降档语义）
_ADJUST_DOWN_WORDS = ("太难", "听不懂", "听不明白", "不懂", "简单点", "浅一点", "讲浅",
                      "太深", "深了", "小白", "从基础", "慢一点")
_ADJUST_UP_WORDS = ("太简单", "简单", "深一点", "讲深", "难一点", "进阶", "加难度", "快一点")
_DIFF_ORDER = ["beginner", "intermediate", "advanced"]


def _adjust_difficulty_by_feedback(message: str, current: str) -> tuple[str, str]:
    """按用户反馈调一档难度。返回 (新难度, 调整说明)；无反馈原样返回。"""
    m = message or ""
    if not any(w in m for w in _ADJUST_DOWN_WORDS) and not any(w in m for w in _ADJUST_UP_WORDS):
        return current, ""
    try:
        i = _DIFF_ORDER.index(current if current in _DIFF_ORDER else "beginner")
    except ValueError:
        i = 0
    if any(w in m for w in _ADJUST_DOWN_WORDS):
        # 复审修（🟡）：down 词命中即短路——旧版 i==0 时落入 up 判断，
        # 「简单点」含子串「简单」被升档（用户求简反被加难）
        return (_DIFF_ORDER[i - 1], "已降低讲解难度") if i > 0 else (current, "")
    if any(w in m for w in _ADJUST_UP_WORDS) and i < len(_DIFF_ORDER) - 1:
        return _DIFF_ORDER[i + 1], "已提高讲解难度"
    return current, ""


def chat(session_id: str, message: str, user_id: int | None = None,
         images: list[str] | None = None) -> dict:
    """自由提问（多轮；苏格拉底规则在系统提示里约束；v1.7.0 支持附图提问）。"""
    sess = _get_session(session_id, user_id)
    if sess is None:
        return {"ok": False, "msg": "会话不存在"}
    message = (message or "").strip()
    images = [u for u in (images or []) if isinstance(u, str) and u.startswith("data:image/")][:8]
    if not message and not images:
        return {"ok": False, "msg": "请输入问题"}
    if not message and images:
        message = "请结合这几张截图给我讲解"
    if sess.stage == "finished":
        return {"ok": False, "msg": "本次学习已结束，可开始新的学习"}

    from app.extensions import db
    from app.models import VideoCard

    video = db.session.get(VideoCard, sess.video_id)
    if video is None:
        return {"ok": False, "msg": "视频不存在"}
    history = list_messages(session_id)
    _add_message(session_id, "user", message + (f"（附 {len(images)} 张截图）" if images else ""))
    # v1.6.3 K6 难度自适应：反馈命中即调档（下一轮按新难度讲；不重复出题历史）
    new_diff, adjust_note = _adjust_difficulty_by_feedback(message, sess.difficulty)
    if adjust_note:
        sess.difficulty = new_diff
        from app.extensions import db as _db

        _db.session.commit()
        history.append({"role": "assistant", "content": f"（系统提示：{adjust_note}，后续讲解请按新难度调整）"})
    system_prompt = build_system_prompt(video, sess.difficulty)
    # v1.7.0 多模态：附图走 vision content（模型不支持时报错降级为纯文本讲解）
    from app.services import llm_client as _lc

    try:
        answer = _chat_llm(system_prompt, history,
                           _lc.build_vision_content(message, images))
    except Exception as exc:
        logger.warning("学习提问 LLM 失败（降级提示）：%s", str(exc)[:100])
        answer = f"（讲解生成失败：{str(exc)[:80]}——学习不受影响，可重试）"
    msg = _add_message(session_id, "assistant", answer)
    out = {"ok": True, "answer": answer, "message": msg, "difficulty": sess.difficulty}
    if adjust_note:
        out["difficulty_changed"] = sess.difficulty
        out["difficulty_note"] = adjust_note
    return out


def finish_learning(session_id: str, user_id: int | None = None) -> dict:
    """「已学习完毕」：老师询问是否出几道题检验（不自动出题，等用户决定）。"""
    sess = _get_session(session_id, user_id)
    if sess is None:
        return {"ok": False, "msg": "会话不存在"}
    if sess.stage == "finished":
        return {"ok": False, "msg": "本次学习已结束"}
    from app.extensions import db

    sess.stage = "quiz_pending"
    db.session.commit()
    msg = _add_message(session_id, "assistant", FINISH_ASK_QUIZ, kind="finish")
    return {"ok": True, "stage": sess.stage, "ask_quiz": FINISH_ASK_QUIZ, "message": msg}


def quiz(session_id: str, count: int = 3, user_id: int | None = None) -> dict:
    """围绕身份证出题考察（复用 generate_for_video 出题 + audit 质量门）。

    质量门：引用覆盖率（每题 evidence quote 必须是原文子串）、重复题过滤、
    不足则补摘录卡。返回题目（隐藏答案，判分依据存 quiz_json）。
    """
    sess = _get_session(session_id, user_id)
    if sess is None:
        return {"ok": False, "msg": "会话不存在"}
    if sess.stage == "finished":
        return {"ok": False, "msg": "本次学习已结束"}
    from app.extensions import db
    from app.models import StudyCard, VideoCard
    from app.services import study_service

    video = db.session.get(VideoCard, sess.video_id)
    if video is None:
        return {"ok": False, "msg": "视频不存在"}
    count = max(1, min(10, int(count or 3)))

    # 1) 确保有题（幂等生成；内部含预算校验/机械校验/降级摘录）
    gen = study_service.generate_for_video(sess.video_id, sess.user_id)
    if not gen.get("ok") and not gen.get("card_count"):
        return {"ok": False, "msg": gen.get("msg", "出题失败")}

    # 2) 取该视频 active 卡 + audit 质量门（引用覆盖率/去重/不足补摘录）
    cards = (StudyCard.query
             .filter_by(video_id=sess.video_id, status="active")
             .order_by(StudyCard.id.desc()).limit(count * 2).all())
    items = [c.to_dict() for c in cards]
    chunk_texts = {c.id: (c.content or "") for c in video.chunks}
    accepted, stats = study_service.audit_quiz(
        items, chunk_texts, video=video,
        chunks=[c for c in video.chunks if (c.content or "").strip()],
        max_cards=count)
    picked = accepted[:count]
    if not picked:
        return {"ok": False, "msg": "材料不足，无法出题（可先到清单行点「生成学习卡」补充）"}

    # R4.4 P1-3：摘录卡无库内 id——编临时唯一 id（ex-{n}）供判分对齐。
    # 否则多张摘录卡快照 id 全是 None，submit_answers 按 id 对键会互相串答案。
    for n, it in enumerate(picked):
        if it.get("id") is None:
            it["id"] = f"ex-{n}"

    # 3) 快照存判分依据；对外隐藏答案
    sess.quiz_json = json.dumps(picked, ensure_ascii=False)
    sess.stage = "quizzing"
    db.session.commit()
    public_items = [{
        "id": it.get("id"), "card_type": it.get("card_type"),
        "front": it.get("front"), "options": it.get("options") or [],
        "evidence": [{k: e.get(k) for k in ("quote", "start_ms", "end_ms", "video_id")}
                     for e in (it.get("evidence") or [])],
    } for it in picked]
    _add_message(session_id, "system",
                 f"（老师出了 {len(picked)} 道题，质量门：拒无引用 {stats['rejected_no_evidence']}、"
                 f"幻觉引用 {stats['rejected_bad_quote']}、重复 {stats['rejected_dup']}）",
                 kind="quiz", meta=stats)
    return {"ok": True, "stage": sess.stage, "questions": public_items,
            "audit": stats, "count": len(picked)}


def _load_quiz_cards(sess) -> list[dict]:
    """读会话题目快照（判分依据）。"""
    try:
        data = json.loads(sess.quiz_json or "[]")
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def submit_answers(session_id: str, answers: list,
                   user_id: int | None = None) -> dict:
    """答题判分 → 错题入错题本 → 学完标记 + 学情回写 → 本次学习结束。

    answers — [{card_id, answer}]（MCQ 的 answer 传选项下标）。
    """
    sess = _get_session(session_id, user_id)
    if sess is None:
        return {"ok": False, "msg": "会话不存在"}
    if sess.stage == "finished":
        return {"ok": False, "msg": "本次学习已结束"}
    if sess.stage != "quizzing":
        return {"ok": False, "msg": "还没出题，请先出题再作答"}

    from app.extensions import db
    from app.models import VideoCard
    from app.services import library_learning, study_service

    video = db.session.get(VideoCard, sess.video_id)
    if video is None:
        return {"ok": False, "msg": "视频不存在"}
    cards = _load_quiz_cards(sess)
    if not cards:
        return {"ok": False, "msg": "题目快照丢失，请重新出题"}

    grade = study_service.grade_answers(cards, answers)

    # 错题入错题本（learning/_wrong.md，容错）
    for w in grade["wrong_items"]:
        ev = w.get("evidence") or []
        start_ms = ev[0].get("start_ms") if ev else None
        library_learning.append_wrong(video, {
            "front": w.get("front"), "user_answer": w.get("user_answer"),
            "correct_answer": w.get("correct_answer"),
            "start_ms": start_ms, "video_id": video.id,
        })

    # 薄弱概念：视频关键词 + 错题正确答案短语
    weak = list(video.keywords_list[:3])
    for w in grade["wrong_items"]:
        ca = (w.get("correct_answer") or "").strip()[:10]
        if ca:
            weak.append(ca)

    # 学情档案回写（session 结束）+ 学完标记
    library_learning.update_learner(video, {
        "quiz_total": grade["total"], "quiz_wrong": grade["wrong"],
        "weak_concepts": weak, "finished": True, "score_text": grade["score_text"],
    })
    study_service.mark_done(sess.video_id)

    sess.stage = "finished"
    sess.score_json = json.dumps(
        {"correct": grade["correct"], "wrong": grade["wrong"],
         "total": grade["total"], "score_text": grade["score_text"]},
        ensure_ascii=False)
    sess.finished_at = datetime.now()
    db.session.commit()

    _add_message(session_id, "system",
                 f"（判分完成：{grade['score_text']}，错题已记入错题本，已标记「已学完」）",
                 kind="grade", meta=grade.get("results") and {"score": grade["score_text"]})
    return {"ok": True, "stage": sess.stage, "grade": grade,
            "learn_state": "done", "msg": f"本次学习结束（得分 {grade['score_text']}）"}


def complete_session(session_id: str, user_id: int | None = None) -> dict:
    """不出题直接完成学习（老师问了是否出题，用户选择「不用了」的分支）。"""
    sess = _get_session(session_id, user_id)
    if sess is None:
        return {"ok": False, "msg": "会话不存在"}
    if sess.stage == "finished":
        return {"ok": False, "msg": "本次学习已结束"}

    from app.extensions import db
    from app.models import VideoCard
    from app.services import library_learning, study_service

    video = db.session.get(VideoCard, sess.video_id)
    if video is not None:
        library_learning.update_learner(video, {
            "quiz_total": 0, "quiz_wrong": 0, "weak_concepts": [],
            "finished": True, "score_text": "未出题",
        })
    study_service.mark_done(sess.video_id)

    sess.stage = "finished"
    sess.finished_at = datetime.now()
    db.session.commit()
    _add_message(session_id, "system", "（本次学习结束，已标记「已学完」；可随时回来出题检验）",
                 kind="finish")
    return {"ok": True, "stage": sess.stage, "learn_state": "done",
            "msg": "本次学习结束（已标记已学完）"}


def create_learning_note(session_id: str, folder_id: int | None = None,
                         user_id: int | None = None) -> dict:
    """一键反哺知识页：讲解要点 + 错题 → WikiPage（复用 qa create-note 同款调用）。

    LLM 生成笔记（note_draft 模板）；未配置 LLM 降级为要点拼接，照样归档。
    归档走 wiki_service.append_archive（分类知识页归档区）。
    """
    sess = _get_session(session_id, user_id)
    if sess is None:
        raise LookupError("会话不存在")
    from app.extensions import db
    from app.models import VideoCard

    video = db.session.get(VideoCard, sess.video_id)
    if video is None:
        raise LookupError("视频不存在")

    # 收集讲解要点（assistant 消息）+ 错题（score/wrong 来自提交结果快照）
    history = list_messages(session_id)
    points = [m["content"] for m in history
              if m.get("role") == "assistant" and (m.get("content") or "").strip()]
    try:
        score = json.loads(sess.score_json or "{}")
    except (json.JSONDecodeError, TypeError):
        logger.debug("score_json 解析失败（按空成绩归档）")
        score = {}
    wrong_md = ""
    try:
        from app.services import library_learning

        wrong_md = library_learning.read_wrong()[-1500:]
    except Exception as exc:
        logger.warning("读错题本失败（按无错题归档）：%s", exc)

    context = (
        f"视频标题：{video.title}\n"
        f"本次得分：{score.get('score_text', '—')}\n"
        f"讲解要点：\n{chr(10).join(points)[:3000]}\n"
        f"错题记录（节选）：\n{wrong_md or '（本次无错题）'}"
    )

    # LLM 生成笔记（qa create-note 同款调用）；失败降级拼接
    from app.prompts import prompt_loader
    from app.services import llm_client

    content = ""
    if llm_client.is_configured():
        try:
            prompt = prompt_loader.render("note_draft", qa_context=context, note_type="笔记")
            result = llm_client.chat([{"role": "user", "content": prompt}])
            content = (result.get("content") or "").strip()
        except Exception as exc:
            logger.warning("学习笔记生成失败（降级拼接）：%s", str(exc)[:120])
    if not content:
        content = (
            f"# 学习笔记 · {(video.title or '')[:40]}\n\n"
            f"## 讲解要点\n\n" + "\n\n".join(p[:600] for p in points[:5]) +
            f"\n\n## 错题记录\n\n{wrong_md or '（本次无错题）'}"
        )

    # 归档到分类知识页（无分类则报错让前端提示）
    target_folder = folder_id if folder_id is not None else video.folder_id
    if target_folder is None:
        raise ValueError("该视频未确认分类，无法生成知识页——请先在身份证上确认分类再试")
    # R4.4 P1-5：越权防护——指定分类必须归属当前用户（防往他人分类写知识页）
    if folder_id is not None and user_id is not None:
        from app.models import Folder

        folder = db.session.get(Folder, int(folder_id))
        if folder is None or folder.user_id != user_id:
            raise LookupError("分类不存在")
    from app.services import wiki_service

    wiki = wiki_service.append_archive(
        int(target_folder), f"学习总结：{video.title or ''}", content)
    return wiki.to_dict()
