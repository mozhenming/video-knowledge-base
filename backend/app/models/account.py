# -*- coding: utf-8 -*-
"""
抖音账号模型（登录态管理）

职责：存抖音账号昵称与加密 Cookie（PRD 4.4 douyin_account）。
     一人可绑多个抖音号；同一时刻仅一条 is_active=1 的账号用于采集。
安全：cookie_cipher 为 Fernet 密文；前端只看 cookie_status/last_checked_at/mask，无明文。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class DouyinAccount(db.Model):
    """抖音账号表：Cookie 加密存储与状态跟踪。"""

    __tablename__ = "douyin_account"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    nickname = db.Column(db.String(128), nullable=True)  # 校验 Cookie 时回填
    sec_uid = db.Column(db.String(128), nullable=True)
    cookie_cipher = db.Column(db.Text, nullable=False)  # Fernet 密文
    # unknown / valid / invalid：每次采集前校验，失效中止任务（AC-5.1-3）
    cookie_status = db.Column(db.String(16), default="unknown", nullable=False)
    last_checked_at = db.Column(db.DateTime, nullable=True)
    source = db.Column(db.String(16), default="manual")  # auto（一键读取）/ manual（手动粘贴）
    is_active = db.Column(db.Integer, default=1)  # 仅一条 active 参与采集
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def to_dict(self, masked: bool = True) -> dict:
        """序列化；masked=True 时 Cookie 只回状态不回内容（PRD 5.1.2 不展示明文）。"""
        return {
            "id": self.id,
            "nickname": self.nickname,
            "sec_uid": self.sec_uid,
            "cookie_status": self.cookie_status,
            "last_checked_at": self.last_checked_at.isoformat() if self.last_checked_at else None,
            "source": self.source,
            "is_active": bool(self.is_active),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            # masked 模式不输出任何 Cookie 相关内容
        }
