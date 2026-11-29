# -*- coding: utf-8 -*-
"""
分类知识页模型（借鉴增强 A：对标有道云笔记 LLM Wiki「编译一次、持续维护」）

职责：每个分类文件夹可有一篇 LLM 预编译综述页——该分类下全部视频的
     结构化知识（要点/实体/概念/对比），每条结论带来源视频引用。
价值：问答时「知识页综述 + 实时检索片段」混合，减少纯检索的碎片感；
     source_video_ids 记录编译时的视频集合，用于判断过期（视频集变化才重编译，省 token）。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class WikiPage(db.Model):
    """分类知识页表（一个 folder 一篇）。"""

    __tablename__ = "wiki_page"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    folder_id = db.Column(
        db.Integer, db.ForeignKey("folder.id"), nullable=False, index=True, unique=True
    )
    title = db.Column(db.String(128), default="")
    content_md = db.Column(db.Text, default="")  # Markdown 综述正文
    # 编译时纳入的视频 ID 列表 JSON（变更检测用）
    source_video_ids = db.Column(db.Text, default="[]")
    # 内容哈希：视频集 hash 一致则跳过重编译（缓存优先，省 token）
    source_hash = db.Column(db.String(64), default="")
    # 追加归档段落（借鉴增强 B：问答结论 archive 追加到 content_md 尾部归档区）
    archived_md = db.Column(db.Text, default="")
    version = db.Column(db.Integer, default=1)
    compiled_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    folder = db.relationship("Folder", lazy="selectin")

    def to_dict(self, with_content: bool = True) -> dict:
        """序列化。"""
        import json

        data = {
            "id": self.id,
            "folder_id": self.folder_id,
            "folder_path": self.folder.path if self.folder else None,
            "title": self.title,
            "version": self.version,
            "compiled_at": self.compiled_at.isoformat() if self.compiled_at else None,
        }
        if with_content:
            data["content_md"] = self.content_md
            data["archived_md"] = self.archived_md
            try:
                data["source_video_ids"] = json.loads(self.source_video_ids or "[]")
            except json.JSONDecodeError:
                data["source_video_ids"] = []
        return data
