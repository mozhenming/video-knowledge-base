# -*- coding: utf-8 -*-
"""
用户模型

职责：本地登录账号（PRD 4.4 user 表；M1 单用户模式，user_id 恒为 1）。
密码存储：werkzeug 单向哈希（generate_password_hash / check_password_hash），
     登录只比对不可还原——比 Fernet 可逆加密更安全（已与用户确认的决策）。
"""
from __future__ import annotations

from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


class User(UserMixin, db.Model):
    """用户表：本地 admin 账号。"""

    __tablename__ = "user"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    # 口令哈希（werkzeug scrypt/pbkdf2），绝非明文也非可逆密文
    password_hash = db.Column(db.String(256), nullable=False)
    nickname = db.Column(db.String(64), nullable=True)
    role = db.Column(db.String(16), default="admin")  # admin（M3 前仅此角色）
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def set_password(self, raw_password: str) -> None:
        """设置密码：明文 → werkzeug 哈希存储。

        参数：raw_password — 用户输入的明文密码
        """
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        """校验密码（仅比对，不还原）。

        参数：raw_password — 待校验明文
        返回：bool 是否匹配
        """
        return check_password_hash(self.password_hash, raw_password)

    def to_dict(self) -> dict:
        """序列化（绝不输出 password_hash）。"""
        return {
            "id": self.id,
            "username": self.username,
            "nickname": self.nickname or self.username,
            "role": self.role,
        }
