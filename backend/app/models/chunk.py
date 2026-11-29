# -*- coding: utf-8 -*-
"""
知识片段模型

职责：RAG 检索的最小文本单元（PRD 4.4 knowledge_chunk）。
素材优先级（PRD 5.6）：字幕/文案全文 > 平台 AI 总结 > 标题/关键词/AI 摘要
     ——source_type 记录本片段来源，便于审计与重建。
向量：vector_row_id 关联 vec_chunks（sqlite-vec 虚拟表，raw SQL 管理不映射 ORM）；
     embedding_status 跟踪向量化状态，失败可重试。
时间戳：字幕带时间轴时保留 start/end_ts_ms，问答引用可定位视频时间点（AC-5.7-8）。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class KnowledgeChunk(db.Model):
    """知识片段表。"""

    __tablename__ = "knowledge_chunk"

    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(
        db.Integer, db.ForeignKey("video_card.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 冗余 folder_id：混合检索按分类过滤时免 join（移动视频时同步更新）
    folder_id = db.Column(db.Integer, db.ForeignKey("folder.id"), nullable=True, index=True)
    chunk_index = db.Column(db.Integer, default=0)
    content = db.Column(db.Text, nullable=False)
    # subtitle / desc / platform_ai / ai_meta（素材优先级从高到低）
    source_type = db.Column(db.String(16), default="ai_meta", nullable=False)
    start_ts_ms = db.Column(db.Integer, nullable=True)  # 字幕时间轴起点
    end_ts_ms = db.Column(db.Integer, nullable=True)
    # none / pending / done / failed
    embedding_status = db.Column(db.String(16), default="none", nullable=False)
    vector_row_id = db.Column(db.Integer, nullable=True)  # vec_chunks.rowid
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    video = db.relationship("VideoCard", back_populates="chunks")

    def to_dict(self) -> dict:
        """序列化（问答引用来源明细）。"""
        return {
            "id": self.id,
            "video_id": self.video_id,
            "folder_id": self.folder_id,
            "content": self.content,
            "source_type": self.source_type,
            "start_ts_ms": self.start_ts_ms,
        }


class IdentityChunk(db.Model):
    """身份证向量块（评测轮 N16：身份证物理分库）。

    与知识库 KnowledgeChunk/vec_chunks 完全隔离的独立表——素材只取干净字段
    （标题/文案/关键词/AI 总结），**不含字幕与评论**（数据干净优先）；
    每条视频至多一块（identity 检索单表单 chunk_id）。
    向量写 identity_vec、关键词写 identity_fts（均 raw SQL 管理，不映射 ORM）。
    """

    __tablename__ = "identity_chunk"

    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(
        db.Integer, db.ForeignKey("video_card.id", ondelete="CASCADE"), nullable=False,
        unique=True, index=True,
    )
    content = db.Column(db.Text, nullable=False)  # 拼接后的干净素材全文
    # none / pending / done / failed
    embedding_status = db.Column(db.String(16), default="none", nullable=False)
    vector_row_id = db.Column(db.Integer, nullable=True)  # identity_vec.rowid
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "video_id": self.video_id,
            "content": self.content,
            "embedding_status": self.embedding_status,
        }
