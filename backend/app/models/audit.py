# -*- coding: utf-8 -*-
"""
审计日志模型

职责：关键操作留痕（PRD 8 可观测：登录/Cookie 增删/采集/导出/删除/配置变更），
     以及 token 用量汇总（action='token.usage'，支撑成本统计）。
安全：detail 为脱敏 JSON——写入前由 audit_service 过滤敏感键。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class AuditLog(db.Model):
    """审计日志表。"""

    __tablename__ = "audit_log"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=True, index=True)
    # 如 auth.login / cookie.update / task.start / settings.save / export.project / token.usage
    action = db.Column(db.String(64), nullable=False, index=True)
    detail = db.Column(db.Text, default="{}")  # 脱敏 JSON
    ip = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)

    def to_dict(self) -> dict:
        """序列化（审计页展示）。"""
        import json

        try:
            detail = json.loads(self.detail or "{}")
        except json.JSONDecodeError:
            detail = {}
        return {
            "id": self.id,
            "action": self.action,
            "detail": detail,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
