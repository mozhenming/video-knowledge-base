# -*- coding: utf-8 -*-
"""
分类文件夹模型

职责：视频归类树（PRD 4.4 folder，1–3 级层级；附录 C 预置树启动同步入库）。
规则：一个视频主文件夹唯一（folder_id），可另打多标签（video_tag）；
     path 字段冗余存储完整路径（如「大模型/Agent 开发知识」）便于展示与唯一约束。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class Folder(db.Model):
    """分类文件夹表（树形：parent_id 自引用）。"""

    __tablename__ = "folder"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("folder.id"), nullable=True, index=True)
    name = db.Column(db.String(64), nullable=False)
    path = db.Column(db.String(512), nullable=False, index=True)  # 冗余完整路径
    level = db.Column(db.Integer, default=1, nullable=False)  # 1–3 级
    sort_order = db.Column(db.Integer, default=0)
    is_preset = db.Column(db.Integer, default=0)  # 是否来自附录 C 预置树
    is_deleted = db.Column(db.Integer, default=0)  # 软删（合并/删除保护）
    # v5 bug1：视图归属（demo=演示模式视图树 / real=正式模式视图树）。
    # 两棵树分离后演示模式的增删改只影响 demo 树，正式模式互不可见。
    view_scope = db.Column(db.String(8), default="real")
    # 回收站（v6 BUG-3）：删除时磁盘目录移入 _trash/，此处记录去向与时间，
    # 供回收站列表与一键还原使用；未删除时为 NULL。
    trash_path = db.Column(db.Text, nullable=True)
    trashed_at = db.Column(db.String(32), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    # 自引用关系：父→子列表
    children = db.relationship(
        "Folder", backref=db.backref("parent", remote_side=[id]), lazy="selectin"
    )

    def to_dict(self) -> dict:
        """序列化。"""
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "name": self.name,
            "path": self.path,
            "level": self.level,
            "sort_order": self.sort_order,
            "is_preset": bool(self.is_preset),
            "view_scope": self.view_scope or "real",
            "trashed_at": self.trashed_at,
        }
