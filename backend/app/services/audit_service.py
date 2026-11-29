# -*- coding: utf-8 -*-
"""
审计服务

职责：写审计日志（PRD 8 关键操作可审计），detail 自动脱敏敏感键。
上下游：auth/settings/accounts/tasks/export 等服务调用 log()。
"""
from __future__ import annotations

import json
import logging

from app.extensions import db
from app.models import AuditLog

logger = logging.getLogger(__name__)

# detail 中出现这些键名时，值一律替换为 ***（双重保险：与日志过滤器同思路）
_SENSITIVE_KEYS = {"cookie", "api_key", "password", "token", "authorization", "secret"}
# v1.8.5 修（安装实测实锤）：「tokens」含「token」子串被 20261118 的子串匹配误脱敏成 '***'
# 落库 → stats_service.overview 的 int('***') 炸 500（概览页统计全空）。这些是用量计数
# 键而非凭证，排除出脱敏面（含 _tokens 后缀派生：used_tokens/total_tokens 等）。
_SENSITIVE_EXCLUDE = {"tokens", "token_count"}


def _is_sensitive_key(k) -> bool:
    kl = str(k).lower()
    if kl in _SENSITIVE_EXCLUDE or any(kl.endswith("_" + e) for e in _SENSITIVE_EXCLUDE):
        return False
    return any(s in kl for s in _SENSITIVE_KEYS)


def _sanitize(obj):
    """递归脱敏 dict 中的敏感键值。"""
    if isinstance(obj, dict):
        # P1 修（20261118）：精确键名匹配漏 old_password/new_password 等派生键——
        # 改子串匹配（old_password 含 password 即脱敏），与 agent_tools._mask_args 同口径；
        # v1.8.5：计数键（tokens 等）经 _is_sensitive_key 排除，不再误伤
        return {
            k: ("***" if _is_sensitive_key(k)
                else _sanitize(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_sanitize(x) for x in obj]
    return obj


def log(action: str, detail: dict | None = None, user_id: int | None = None, ip: str | None = None) -> None:
    """写一条审计日志（失败不阻断主流程，仅告警）。

    参数：action — 操作标识（如 task.start / cookie.update / settings.save）
          detail — 详情 dict（自动脱敏）
          user_id — 操作用户
          ip — 来源 IP
    """
    try:
        entry = AuditLog(
            user_id=user_id,
            action=action,
            detail=json.dumps(_sanitize(detail or {}), ensure_ascii=False),
            ip=ip,
        )
        db.session.add(entry)
        db.session.commit()
    except Exception as exc:  # 审计失败不能影响业务
        logger.warning("审计日志写入失败：%s", exc)
        db.session.rollback()


def log_token_usage(kind: str, tokens: int, model: str, user_id: int | None = None) -> None:
    """记录一次 token 消耗（成本统计与缓存核算）。

    参数：kind — chat / embed / enrich / score 等
          tokens — 消耗 token 数
          model — 模型名
    """
    log("token.usage", {"kind": kind, "tokens": tokens, "model": model}, user_id=user_id)
