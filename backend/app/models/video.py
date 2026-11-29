# -*- coding: utf-8 -*-
"""
视频身份证与标签模型（核心表）

职责：单个视频的结构化档案（PRD 4.5 字段规范全量落地）；video_tag 为多标签。
去重：(platform, aweme_id) 唯一——重复采集只更新统计与状态（AC-5.2-4）。
处理级别（借鉴增强 E）：
  enrich_status — AI 增强状态（关键词/摘要/分类建议）：none/pending/done/failed
  kb_status     — 知识库状态：excluded（仅身份证）/ pending（待向量化）/ included（已入库）
     用户可自选级别控制 token 成本（仅身份证=零 LLM 调用）。
联动：删除/移动/编辑时由 service 同步更新或删除向量（PRD 5.6）。
"""
from __future__ import annotations

import json
from datetime import datetime

from app.extensions import db


class VideoCard(db.Model):
    """视频身份证表。"""

    __tablename__ = "video_card"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    platform = db.Column(db.String(16), default="douyin", nullable=False)
    aweme_id = db.Column(db.String(32), nullable=False)
    source_collects_id = db.Column(db.String(64), nullable=True)
    source_collects_name = db.Column(db.String(128), nullable=True)  # PRD 4.5：来源收藏夹必填
    # 主分类文件夹（唯一）与 AI 建议（默认待确认 pending，AC-5.5-2）
    folder_id = db.Column(db.Integer, db.ForeignKey("folder.id"), nullable=True, index=True)
    folder_status = db.Column(db.String(16), default="pending")  # pending / confirmed
    folder_suggest_id = db.Column(db.Integer, nullable=True)
    folder_suggest_reason = db.Column(db.Text, nullable=True)
    # ---- PRD 4.5 采集字段 ----
    title = db.Column(db.Text, default="")
    desc_text = db.Column(db.Text, default="")  # 平台文案（视频内容四要素之一）
    author_nickname = db.Column(db.String(128), default="")
    sec_uid = db.Column(db.String(64), nullable=True)
    video_url = db.Column(db.String(512), default="")
    cover_local_path = db.Column(db.String(256), default="")  # 相对 uploads/
    cover_remote_url = db.Column(db.String(512), default="")  # 仅采集期下载用，不外链展示
    # ---- 条件字段（V3 待用户验证可得性；不可得留空不阻断）----
    platform_ai_summary = db.Column(db.Text, nullable=True)  # 平台 AI 文字总结
    subtitle_text = db.Column(db.Text, nullable=True)  # 字幕/文案全文
    # 字幕/ASR 时间轴 JSON：[{"text","start_ms","end_ms"}]（0.5 引用跳时间点依据）
    subtitle_segments = db.Column(db.Text, default="[]")
    # ---- LLM 生成字段 ----
    ai_keywords = db.Column(db.Text, default="[]")  # JSON 数组，5–15 个
    ai_summary = db.Column(db.Text, default="")  # 100–200 字摘要
    # JSON 杂物袋：ai_cache（按 aweme_id 缓存防重复计费）、搜索入库快照等
    ai_extra = db.Column(db.Text, default="{}")
    # 2.3 评论（JSON 数组 [{user,text,likes}]；独立字段不进检索 chunks——防污染可选）
    comments = db.Column(db.Text, default="[]")
    # ---- 统计（PRD 4.5 可选字段，缺失不阻断）----
    digg_count = db.Column(db.Integer, nullable=True)
    collect_count = db.Column(db.Integer, nullable=True)
    comment_count = db.Column(db.Integer, nullable=True)
    play_count = db.Column(db.Integer, nullable=True)
    share_count = db.Column(db.Integer, nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    publish_time = db.Column(db.DateTime, nullable=True)
    # ---- 系统字段 ----
    # normal / invalid（失效）/ private（私密）/ removed（下架）
    status = db.Column(db.String(16), default="normal", nullable=False)
    is_from_search = db.Column(db.Integer, default=0)  # 功能2 一键入库标记
    is_demo = db.Column(db.Integer, default=0)  # v4 条3/7：演示资料标记（seed/mock 产出置 1）
    # C7-3：手写笔记占位身份证（1=笔记导入产物；业务列表过滤 is_note=0）
    is_note = db.Column(db.Integer, default=0)
    # R4.2 b1：⭐收藏独立标记（与垃圾/古早 knowledge_state 正交；检索加权 ×1.3）
    starred = db.Column(db.Boolean, default=False)
    # R4.3 c1：📚待学习独立标记（与⭐收藏互不绑定；进待学习复习清单）
    to_learn = db.Column(db.Boolean, default=False)
    # 学习状态机（视频级，映射 FSRS 语义）：none=无 / queued=待学习 /
    # learning=学习中（进老师界面）/ done=已学完（完毕+答题完成）
    learn_state = db.Column(db.String(16), default="none", nullable=False)
    # 处理级别（借鉴增强 E）
    enrich_status = db.Column(db.String(16), default="none", nullable=False)
    kb_status = db.Column(db.String(16), default="excluded", nullable=False)
    # 1.3 知识生命周期（llmwiki 借鉴）：normal=正常 / junk=垃圾（检索跳过）/ stale=古早（降权+标注）
    knowledge_state = db.Column(db.String(16), default="normal", nullable=False)
    collected_at = db.Column(db.DateTime, default=datetime.now)
    synced_at = db.Column(db.DateTime, nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True)  # 软删

    # 关系
    project = db.relationship("Project", back_populates="videos")
    folder = db.relationship("Folder", lazy="selectin")
    tags = db.relationship("VideoTag", back_populates="video", lazy="selectin", cascade="all, delete-orphan")
    chunks = db.relationship("KnowledgeChunk", back_populates="video", cascade="all, delete-orphan")

    # 全局去重唯一约束（PRD：aweme_id 全局唯一用于去重）
    __table_args__ = (db.UniqueConstraint("platform", "aweme_id", name="uk_video_aweme"),)

    @property
    def keywords_list(self) -> list[str]:
        """ai_keywords JSON → list（读侧便捷属性）。"""
        try:
            return json.loads(self.ai_keywords or "[]")
        except (json.JSONDecodeError, TypeError):
            return []

    @property
    def comments_list(self) -> list:
        """comments JSON → list（2.3，坏 JSON 容错）。"""
        try:
            return json.loads(self.comments or "[]")
        except (json.JSONDecodeError, TypeError):
            return []

    @property
    def subtitle_segments_list(self) -> list[dict]:
        """subtitle_segments JSON → list（0.5 时间轴；坏 JSON 容错为空）。"""
        try:
            data = json.loads(self.subtitle_segments or "[]")
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, TypeError):
            return []

    @property
    def extra_dict(self) -> dict:
        """ai_extra JSON → dict。"""
        try:
            return json.loads(self.ai_extra or "{}")
        except (json.JSONDecodeError, TypeError):
            return {}

    @property
    def brief_desc(self) -> str:
        """简略要素说明（必有非空）：AI 摘要 > 平台官方总结 > 系统规则整理。

        用户需求：身份证必须有要素说明模块，LLM 或官方总结皆可——任何入库状态
        （含未配置模型/增强未跑）都保证有内容可展示。
        """
        if (self.ai_summary or "").strip():
            return self.ai_summary.strip()
        if (self.platform_ai_summary or "").strip():
            return self.platform_ai_summary.strip()
        # 系统整理：主题句（标题去话题标签）+ 前 3 关键词 + 文案前 80 字
        import re as _re

        topic = _re.split(r"\s*#\S*", (self.title or "").strip())[0].strip()
        kws = [k for k in self.keywords_list if k][:3]
        # 报告#16：抖音 desc 是「标题 #话题…」整串——剥话题标签、再去掉开头的
        # 标题重复段后追加（此前 `desc != topic` 恒真，拼出「标题。标题 #话题…」）；
        # 剥完为空（纯话题尾巴）则不追加
        desc_clean = _re.sub(r"\s*#\S*", "", (self.desc_text or "").strip()).strip()
        if topic and desc_clean.startswith(topic):
            desc_clean = desc_clean[len(topic):].strip()
        desc_clean = desc_clean[:80]
        parts = []
        if topic:
            parts.append(topic)
        if kws:
            parts.append("关键词：" + "、".join(kws))
        if desc_clean and desc_clean != topic:
            parts.append(desc_clean)
        return "。".join(parts) if parts else "（暂无素材，可运行 AI 自动填写生成摘要）"

    @property
    def brief_source(self) -> str:
        """要素说明来源：ai=AI 生成 / official=平台官方总结 / system=系统整理。"""
        if (self.ai_summary or "").strip():
            return "ai"
        if (self.platform_ai_summary or "").strip():
            return "official"
        return "system"

    def _suggest_path(self) -> str | None:
        """建议分类路径（延迟导入防循环；查不到回退 None）。"""
        if not self.folder_suggest_id:
            return None
        from app.models.folder import Folder

        f = db.session.get(Folder, self.folder_suggest_id)
        return f.path if f else None

    def to_dict(self, with_ai: bool = True, full_text: bool = False) -> dict:
        """序列化（卡片/详情共用；with_ai=False 时省略 AI 字段用于列表提速）。

        full_text=True 时转写/文案输出全文（详情接口专用）——列表仍截 500 预览防膨胀。
        B-17 修（20261125）：此前卡片/详情共用 500 字预览，详情页「字幕/转写」
        永远只见残卷（用户实测「转写内容严重缺失」现场）。
        """
        data = {
            "id": self.id,
            "project_id": self.project_id,
            "platform": self.platform,
            "aweme_id": self.aweme_id,
            "source_collects_name": self.source_collects_name,
            "folder_id": self.folder_id,
            "folder_path": self.folder.path if self.folder else None,
            "folder_status": self.folder_status,
            # 建议分类必须透出（R4.1 修复：缺此字段致「采纳 AI 建议」按钮与
            # 「建议分类」列的前端链路断，按钮基本不显示）
            "folder_suggest_id": self.folder_suggest_id,
            "folder_suggest_path": self._suggest_path(),
            "folder_suggest_reason": self.folder_suggest_reason,
            "title": self.title,
            "desc_text": (self.desc_text or "") if full_text else (self.desc_text or "")[:500],
            # I6：转写/文案全文预览（截 500 防列表接口膨胀；详情传 full_text=True 看全文）
            "subtitle_text": (self.subtitle_text or "") if full_text else (self.subtitle_text or "")[:500],
            "author_nickname": self.author_nickname,
            "video_url": self.video_url,
            "cover_url": f"/api/files/covers/{self.cover_local_path.split('/')[-1]}"
            if self.cover_local_path
            else None,
            "digg_count": self.digg_count,
            "collect_count": self.collect_count,
            "comment_count": self.comment_count,
            "duration_ms": self.duration_ms,
            "publish_time": self.publish_time.isoformat() if self.publish_time else None,
            "status": self.status,
            "enrich_status": self.enrich_status,
            "brief_desc": self.brief_desc,
            "brief_source": self.brief_source,
            "kb_status": self.kb_status,
            "knowledge_state": self.knowledge_state,  # 1.3：normal/junk/stale
            "starred": bool(self.starred),  # R4.2 b1：⭐收藏独立标记
            "to_learn": bool(self.to_learn),  # R4.3 c1：📚待学习独立标记
            "learn_state": self.learn_state or "none",  # 学习状态机：none/queued/learning/done
            "comments": self.comments_list,  # 2.3
            "is_demo": bool(self.is_demo),  # 前端显示「演示」角标
            "tags": [t.tag for t in self.tags],
            "collected_at": self.collected_at.isoformat() if self.collected_at else None,
        }
        if with_ai:
            data.update(
                {
                    "ai_keywords": self.keywords_list,
                    "ai_summary": self.ai_summary,
                    "platform_ai_summary": self.platform_ai_summary,
                }
            )
        return data


class VideoTag(db.Model):
    """视频标签表（多标签交叉检索，与主文件夹区分）。"""

    __tablename__ = "video_tag"

    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(
        db.Integer, db.ForeignKey("video_card.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tag = db.Column(db.String(64), nullable=False, index=True)

    video = db.relationship("VideoCard", back_populates="tags")

    __table_args__ = (db.UniqueConstraint("video_id", "tag", name="uk_video_tag"),)
