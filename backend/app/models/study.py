# -*- coding: utf-8 -*-
"""学习闭环数据模型（v1.5 阶段 2）。

四张表：
- study_card：一张卡一行（front/back/选项/证据），evidence_json 复用 sources 形状
- study_schedule：FSRS 调度状态（一卡一行）；UTC 存储，展示层转本地
- study_review：复习日志（append-only，支持撤销与弱项统计）
- study_generation：出题任务（幂等 + 成本审计，唯一键防重复生成）

设计原则（防"花架子"闭环）：
- 评分必须落 study_review 且 due_at 变化（三问验伪之二）
- 每卡必须能回原视频时间点（evidence_json 带 ts/quote）
- 删除视频时级联清理卡/调度/复习
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class StudyCard(db.Model):
    """学习卡（证据先行：quote 必须是原文子串）。"""

    __tablename__ = "study_card"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video_card.id"), nullable=True, index=True)
    folder_id = db.Column(db.Integer, nullable=True, index=True)
    chunk_id = db.Column(db.Integer, nullable=True)
    card_type = db.Column(db.String(16), default="cloze")  # cloze/mcq/short
    front = db.Column(db.Text, default="")   # 题干
    back = db.Column(db.Text, default="")    # 答案/填空答案
    options_json = db.Column(db.Text, default="[]")   # MCQ 选项（JSON 数组）
    answer_index = db.Column(db.Integer, nullable=True)  # MCQ 正确项
    explanation = db.Column(db.Text, default="")
    # 证据：[{"video_id","chunk_id","quote","start_ms","end_ms","source_type"}]
    evidence_json = db.Column(db.Text, default="[]")
    source_hash = db.Column(db.String(64), default="")   # 生成时的内容指纹（防重复）
    prompt_version = db.Column(db.String(16), default="")
    model = db.Column(db.String(64), default="")
    status = db.Column(db.String(16), default="active")  # active/suspended/deleted
    flags_json = db.Column(db.Text, default="[]")  # flag 原因码列表
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    schedule = db.relationship("StudySchedule", back_populates="card",
                               uselist=False, cascade="all, delete-orphan")
    reviews = db.relationship("StudyReview", back_populates="card",
                              cascade="all, delete-orphan")

    def to_dict(self) -> dict:
        import json

        def _load(s, d):
            try:
                v = json.loads(s or "")
                return v if isinstance(v, d) else (d() if callable(d) else d)
            except (json.JSONDecodeError, TypeError):
                return d() if callable(d) else d

        return {
            "id": self.id, "video_id": self.video_id, "folder_id": self.folder_id,
            "card_type": self.card_type, "front": self.front, "back": self.back,
            "options": _load(self.options_json, list),
            "answer_index": self.answer_index,
            "explanation": self.explanation,
            "evidence": _load(self.evidence_json, list),
            "status": self.status,
            "flags": _load(self.flags_json, list),
        }


class StudySchedule(db.Model):
    """FSRS 调度状态（一卡一行；due_at 存 UTC）。"""

    __tablename__ = "study_schedule"

    id = db.Column(db.Integer, primary_key=True)
    card_id = db.Column(db.Integer, db.ForeignKey("study_card.id"),
                        nullable=False, unique=True, index=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    state = db.Column(db.String(16), default="new")  # new/learning/review/relearning
    due_at = db.Column(db.DateTime, nullable=True, index=True)
    stability = db.Column(db.Float, nullable=True)
    difficulty = db.Column(db.Float, nullable=True)
    step = db.Column(db.Integer, nullable=True)  # FSRS 学习步（P0 修复：不持久化会致 relearning 卡死）
    reps = db.Column(db.Integer, default=0)
    lapses = db.Column(db.Integer, default=0)
    last_review_at = db.Column(db.DateTime, nullable=True)
    last_rating = db.Column(db.String(8), default="")  # again/hard/good/easy
    scheduler_version = db.Column(db.String(8), default="fsrs6")
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    card = db.relationship("StudyCard", back_populates="schedule")


class StudyReview(db.Model):
    """复习日志（append-only；撤销=置 undone_at）。"""

    __tablename__ = "study_review"

    id = db.Column(db.Integer, primary_key=True)
    card_id = db.Column(db.Integer, db.ForeignKey("study_card.id"),
                        nullable=False, index=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    session_id = db.Column(db.String(32), default="")
    rating = db.Column(db.String(8), default="")   # again/hard/good/easy
    reviewed_at = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)
    elapsed_ms = db.Column(db.Integer, default=0)
    scheduled_days = db.Column(db.Float, nullable=True)
    scheduled_due_at = db.Column(db.DateTime, nullable=True)
    stability_before = db.Column(db.Float, nullable=True)
    stability_after = db.Column(db.Float, nullable=True)
    difficulty_before = db.Column(db.Float, nullable=True)
    difficulty_after = db.Column(db.Float, nullable=True)
    retrievability = db.Column(db.Float, nullable=True)
    answer_text = db.Column(db.Text, default="")
    is_correct = db.Column(db.Integer, nullable=True)  # 1/0/None（简答自评）
    undone_at = db.Column(db.DateTime, nullable=True)

    card = db.relationship("StudyCard", back_populates="reviews")


class StudyGeneration(db.Model):
    """出题任务（幂等：同 video+source_hash+prompt_version+model 不重复生成）。"""

    __tablename__ = "study_generation"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    video_id = db.Column(db.Integer, nullable=True, index=True)
    folder_id = db.Column(db.Integer, nullable=True)
    source_type = db.Column(db.String(16), default="video")  # video/wiki
    source_hash = db.Column(db.String(64), default="")
    prompt_version = db.Column(db.String(16), default="")
    model = db.Column(db.String(64), default="")
    status = db.Column(db.String(16), default="pending")  # pending/running/done/failed
    card_count = db.Column(db.Integer, default=0)
    validation_fail_count = db.Column(db.Integer, default=0)
    prompt_tokens = db.Column(db.Integer, default=0)
    completion_tokens = db.Column(db.Integer, default=0)
    error = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    finished_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint("video_id", "source_hash", "prompt_version", "model",
                            name="uk_study_gen"),
    )


class StudyChatSession(db.Model):
    """学习会话（R4.3：复习老师按身份证组织的一次系统学习）。

    阶段机 stage：lecturing=讲解/答疑中 → quiz_pending=已学习完毕待出题
    → quizzing=答题中 → finished=本次学习结束。
    """

    __tablename__ = "study_chat_session"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video_card.id"), nullable=False, index=True)
    difficulty = db.Column(db.String(16), default="beginner")  # beginner/intermediate/advanced
    stage = db.Column(db.String(16), default="lecturing", nullable=False)
    quiz_json = db.Column(db.Text, default="[]")  # 本次测验题目快照（含判分依据）
    score_json = db.Column(db.Text, default="{}")  # 判分结果（对错/得分/错题摘要）
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    finished_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self) -> dict:
        import json

        def _load(s, d):
            try:
                v = json.loads(s or "")
                return v if isinstance(v, d) else (d() if callable(d) else d)
            except (json.JSONDecodeError, TypeError):
                return d() if callable(d) else d

        return {
            "session_id": self.session_id, "video_id": self.video_id,
            "difficulty": self.difficulty, "stage": self.stage,
            "quiz": _load(self.quiz_json, list),
            "score": _load(self.score_json, dict),
            "created_at": self.created_at.isoformat(timespec="seconds") if self.created_at else None,
            "finished_at": self.finished_at.isoformat(timespec="seconds") if self.finished_at else None,
        }


class StudyChatMessage(db.Model):
    """学习会话消息（append-only；role=user/assistant/system）。"""

    __tablename__ = "study_chat_message"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(32), nullable=False, index=True)
    role = db.Column(db.String(16), nullable=False)  # user / assistant / system
    content = db.Column(db.Text, default="")
    kind = db.Column(db.String(16), default="chat")  # opening/chat/quiz/grade/finish
    meta = db.Column(db.Text, default="{}")
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "role": self.role, "content": self.content,
                "kind": self.kind, "meta": self.meta,
                "created_at": self.created_at.isoformat(timespec="seconds")}
