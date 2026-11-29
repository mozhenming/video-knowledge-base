# -*- coding: utf-8 -*-
"""
搜索记录与问答记录模型

职责：功能2 搜索留痕（search_record）与 RAG 问答留痕（qa_record），
     支撑来源审计、命中率统计与待补清单（PRD 4.4 / 5.7.3）。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class SearchRecord(db.Model):
    """搜索记录表（功能2 多轮收敛用 session_id 关联）。"""

    __tablename__ = "search_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    raw_query = db.Column(db.Text, nullable=False)  # 用户原始需求
    clarify_round = db.Column(db.Integer, default=0)  # 第几轮澄清（0=首轮，≤3）
    keywords_json = db.Column(db.Text, default="[]")  # 实际使用的关键词组（多方向）
    direction = db.Column(db.String(64), nullable=True)  # 方向名（分组展示）
    results_json = db.Column(db.Text, default="[]")  # Top N 快照（含分数与理由）
    top_n = db.Column(db.Integer, default=25)
    session_id = db.Column(db.String(36), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def to_dict(self) -> dict:
        """列表页序列化（不带 results 大字段）。"""
        import json

        try:
            keywords = json.loads(self.keywords_json or "[]")
        except json.JSONDecodeError:
            keywords = []
        return {
            "id": self.id,
            "raw_query": self.raw_query,
            "direction": self.direction,
            "keywords": keywords,
            "clarify_round": self.clarify_round,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UnansweredItem(db.Model):
    """待补清单条目（v4 条4：独立实体，支持编辑/删除/标记已解决）。

    为什么独立建表而非复用 qa_record.unanswered_flag：待补条目是「知识缺口」
    不是「对话消息」——要能改问题文本、标记已解决；qa_record 的 flag 保留作审计痕迹。
    """

    __tablename__ = "unanswered_item"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    question = db.Column(db.Text, nullable=False)
    session_id = db.Column(db.String(36), nullable=True)
    # pending（待补）/ resolved（已解决：用户标记已收藏或已弄清）
    status = db.Column(db.String(16), default="pending", nullable=False, index=True)
    answered_note = db.Column(db.Text, nullable=True)  # 备注（如「已在XX分类补收藏」）
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    resolved_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self) -> dict:
        """序列化。"""
        return {
            "id": self.id,
            "question": self.question,
            "status": self.status,
            "answered_note": self.answered_note,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
        }


class QARecord(db.Model):
    """问答记录表（user/assistant 各一条成对落库；来源明细 JSON 可审计）。"""

    __tablename__ = "qa_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    session_id = db.Column(db.String(36), nullable=False, index=True)  # 会话（前端历史）
    role = db.Column(db.String(8), nullable=False)  # user / assistant
    question = db.Column(db.Text, nullable=True)
    answer = db.Column(db.Text, nullable=True)
    # find_video / knowledge / chitchat（意图三分流结果）
    intent = db.Column(db.String(16), nullable=True)
    # 来源明细：[{"type":"知识库","chunk_id":1,"video_id":2,"ts_ms":...}]（PRD 5.7 来源标注审计）
    sources_json = db.Column(db.Text, default="[]")
    # 命中统计 JSON：{"hits":3,"elapsed_ms":120,"prompt_tokens":...}
    hit_stats = db.Column(db.Text, default="{}")
    # 1 = 未收录/信息不足 → 沉淀待补清单（5.7.3）
    unanswered_flag = db.Column(db.Integer, default=0, index=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def to_dict(self, with_sources: bool = True) -> dict:
        """序列化。"""
        import json

        data = {
            "id": self.id,
            "session_id": self.session_id,
            "role": self.role,
            "question": self.question,
            "answer": self.answer,
            "intent": self.intent,
            "unanswered": bool(self.unanswered_flag),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if with_sources:
            try:
                data["sources"] = json.loads(self.sources_json or "[]")
            except json.JSONDecodeError:
                data["sources"] = []
        # P2 修（20261118）：回放字段（hit_stats 内嵌 videos/options）
        # 三轮扫漏 P2（20261120）：reasoning 同样从 hit_stats 回读——深度思考回放
        try:
            hs = json.loads(self.hit_stats or "{}")
        except json.JSONDecodeError:
            hs = {}
        data["videos"] = hs.get("videos") or []
        data["options"] = hs.get("options") or []
        data["reasoning"] = hs.get("reasoning") or ""
        # BUG-13（20261129）：生成方式回放（⚙0token/🤖LLM 角标——hit_stats 持久化）
        data["generated_by"] = hs.get("generated_by") or ""
        return data
