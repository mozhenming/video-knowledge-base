"""
状态统计服务（PRD 8 可观测 + 借鉴增强 C 健康审计）

职责：概览统计（采集成功率/Cookie 状态/问答命中率/token 消耗）与
     知识库体检（孤立视频/字段缺失/失效链接/未向量化积压/知识页过期——对标 Lint）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import func

from app.extensions import db
from app.models import (
    AuditLog,
    CollectTask,
    DouyinAccount,
    QARecord,
    SearchRecord,
    VideoCard,
    WikiPage,
)

logger = logging.getLogger(__name__)

def overview() -> dict:
    """全局概览（状态页顶部）。"""
    # Cookie 状态
    account = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
    cookie = {
        "configured": account is not None,
        "status": account.cookie_status if account else "missing",  # 审查#4：英文枚举对齐全站口径（中文串会让前端 statusText 落「未知」兜底）
        "last_checked_at": account.last_checked_at.isoformat() if account and account.last_checked_at else None,
    }
    # 采集成功率（近 7 天完成任务）
    week_ago = datetime.now() - timedelta(days=7)
    tasks = CollectTask.query.filter(
        CollectTask.user_id == 1, CollectTask.started_at >= week_ago,
        CollectTask.status.in_(["success", "partial", "failed"]),
    ).all()
    total_tasks = len(tasks)
    # P1-2（20261111）：成功率改条目级——任务级只算 status==success 曾把 partial
    # 任务整体排除致 100% 虚高；条目级=Σsuccess_count/Σtotal_count 如实反映
    success_items = sum((t.success_count or 0) for t in tasks)
    total_items = sum((t.total_count or 0) for t in tasks)
    # 问答命中率（P2 修 20261118）：unanswered_flag 自 v4 语义后恒 0——
    # 待补真源在 UnansweredItem 表，这里同步改口径（此前命中率恒 100%）
    from app.models import UnansweredItem

    total_qa = QARecord.query.filter_by(role="user", user_id=1).count()
    unanswered_qa = UnansweredItem.query.filter_by(user_id=1).count()
    hit_rate = round(max(0.0, 1 - unanswered_qa / total_qa) * 100, 1) if total_qa else None
    # token 消耗（近 30 天）
    month_ago = datetime.now() - timedelta(days=30)
    token_rows = (
        db.session.query(AuditLog.detail)
        .filter(AuditLog.action == "token.usage", AuditLog.created_at >= month_ago)
        .all()
    )
    token_total = 0
    token_by_kind: dict[str, int] = {}
    token_by_model: dict[str, dict] = {}  # v4 条5：按模型分类统计（detail 里 model 一直存着）
    for (d,) in token_rows:
        try:
            detail = json.loads(d or "{}")
        except json.JSONDecodeError:
            continue
        # v1.8.5 双保险：存量库里可能有 20261118 误脱敏的 '***'（非数字）——
        # or 0 只防 None 不防字符串，isdigit 闸门统一防御（脏数据按 0 计不炸整轮）
        _raw = str(detail.get("tokens") or "").strip()
        t = int(_raw) if _raw.isdigit() else 0
        token_total += t
        k = detail.get("kind", "unknown")
        token_by_kind[k] = token_by_kind.get(k, 0) + t
        model = detail.get("model") or "未知模型"
        entry = token_by_model.setdefault(model, {"total": 0, "count": 0, "by_kind": {}})
        entry["total"] += t
        entry["count"] += 1
        entry["by_kind"][k] = entry["by_kind"].get(k, 0) + t
    # 视频处理级别分布（借鉴 E：成本分层可视）
    # 报告#6：统计口径全站统一——排除演示与软删数据（与助手 kb_stats 对齐），
    # 桶改为互斥分解（已入知识库/待向量化/仅身份证·未增强/其他）加总=总数；
    # 「已AI增强」为交叉口径（任意入库状态）单独返回键 enriched_cross，
    # 前端以小字展示「已AI增强 N（交叉口径）」——不得计入互斥分解（L9 修正）
    v_base = VideoCard.query.filter_by(user_id=1, deleted_at=None, is_note=0).filter(VideoCard.is_demo.isnot(True))
    level_dist = {
        "已入知识库": v_base.filter(VideoCard.kb_status == "included").count(),
        "待向量化": v_base.filter(VideoCard.kb_status == "pending").count(),
        "仅身份证": v_base.filter(VideoCard.kb_status == "excluded",
                                  VideoCard.enrich_status == "none").count(),
        "其他": v_base.filter(VideoCard.kb_status == "excluded",
                               VideoCard.enrich_status != "none").count(),
    }
    # 兜底校验：三桶外的残留（理论为零——kb_status 全域覆盖）并入「其他」
    level_dist["其他"] = max(0, v_base.count() - sum(
        level_dist[k] for k in ("已入知识库", "待向量化", "仅身份证")))
    enriched_cross = v_base.filter(VideoCard.enrich_status == "done").count()
    return {
        "cookie": cookie,
        "collect": {
            "tasks_7d": total_tasks,
            "success_rate": round(success_items / total_items * 100, 1) if total_items else None,
        },
        "qa": {"total": total_qa, "hit_rate": hit_rate},
        "token_30d": {"total": token_total, "by_kind": token_by_kind, "by_model": token_by_model},
        "videos": {
            "total": v_base.count(),
            "levels": level_dist,
            "enriched_cross": enriched_cross,
        },
        "search_records": SearchRecord.query.filter_by(user_id=1).count(),
    }


def daily_activity(days: int = 91) -> dict:
    """按日入库活动（视觉样张 05A 趋势线 / 10D 热力日历数据源，只读）。

    口径与 overview.v_base 对齐：排除软删/笔记/演示数据；
    缺日补零，返回完整日序列供前端直绘。
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        logger.debug("stats days 参数非法回落 91")
        days = 91
    days = max(1, min(120, days))
    since = datetime.now() - timedelta(days=days)
    rows = (
        db.session.query(func.date(VideoCard.collected_at), func.count())
        .filter(
            VideoCard.user_id == 1,
            VideoCard.deleted_at.is_(None),
            VideoCard.is_note == 0,
            VideoCard.is_demo.isnot(True),
            VideoCard.collected_at.isnot(None),
            VideoCard.collected_at >= since,
        )
        .group_by(func.date(VideoCard.collected_at))
        .all()
    )
    by_day = {str(d): int(c) for d, c in rows}
    series = []
    cur = (datetime.now() - timedelta(days=days - 1)).date()
    for _ in range(days):
        ds = cur.isoformat()
        series.append({"date": ds, "count": by_day.get(ds, 0)})
        cur += timedelta(days=1)
    return {"days": days, "series": series, "total": sum(x["count"] for x in series)}


def knowledge_health() -> dict:
    """知识库体检（借鉴增强 C，对标 Lint 一致性检查）。"""
    base = VideoCard.query.filter_by(user_id=1, deleted_at=None, is_note=0).filter(VideoCard.is_demo.isnot(True))  # P3 修（20261119）：体检数字不含演示
    total = base.count()
    # 孤立视频：无标签且未确认分类
    orphan = base.filter(
        VideoCard.folder_status != "confirmed",
        ~VideoCard.tags.any(),
    ).count()
    # AI 字段缺失
    missing_ai = base.filter(
        db.or_(VideoCard.ai_summary == "", VideoCard.ai_summary.is_(None))
    ).count()
    # 失效链接
    invalid = base.filter(VideoCard.status.in_(["invalid", "private", "removed"])).count()
    # 未向量化积压（kb pending）
    pending_kb = base.filter_by(kb_status="pending").count()
    # 待确认分类
    pending_folder = base.filter_by(folder_status="pending").count()
    # 待补清单（P2 修 20261118）：真源 UnansweredItem.status=pending（flag 恒 0 失真）
    from app.models import UnansweredItem

    unanswered = UnansweredItem.query.filter_by(user_id=1, status="pending").count()
    # 知识页覆盖与过期
    wiki_rows = WikiPage.query.filter_by(user_id=1).all()
    stale_folders = []
    for wiki in wiki_rows:
        video_ids = json.loads(wiki.source_video_ids or "[]")
        current_count = VideoCard.query.filter_by(
            folder_id=wiki.folder_id, folder_status="confirmed", deleted_at=None
        ).count()
        if current_count != len(video_ids):
            stale_folders.append({"folder_id": wiki.folder_id, "title": wiki.title})
    return {
        # U-12（20261111）：健康度看板占比（前端环形图/卡片用）
        "dashboard": _health_dashboard(),
        "total_videos": total,
        "orphan_videos": orphan,
        "missing_ai_fields": missing_ai,
        "invalid_videos": invalid,
        "pending_kb": pending_kb,
        "pending_folder": pending_folder,
        "unanswered_questions": unanswered,
        "wiki_stale": stale_folders,
        "suggestions": _suggestions(orphan, missing_ai, pending_folder, pending_kb, unanswered),
    }



def _health_dashboard() -> dict:
    """U-12：健康度占比（待确认分类/未入库/古早/学习进度）。"""
    from app.models import VideoCard

    base = VideoCard.query.filter_by(deleted_at=None, is_note=0).filter(VideoCard.is_demo.isnot(True))
    total = base.count() or 1
    pending = base.filter_by(folder_status="pending").count()
    excluded = base.filter_by(kb_status="excluded").count()
    stale = base.filter_by(knowledge_state="stale").count()
    learned = base.filter(VideoCard.learn_state.in_(["done", "learning"])).count()
    return {
        "total": total,
        "pending_folder_pct": round(pending / total * 100, 1),
        "not_in_kb_pct": round(excluded / total * 100, 1),
        "stale_pct": round(stale / total * 100, 1),
        "learning_pct": round(learned / total * 100, 1),
    }

def _suggestions(orphan, missing_ai, pending_folder, pending_kb, unanswered) -> list[str]:
    """体检修复建议（可执行口径）。"""
    tips = []
    if pending_folder:
        tips.append(f"{pending_folder} 个视频等待确认 AI 分类建议 → 项目看板可批量确认")
    if orphan:
        tips.append(f"{orphan} 个视频既无标签也未确认分类 → 建议尽快归类或打标签")
    if missing_ai:
        tips.append(f"{missing_ai} 个视频缺少 AI 摘要 → 可在看板批量「AI 增强」（消耗 token）")
    if pending_kb:
        tips.append(f"{pending_kb} 个视频待向量化入库 → 确认分类后加入知识库")
    if unanswered:
        tips.append(f"待补清单有 {unanswered} 条未答问题 → 建议补充相关收藏或用智能搜索")
    return tips
