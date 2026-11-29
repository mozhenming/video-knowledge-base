# -*- coding: utf-8 -*-
"""
数据模型包

职责：定义 PRD 4.4 全部核心表 + 借鉴增强的 wiki_page 表。
     模型只描述结构与关系，不处理请求/业务逻辑（严格分层）。
上下游：被全部 services/api 引用；create_app 中 db.create_all 建表。

表清单（13 张）：
  user / douyin_account / project / folder / video_card / video_tag /
  collect_task / knowledge_chunk / search_record / qa_record /
  app_setting / audit_log / wiki_page
"""
from app.models.user import User
from app.models.account import DouyinAccount
from app.models.project import Project
from app.models.folder import Folder
from app.models.video import VideoCard, VideoTag
from app.models.task import CollectTask
from app.models.chunk import IdentityChunk, KnowledgeChunk
from app.models.record import SearchRecord, QARecord, UnansweredItem
from app.models.setting import AppSetting
from app.models.audit import AuditLog
from app.models.wiki import WikiPage
from app.models.agent import AgentChat
from app.models.study import (
    StudyCard,
    StudyChatMessage,
    StudyChatSession,
    StudyGeneration,
    StudyReview,
    StudySchedule,
)

__all__ = [
    "User",
    "DouyinAccount",
    "Project",
    "Folder",
    "VideoCard",
    "VideoTag",
    "CollectTask",
    "IdentityChunk",
    "KnowledgeChunk",
    "SearchRecord",
    "QARecord",
    "UnansweredItem",
    "AppSetting",
    "AuditLog",
    "WikiPage",
    "AgentChat",
    "StudyCard",
    "StudySchedule",
    "StudyReview",
    "StudyGeneration",
    "StudyChatSession",
    "StudyChatMessage",
]
