# -*- coding: utf-8 -*-
"""学习闭环服务（v1.5 阶段 2）：可信出题 + FSRS 复习调度。

出题原则（防幻觉五步，借鉴 bili-note/evidence-first）：
1. 选证据：subtitle chunk 优先（含时间轴），ai_meta 兜底
2. 抽原子主张：每条绑定 chunk_id + 逐字 evidence_quote
3. 出题：填空/单选/简答（答案先行：先定答案 span 再造题）
4. 机械校验：quote 必须是原文子串；答案索引合法；选项唯一；去重
5. 失败降级：摘录填空卡（0 LLM，直接挖关键词）

调度：py-fsrs 6（MIT）——due_at/评分变化落 study_review（三问验伪之二）；
UTC 存储（fsrs 只认 UTC），展示层转本地。样本不足不显示 ETA 类指标（不伪精确）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

PROMPT_VERSION = "v1"

_RATINGS = {"again": 1, "hard": 2, "good": 3, "easy": 4}
_STATE_MAP = {1: "learning", 2: "review", 3: "relearning"}


def _settings(key: str, default: str = "") -> str:
    from app.services import settings_service

    return settings_service.get(key, default) or default


def _utcnow() -> datetime:
    """FSRS 只认 UTC——全部调度时间用 aware UTC 存，展示层转本地。"""
    return datetime.now(UTC)


# ---- 调度（FSRS）----


def _scheduler():
    from fsrs import Scheduler

    try:
        retention = float(_settings("study_desired_retention", "0.90"))
    except ValueError:
        retention = 0.90
    return Scheduler(desired_retention=min(max(retention, 0.7), 0.97))


def _to_card(row):
    """study_schedule 行 → fsrs.Card。"""
    from fsrs import Card, State

    state_map = {"new": State.Learning, "learning": State.Learning,
                 "review": State.Review, "relearning": State.Relearning}
    due = row.due_at
    if due is not None and due.tzinfo is None:
        due = due.replace(tzinfo=UTC)
    last = row.last_review_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    state = state_map.get((row.state or "new"), State.Learning)
    # P0 修复：step 必须持久化——Relearning 卡 step=None 会触发 fsrs 断言崩溃；
    # Learning 重建 step=0 会让 good 永不毕业
    step = row.step
    if step is None and state in (State.Learning, State.Relearning):
        step = 0
    return Card(
        card_id=row.card_id,
        state=state,
        step=step,
        stability=row.stability,
        difficulty=row.difficulty,
        due=due,
        last_review=last,
    )


def _naive_utc(dt: datetime | None) -> datetime | None:
    """aware UTC → naive UTC（SQLite 存 naive）。"""
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def _fmt_local(dt: datetime | None) -> str:
    """naive UTC → 本地时区展示文本（报告#23：评分 toast 的「下次到期」此前直排
    UTC，UTC+8 用户看到「下次到期是昨天」；模块 docstring 本就承诺「展示层转本地」）。"""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone().strftime("%m-%d %H:%M")


def review_card(card_id: int, rating: str, user_id: int = 1,
                answer_text: str = "", is_correct: int | None = None,
                session_id: str = "", elapsed_ms: int = 0) -> dict:
    """评分一张卡：FSRS 推进 → 落 study_review → 更新调度（due_at 必须变化）。

    返回：{"ok": bool, "due_at": iso, "state": str, "review_id": int, "msg": str}
    """
    from fsrs import Rating

    if rating not in _RATINGS:
        return {"ok": False, "msg": "rating 只能是 again/hard/good/easy"}
    from app.extensions import db
    from app.models import StudyCard, StudyReview, StudySchedule

    card = db.session.get(StudyCard, card_id)
    if card is None:
        return {"ok": False, "msg": "卡片不存在"}
    # R4.4 P1-5：越权防护——他人的卡按不存在处理（防跨用户评分/探查）
    if card.user_id != user_id:
        return {"ok": False, "msg": "卡片不存在"}
    sched = StudySchedule.query.filter_by(card_id=card_id).first()
    if sched is None:
        sched = StudySchedule(card_id=card_id, user_id=user_id, state="new")
        db.session.add(sched)
        db.session.flush()

    fsrs_card = _to_card(sched)
    before = {"stability": fsrs_card.stability, "difficulty": fsrs_card.difficulty,
              "due": fsrs_card.due}

    try:
        new_card, log = _scheduler().review_card(
            fsrs_card, Rating(_RATINGS[rating]), review_datetime=_utcnow()
        )
    except Exception as exc:
        logger.exception("FSRS 评分失败")
        return {"ok": False, "msg": f"调度失败：{str(exc)[:80]}"}

    sched.state = _STATE_MAP.get(new_card.state.value, "review")
    sched.step = getattr(new_card, "step", None)  # P0：持久化学习步
    sched.due_at = _naive_utc(new_card.due)
    sched.stability = new_card.stability
    sched.difficulty = new_card.difficulty
    sched.reps = (sched.reps or 0) + 1
    if rating == "again":
        sched.lapses = (sched.lapses or 0) + 1
    sched.last_review_at = _naive_utc(new_card.last_review)
    sched.last_rating = rating

    rev = StudyReview(
        card_id=card_id, user_id=user_id, session_id=session_id,
        rating=rating,
        # B2 修复：review_datetime 是评审时刻（过去），直接相减恒为负——无起始
        # 时间数据时诚实记 0，前端计时（elapsed 由调用方传入则优先）
        elapsed_ms=elapsed_ms,
        scheduled_days=getattr(log, "scheduled_days", None),
        # P1 修复：fsrs ReviewLog 无 due 字段（getattr 恒 None → 撤销永远不回滚）——
        # 存评分前的 before due 供 undo 回滚
        scheduled_due_at=_naive_utc(before["due"]),
        stability_before=before["stability"], stability_after=new_card.stability,
        difficulty_before=before["difficulty"], difficulty_after=new_card.difficulty,
        retrievability=getattr(log, "retrievability", None),
        answer_text=(answer_text or "")[:2000],
        is_correct=is_correct,
    )
    db.session.add(rev)
    db.session.commit()
    # leech 自动挂起（≥5 次 lapse 且已复习 ≥6 次）
    if (sched.lapses or 0) >= 5 and (sched.reps or 0) >= 6 and card.status == "active":
        card.status = "suspended"
        db.session.commit()
    return {"ok": True, "due_at": sched.due_at.isoformat() if sched.due_at else None,
            "state": sched.state, "review_id": rev.id,
            "msg": f"已评分（下次到期：{_fmt_local(sched.due_at)}）" if sched.due_at else "已评分"}


def undo_review(review_id: int, user_id: int = 1) -> dict:
    """撤销上一次评分（置 undone_at；调度回滚到评分前 due——简单可靠优于精确重放）。"""
    from app.extensions import db
    from app.models import StudyReview, StudySchedule

    rev = db.session.get(StudyReview, review_id)
    if rev is None or rev.user_id != user_id or rev.undone_at is not None:
        return {"ok": False, "msg": "记录不存在或已撤销"}
    rev.undone_at = _utcnow().replace(tzinfo=None)
    sched = StudySchedule.query.filter_by(card_id=rev.card_id).first()
    if sched:
        # P1：完整回滚（due/stability/difficulty/reps/lapses）——旧代码只在
        # scheduled_due_at 非空时部分回滚，而该字段恒 None，撤销等于没撤
        if rev.scheduled_due_at:
            sched.due_at = rev.scheduled_due_at
        sched.stability = rev.stability_before
        sched.difficulty = rev.difficulty_before
        sched.reps = max(0, (sched.reps or 1) - 1)
        if rev.rating == "again":
            sched.lapses = max(0, (sched.lapses or 1) - 1)
    db.session.commit()
    return {"ok": True, "msg": "已撤销上一评"}


# ---- 队列 ----


def queue_summary(user_id: int = 1) -> dict:
    """今日学习概览（首页卡 + 侧边栏 badge 数据源）。"""
    from app.models import StudyCard, StudySchedule

    now = _utcnow().replace(tzinfo=None)
    due = StudySchedule.query.filter(
        StudySchedule.user_id == user_id,
        StudySchedule.due_at.isnot(None),
        StudySchedule.due_at <= now,
        StudySchedule.state.in_(["learning", "review", "relearning"]),
    ).join(StudyCard).filter(StudyCard.status == "active").count()
    # 新卡（无调度或 state=new），受每日上限约束
    new_limit = int(_settings("study_new_cards_per_day", "10") or 10)
    # B3 修复：额度应计「今日首次复习的卡」（reps==1 且今日复习）——
    # 旧口径按 updated_at 统计会把复习旧卡也吃掉新卡额度
    today_done = StudySchedule.query.filter(
        StudySchedule.user_id == user_id,
        StudySchedule.reps == 1,
        StudySchedule.last_review_at >= now - timedelta(days=1),
    ).count()
    new_available = max(0, new_limit - today_done) if new_limit else 0
    return {"due": due, "new_available": new_available, "new_limit": new_limit,
            "est_minutes": max(1, due // 4) if due else 0}


def get_review_queue(limit: int = 20, include_new: bool = True, user_id: int = 1) -> list[dict]:
    """取复习队列（到期优先，其次新卡；junk/suspended 不入队）。"""
    from app.models import StudyCard, StudySchedule

    now = _utcnow().replace(tzinfo=None)
    out: list[dict] = []
    due_rows = (
        StudySchedule.query.join(StudyCard)
        .filter(StudySchedule.user_id == user_id,
                StudySchedule.due_at.isnot(None),
                StudySchedule.due_at <= now,
                StudyCard.status == "active")
        .order_by(StudySchedule.due_at).limit(limit).all()
    )
    for s in due_rows:
        out.append(s.card.to_dict())
    if include_new and len(out) < limit:
        new_rows = (
            StudyCard.query.outerjoin(StudySchedule, StudySchedule.card_id == StudyCard.id)
            .filter(StudyCard.user_id == user_id, StudyCard.status == "active",
                    StudySchedule.id.is_(None))
            .order_by(StudyCard.id).limit(limit - len(out)).all()
        )
        for c in new_rows:
            d = c.to_dict()
            d["is_new"] = True
            out.append(d)
    return out


# ---- 可信出题 ----


def _content_hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _norm_quote(s: str) -> str:
    """quote 归一化（空白/全半角/标点），用于子串校验。"""
    s = (s or "").strip()
    s = re.sub(r"\s+", "", s)
    s = s.replace("，", ",").replace("。", ".").replace("：", ":")
    s = s.replace("（", "(").replace("）", ")").replace("“", '"').replace("”", '"')
    return s.lower()


def _validate_card(payload: dict, chunk_texts: dict[int, str], full_text: str = "") -> tuple[bool, str]:
    """机械校验：quote 必须是 chunk 原文子串；选项唯一；答案索引合法。"""
    ev = payload.get("evidence") or []
    if not ev:
        return False, "缺少证据"
    for e in ev:
        cid = e.get("chunk_id")
        quote = _norm_quote(e.get("quote") or "")
        if not quote:
            return False, "证据 quote 为空"
        if cid in chunk_texts and quote not in _norm_quote(chunk_texts[cid]):
            return False, "quote 不是原文子串"
        # P2-2（20261111）：向量重建后 chunk_id 失效——全文兜底校验（此前静默跳过
        # 校验，旧卡假 quote 不再被拦）；quote 仍须出自视频内容
        if cid not in chunk_texts and full_text and quote not in _norm_quote(full_text):
            return False, "quote 不是原文子串（chunk 已重建）"
    if payload.get("card_type") == "mcq":
        opts = payload.get("options") or []
        ai = payload.get("answer_index")
        if len(opts) < 2 or len(set(opts)) != len(opts):
            return False, "选项重复/不足"
        if not isinstance(ai, int) or not (0 <= ai < len(opts)):
            return False, "答案索引非法"
        if any(x in str(payload.get("front", "")) for x in ("以上都对", "以上都错")):
            return False, "禁止以上都对/错"
    if not (payload.get("front") or "").strip() or not (payload.get("back") or "").strip():
        return False, "题干/答案为空"
    return True, ""


def _excerpt_cards(video, chunks, max_cards: int) -> list[dict]:
    """降级：0 LLM 摘录填空卡——从字幕句里挖数字/关键词做挖空。"""
    out: list[dict] = []
    import jieba

    from app.services.storage_service import jieba_cache_file

    jieba.dt.cache_file = str(jieba_cache_file())  # 缓存归统一 cache/（不落 C 盘默认位置）
    for ch in chunks:
        if len(out) >= max_cards:
            break
        text = (ch.content or "").strip()
        if len(text) < 30:
            continue
        # 找数字/英文术语/2-4 字关键词做挖空
        m = re.search(r"[A-Za-z][A-Za-z0-9\-\.]{3,}|\d+(?:\.\d+)?%?", text)
        if not m:
            words = [w for w in jieba.cut(text) if 2 <= len(w) <= 4]
            if not words:
                continue
            ans = words[0]
        else:
            ans = m.group(0)
        if ans not in text:
            continue
        front = text.replace(ans, "____", 1)[:120]
        out.append({
            "card_type": "cloze", "front": front, "back": ans,
            "options": [], "answer_index": None,
            "explanation": "摘录填空（无 LLM 降级卡）",
            "evidence": [{"video_id": video.id, "chunk_id": ch.id,
                          "quote": text[:120], "start_ms": ch.start_ts_ms,
                          "end_ms": ch.end_ts_ms, "source_type": ch.source_type}],
        })
    return out


def daily_token_used(user_id: int = 1) -> int:
    """今日出题已消耗 token（study_generation 按日汇总；异常按 0 乐观放行）。"""
    from app.extensions import db
    from app.models import StudyGeneration

    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        total = db.session.query(
            db.func.coalesce(
                db.func.sum(StudyGeneration.prompt_tokens + StudyGeneration.completion_tokens), 0)
        ).filter(StudyGeneration.created_at >= day_start,
                 StudyGeneration.user_id == user_id).scalar()  # P2-18：user 过滤（预算口径隔离）
        return int(total or 0)
    except Exception as exc:
        logger.warning("出题 token 用量统计失败（按 0 继续）：%s", exc)
        return 0


def generate_for_video(video_id: int, user_id: int = 1, max_cards: int | None = None) -> dict:
    """为一个视频生成学习卡（证据优先 + 机械校验 + 降级）。

    幂等：同 (video, source_hash, prompt_version, model) 不重复生成。
    成本约束：每视频 ≤ study_max_cards_per_video；每日 token 预算
    （study_daily_token_budget，0=不限，超预算直接拦截）。
    """
    from app.extensions import db
    from app.models import StudyCard, StudyGeneration, VideoCard

    video = db.session.get(VideoCard, video_id)
    if video is None or video.deleted_at is not None:
        return {"ok": False, "msg": "视频不存在"}
    if (video.knowledge_state or "normal") == "junk":
        return {"ok": False, "msg": "垃圾内容不生成学习卡"}
    # 每日 token 预算校验（设置接线：study_daily_token_budget）
    try:
        budget = int(float(_settings("study_daily_token_budget", "100000") or 0))
    except ValueError:
        budget = 100000
    if budget > 0:
        used = daily_token_used()
        if used >= budget:
            return {"ok": False,
                    "msg": f"今日出题预算已用完（{used}/{budget} token），明天再来或到设置调高预算"}
    max_cards = max_cards or int(_settings("study_max_cards_per_video", "8") or 8)

    chunks = [c for c in video.chunks if (c.content or "").strip()]
    if not chunks:
        # R4.3 修复 bug⑨：「仅身份证」卡（未入知识库无切块）也要能出题——
        # fallback 到字幕全文/描述做素材（轻量替身不入 session）
        text = (video.subtitle_text or "").strip() or (video.desc_text or "").strip()
        if text:
            from types import SimpleNamespace

            chunks = [SimpleNamespace(content=text[:4500], source_type="subtitle",
                                      id=0, start_ts_ms=None, end_ts_ms=None)]
    source_hash = _content_hash(video.subtitle_text or "", video.ai_summary or "",
                                str(len(chunks)))
    model = ""

    existing = StudyGeneration.query.filter_by(
        video_id=video_id, source_hash=source_hash,
        prompt_version=PROMPT_VERSION, model=model, status="done").first()
    if existing is not None:
        return {"ok": True, "cached": True, "card_count": existing.card_count,
                "msg": "已生成过（内容未变化，跳过）"}

    # P1 修复：失败/运行中旧行复用（唯一键含 status 前，failed 行会卡死重试）
    gen = StudyGeneration.query.filter_by(
        video_id=video_id, source_hash=source_hash,
        prompt_version=PROMPT_VERSION, model=model).first()
    if gen is not None:
        gen.status = "running"
        gen.error = ""
    else:
        gen = StudyGeneration(user_id=user_id, video_id=video_id,
                              source_hash=source_hash, prompt_version=PROMPT_VERSION,
                              model=model, status="running")
        db.session.add(gen)
    try:
        db.session.commit()
    except Exception:
        # 并发双击：另一线程已插入 → 优雅返回"正在生成"
        db.session.rollback()
        return {"ok": True, "cached": True, "card_count": 0,
                "msg": "正在生成中，请稍后查看"}

    try:
        payloads, degraded, tok = _llm_generate(video, chunks, max_cards)
        fail_count = 0
        texts = {c.id: (c.content or "") for c in chunks}
        # P2-2：全文兜底校验源（chunk 重建后 quote 仍须出自视频内容）
        _full = " ".join(filter(None, [video.title or "", video.desc_text or "",
                                       video.subtitle_text or "", video.ai_summary or ""]))
        accepted: list[dict] = []
        seen_fronts: set[str] = set()
        for p in payloads:
            ok, _why = _validate_card(p, texts, _full)  # 失败原因仅计数（validation_fail_count）
            if not ok:
                fail_count += 1
                continue
            key = _norm_quote(p["front"])[:60]
            if key in seen_fronts:
                fail_count += 1
                continue
            seen_fronts.add(key)
            accepted.append(p)
        if degraded or (len(accepted) < max(2, max_cards // 2)):
            # 降级补足摘录卡（0 LLM）
            for p in _excerpt_cards(video, chunks, max_cards):
                if len(accepted) >= max_cards:
                    break
                key = _norm_quote(p["front"])[:60]
                if key in seen_fronts:
                    continue
                seen_fronts.add(key)
                accepted.append(p)
        n = 0
        for p in accepted[:max_cards]:
            c = StudyCard(
                user_id=user_id, video_id=video.id, folder_id=video.folder_id,
                chunk_id=(p.get("evidence") or [{}])[0].get("chunk_id"),
                card_type=p.get("card_type", "cloze"),
                front=p["front"], back=p["back"],
                options_json=json.dumps(p.get("options") or [], ensure_ascii=False),
                answer_index=p.get("answer_index"),
                explanation=p.get("explanation", ""),
                evidence_json=json.dumps(p.get("evidence") or [], ensure_ascii=False),
                source_hash=source_hash, prompt_version=PROMPT_VERSION, model=model,
            )
            db.session.add(c)
            n += 1
        gen.status = "done"
        gen.card_count = n
        gen.validation_fail_count = fail_count
        # token 成本记账（预算校验的数据源；降级 0 LLM 时为 0）
        gen.prompt_tokens = int(tok.get("prompt_tokens") or 0)
        gen.completion_tokens = int(tok.get("completion_tokens") or 0)
        gen.finished_at = datetime.now()  # 与 created_at 同口径（本地 naive）
        db.session.commit()
        return {"ok": True, "card_count": n, "validation_fail_count": fail_count,
                "degraded": degraded,
                "msg": f"已生成 {n} 张学习卡" + ("（含摘录降级卡）" if degraded else "")}
    except Exception as exc:
        logger.exception("学习卡生成失败 video=%s", video_id)
        db.session.rollback()  # P1：失败先回滚再改状态（防 PendingRollbackError）
        try:
            gen.status = "failed"
            gen.error = str(exc)[:500]
            gen.finished_at = datetime.now()
            db.session.commit()
        except Exception:
            logger.warning("生成失败后状态写入也失败（已回滚）", exc_info=True)
            db.session.rollback()
        return {"ok": False, "msg": f"生成失败：{str(exc)[:100]}"}


def _llm_generate(video, chunks, max_cards: int) -> tuple[list[dict], bool, dict]:
    """LLM 出题（证据先行）；无 LLM/失败 → 降级摘录卡。

    返回 (payloads, degraded, tokens)；tokens={prompt_tokens, completion_tokens}。
    """
    from app.services import llm_client

    empty_tok = {"prompt_tokens": 0, "completion_tokens": 0}
    if not llm_client.is_configured():
        return [], True, empty_tok
    # 选证据：字幕 chunk 优先，截 3k-5k 字
    evidence_chunks = [c for c in chunks if c.source_type == "subtitle"] or chunks
    parts, total = [], 0
    picked: list = []
    for c in evidence_chunks:
        if total + len(c.content) > 4500:
            break
        parts.append(f"[chunk_id={c.id}] {c.content}")
        picked.append(c)
        total += len(c.content)
    if not picked:
        return [], True, empty_tok
    prompt = (
        "你是出题助手。只使用下面 <sources> 里的内容出题，不得使用外部知识；"
        "证据不足就返回空数组。每题必须带 source_id（chunk_id）与逐字 evidence_quote"
        "（quote 必须是原文原样子串）。\n"
        f"<sources>\n{chr(10).join(parts)}\n</sources>\n\n"
        f"输出 JSON 数组（最多 {max_cards} 个元素）：\n"
        '[{"card_type":"cloze|mcq|short","front":"题干","back":"答案",'
        '"options":["A","B"],"answer_index":0,"explanation":"解析",'
        '"evidence":[{"chunk_id":1,"quote":"原文片段"}]}]\n'
        "要求：填空把答案挖成 ____；单选 4 项且唯一正确；禁止 yes/no 题、"
        "禁止「以上都对」；同一 chunk 最多 2 题；简答给 2-4 个评分要点。"
    )
    try:
        from app.services import settings_service  # N14：温度分键（默认 0.2 出题严格）

        result = llm_client.chat([{"role": "user", "content": prompt}],
                                 json_mode=True,
                                 temperature=settings_service.get_float("quiz_temperature", 0.2))
        data = result.get("data") if isinstance(result, dict) else None
        raw = data if data is not None else result.get("content", "[]")
        if isinstance(raw, str):
            m = re.search(r"\[.*\]", raw, re.S)
            raw = m.group(0) if m else "[]"
            payloads = json.loads(raw)
        else:
            payloads = raw
        for p in payloads if isinstance(payloads, list) else []:
            for e in p.get("evidence") or []:
                e.setdefault("video_id", video.id)
        tokens = {"prompt_tokens": int(result.get("prompt_tokens") or 0),
                  "completion_tokens": int(result.get("completion_tokens") or 0)}
        return (payloads if isinstance(payloads, list) else []), False, tokens
    except Exception as exc:
        logger.warning("LLM 出题失败（降级摘录卡）：%s", str(exc)[:120])
        return [], True, empty_tok


# ---- R4.3 待学习清单与学习状态机 ----

LEARN_STATES = ("none", "queued", "learning", "done")


def toggle_to_learn(video) -> dict:
    """📚待学习开关（幂等切换，与⭐收藏互不绑定）。

    流转：加入 → to_learn=True + learn_state=queued（已学完再加入=重新学回 queued）；
         移出 → to_learn=False（learn_state：已学完保留 done 已学标记，其余回 none）。
    """
    from app.extensions import db

    if video.to_learn:
        video.to_learn = False
        if (video.learn_state or "none") != "done":
            video.learn_state = "none"
        msg = "已移出待学习清单" + ("（保留「已学」标记）" if (video.learn_state or "").lower() == "done" else "")  # P2-20：大小写统一
    else:
        video.to_learn = True
        video.learn_state = "queued"
        msg = "已加入待学习复习清单"
    db.session.commit()
    _refresh_queue_snapshot()
    return {"video_id": video.id, "to_learn": bool(video.to_learn),
            "learn_state": video.learn_state or "none", "msg": msg}


def mark_learning(video_id: int) -> dict | None:
    """进老师界面 → 学习中（queued/none/done 都可进；幂等）。"""
    from app.extensions import db
    from app.models import VideoCard

    video = db.session.get(VideoCard, video_id)
    if video is None:
        return None
    video.learn_state = "learning"
    if not video.to_learn:
        video.to_learn = True
    db.session.commit()
    _refresh_queue_snapshot()
    return video.to_dict()


def mark_done(video_id: int) -> dict | None:
    """已学习完毕 + 答题完成 → 已学完（to_learn 摘出清单，learn_state=done 已学标记）。"""
    from app.extensions import db
    from app.models import VideoCard

    video = db.session.get(VideoCard, video_id)
    if video is None:
        return None
    video.learn_state = "done"
    video.to_learn = False
    db.session.commit()
    _refresh_queue_snapshot()
    return video.to_dict()


def learning_queue(user_id: int = 1) -> list[dict]:
    """待学习清单（to_learn=True；queued/learning 都在清单里按加入序）。"""
    from app.models import VideoCard

    rows = (VideoCard.query
            .filter(VideoCard.user_id == user_id, VideoCard.to_learn.is_(True),
                    VideoCard.deleted_at.is_(None))
            .order_by(VideoCard.id).all())
    out = []
    for v in rows:
        d = v.to_dict(with_ai=False)
        d["card_count"] = _card_count(v.id)
        out.append(d)
    return out


def _card_count(video_id: int) -> int:
    """该视频已有学习卡数（清单行「生成学习卡」按钮的提示数据）。"""
    from app.models import StudyCard

    try:
        return StudyCard.query.filter_by(video_id=video_id, status="active").count()
    except Exception:
        return 0


def _refresh_queue_snapshot() -> None:
    """待学习清单快照落 learning/_queue.md（容错不阻断）。"""
    try:
        from app.models import VideoCard
        from app.services import library_learning

        rows = (VideoCard.query.filter(VideoCard.to_learn.is_(True),
                                       VideoCard.deleted_at.is_(None))
                .order_by(VideoCard.id).all())
        library_learning.refresh_queue(rows)
    except Exception as exc:
        logger.warning("待学习清单快照刷新失败（不阻断）：%s", exc)


def maybe_auto_generate(video_id: int, user_id: int = 1) -> dict:
    """入库自动生成学习卡钩子（study_auto_generate 开关；全容错绝不抛）。

    接线位：api/videos.py set_kb 成 included 后调用（video_service 不动）。
    """
    try:
        flag = (_settings("study_auto_generate", "0") or "0").strip().lower()
        if flag not in ("1", "true", "on", "yes"):
            return {"ok": True, "skipped": True, "msg": "auto_generate 未开启"}
        result = generate_for_video(video_id, user_id)
        return result
    except Exception as exc:
        logger.warning("自动生成学习卡失败（不阻断入库）：video=%s %s", video_id, exc)
        return {"ok": False, "msg": f"自动生成学习卡失败：{str(exc)[:80]}"}


# ---- R4.3 出题质量门（audit）与判分 ----


def audit_quiz(items: list[dict], chunk_texts: dict[int, str],
               video=None, chunks: list | None = None,
               max_cards: int = 0) -> tuple[list[dict], dict]:
    """出题质量门（R4.3）：引用覆盖率检查 + 重复题过滤 + 不足补摘录卡。

    规则：①每题必须带 evidence 且 quote 是原文子串（无引用/幻觉引用一律拒收）
         ②重复题（front 归一）过滤
         ③通过数 < max_cards 且给了 video/chunks → 摘录卡补足（0 LLM 降级）
    返回 (accepted, stats)；stats 含 rejected_no_evidence/rejected_bad_quote/
    rejected_dup/coverage。
    """
    accepted: list[dict] = []
    seen: set[str] = set()
    no_ev = bad_q = dup = 0
    for p in items or []:
        ev = p.get("evidence") or []
        if not ev:
            no_ev += 1
            continue
        quote_ok = False
        for e in ev:
            cid = e.get("chunk_id")
            quote = _norm_quote(e.get("quote") or "")
            if not quote:
                continue
            if cid in chunk_texts and quote in _norm_quote(chunk_texts[cid]):
                quote_ok = True
            elif cid not in chunk_texts:
                quote_ok = True  # 无从校验（chunk 不在本批）时不误杀
        if not quote_ok:
            bad_q += 1
            continue
        key = _norm_quote(p.get("front") or "")[:60]
        if key in seen:
            dup += 1
            continue
        seen.add(key)
        accepted.append(p)
    total = len(items or [])
    coverage = len(accepted) / total if total else 1.0
    if max_cards and video is not None and len(accepted) < max_cards:
        for p in _excerpt_cards(video, chunks or [], max_cards):
            if len(accepted) >= max_cards:
                break
            key = _norm_quote(p.get("front") or "")[:60]
            if key in seen:
                continue
            seen.add(key)
            accepted.append(p)
    return accepted, {"total": total, "accepted": len(accepted),
                      "rejected_no_evidence": no_ev, "rejected_bad_quote": bad_q,
                      "rejected_dup": dup, "coverage": coverage}


def _norm_answer(s: str) -> str:
    """答案归一化（空白/全半角/大小写）用于比对。"""
    s = (s or "").strip().lower()
    s = re.sub(r"\s+", "", s)
    s = s.replace("，", ",").replace("。", ".").replace("：", ":")
    return s


def _grade_short(user_answer: str, expected: str) -> bool:
    """简答判分（简单可靠优先）：expected 字符 bigram 在答案中的覆盖率 ≥0.5 判对。

    不引 LLM（判分要稳要快）；LLM 判分作为扩展点保留（见 grade_answers 注释）。
    """
    exp = _norm_answer(expected)
    usr = _norm_answer(user_answer)
    if not exp or not usr:
        return False
    if exp in usr or usr in exp:
        return True
    grams = {exp[i:i + 2] for i in range(len(exp) - 1)} or {exp}
    hit = sum(1 for g in grams if g in usr)
    return hit / len(grams) >= 0.5


def grade_answers(cards: list, answers: list) -> dict:
    """答题判分：MCQ 对 answer_index；填空归一比对；简答 bigram 覆盖率。

    cards — StudyCard 列表（或 to_dict 形状的 dict）；answers — [{card_id, answer}]。
    返回 {results, correct, wrong, total, score_text, wrong_items}。
    """
    # R4.4 P1-3：键类型兼容——摘录卡临时 id 是 "ex-{n}" 字符串、数字 id 可能被
    # 前端序列化成字符串，快照 id 与答案 card_id 需跨 int/str 对齐（各登记两键）
    ans_map = {}
    for a in (answers or []):
        val = a.get("answer") if a.get("answer") is not None else ""
        key = a.get("card_id")
        ans_map[key] = val
        ans_map[str(key)] = val
    results = []
    wrong_items = []
    correct = 0
    for c in cards:
        d = c.to_dict() if hasattr(c, "to_dict") else dict(c)
        cid = d.get("id")
        user_ans = ans_map.get(cid)
        if user_ans is None:
            user_ans = ans_map.get(str(cid), "")
        ctype = d.get("card_type") or "cloze"
        if ctype == "mcq":
            try:
                is_ok = int(user_ans) == int(d.get("answer_index"))
            except (TypeError, ValueError):
                logger.debug("MCQ 答案非下标（按未答错处理）")
                is_ok = False
        elif ctype == "short":
            is_ok = _grade_short(str(user_ans), str(d.get("back") or ""))
        else:  # cloze：归一后包含即对
            exp = _norm_answer(str(d.get("back") or ""))
            usr = _norm_answer(str(user_ans))
            is_ok = bool(exp) and (exp in usr or usr == exp)
        if is_ok:
            correct += 1
        else:
            wrong_items.append({
                "card_id": cid, "front": d.get("front"),
                "user_answer": str(user_ans), "correct_answer": d.get("back"),
                "evidence": d.get("evidence") or [],
            })
        results.append({"card_id": cid, "card_type": ctype, "front": d.get("front"),
                        "user_answer": str(user_ans), "correct_answer": d.get("back"),
                        "explanation": d.get("explanation", ""),
                        "options": d.get("options") or [],
                        "answer_index": d.get("answer_index"),
                        "evidence": d.get("evidence") or [],
                        "correct": is_ok})
    total = len(results)
    return {"results": results, "correct": correct, "wrong": total - correct,
            "total": total, "score_text": f"{correct}/{total}", "wrong_items": wrong_items}
