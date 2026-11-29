# -*- coding: utf-8 -*-
"""
采集项目模型

职责：一次收藏夹整夹采集或一个学习主题 = 一个项目（PRD 4.4 project），
     是项目管理文档（看板）与导出的数据顶层单元。
约束：同一 (user, platform, source_collects_id) 重复采集归入同一项目（增量更新）；
     mode='theme' 的手动主题项目不参与该唯一约束。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class Project(db.Model):
    """采集项目表。"""

    __tablename__ = "project"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(128), nullable=False)
    platform = db.Column(db.String(16), default="douyin", nullable=False)
    source_collects_name = db.Column(db.String(128), nullable=True)  # 来源收藏夹名
    source_collects_id = db.Column(db.String(64), nullable=True, index=True)
    source_url = db.Column(db.String(512), nullable=True)
    # collects（整夹采集）/ manual（单条兜底）/ search_import（功能2入库）/ theme（手动主题）
    mode = db.Column(db.String(16), default="collects", nullable=False)
    video_count = db.Column(db.Integer, default=0)
    # draft / running / completed / partial / failed
    status = db.Column(db.String(16), default="draft", nullable=False)
    last_sync_at = db.Column(db.DateTime, nullable=True)
    note = db.Column(db.Text, nullable=True)
    is_demo = db.Column(db.Integer, default=0)  # v4 条3/7：演示资料标记
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    # 关系（lazy='selectin'：看板查询时一次性带出，避免 N+1）
    videos = db.relationship("VideoCard", back_populates="project", lazy="selectin")

    def to_dict(self, with_health: bool = False) -> dict:
        """序列化（看板顶部项目信息四要素：来源名/链接/采集时间/视频数）。"""
        data = {
            "id": self.id,
            "name": self.name,
            "platform": self.platform,
            "source_collects_name": self.source_collects_name,
            "source_collects_id": self.source_collects_id,
            "source_url": self.source_url,
            "mode": self.mode,
            "video_count": self.video_count,
            "status": self.status,
            "last_sync_at": self.last_sync_at.isoformat() if self.last_sync_at else None,
            "note": self.note,
            "is_demo": bool(self.is_demo),  # 前端显示「演示」角标
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        return data
