# -*- coding: utf-8 -*-
"""Agent 会话模型（3.2 懒人模式：上下文记忆持久化）。

新表走 db.create_all（首次启动自动建）；不入知识库检索。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class AgentChat(db.Model):
    """agent 对话记录（按 session_id 组会话）。"""

    __tablename__ = "agent_chat"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(64), default="default", nullable=False, index=True)
    role = db.Column(db.String(16), nullable=False)  # user / assistant / tool
    content = db.Column(db.Text, default="")
    meta = db.Column(db.Text, default="{}")  # steps/used_tokens 等
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def to_dict(self) -> dict:
        import json

        # 报告⑯：历史接口带出 meta（steps/used_tokens/estimated_cost/images）——
        # 前端恢复会话时才能重建工具步骤与消耗徽标（此前刷新即丢）
        try:
            meta = json.loads(self.meta or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except (json.JSONDecodeError, TypeError):
            meta = {}
        return {"id": self.id, "role": self.role, "content": self.content,
                "meta": meta,
                "created_at": self.created_at.isoformat(timespec="seconds")}
