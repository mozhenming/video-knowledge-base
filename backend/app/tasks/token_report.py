# -*- coding: utf-8 -*-
"""
Token 报告任务

职责：每日汇总昨日 token 消耗（audit_log action=token.usage），写入日志供成本审计。
（前端状态页展示从 audit_log 实时聚合，本任务为每日快照记录。）
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from app.services import audit_service
from app.extensions import db
from app.models import AuditLog

logger = logging.getLogger(__name__)


def run_token_report() -> dict:
    """汇总昨日 token 消耗并落审计日志。

    返回：{"total_tokens": int, "by_kind": {...}}
    """
    since = datetime.now() - timedelta(days=1)
    rows = (
        db.session.query(AuditLog.detail)
        .filter(AuditLog.action == "token.usage")
        .filter(AuditLog.created_at >= since)
        .all()
    )
    total = 0
    by_kind: dict[str, int] = {}
    for (detail_text,) in rows:
        try:
            detail = json.loads(detail_text or "{}")
        except json.JSONDecodeError:
            continue
        tokens = int(detail.get("tokens", 0))
        total += tokens
        kind = detail.get("kind", "unknown")
        by_kind[kind] = by_kind.get(kind, 0) + tokens

    audit_service.log("token.daily_report", {"total_tokens": total, "by_kind": by_kind})
    logger.info("昨日 token 消耗汇总：总计 %s，明细 %s", total, by_kind)
    return {"total_tokens": total, "by_kind": by_kind}
