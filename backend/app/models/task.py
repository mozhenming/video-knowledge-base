# -*- coding: utf-8 -*-
"""
采集任务模型

职责：整夹/单条/健康检查任务的运行记录与断点状态（PRD 4.4 collect_task）。
断点续采核心：cursor_state JSON 持久化游标与已处理 aweme_id 列表——
     任务暂停（如 Cookie 失效）后 resume 从断点继续，不重复采集（PRD 8 可用性）。
"""
from __future__ import annotations

from datetime import datetime

from app.extensions import db


class CollectTask(db.Model):
    """采集任务表。"""

    __tablename__ = "collect_task"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True)
    account_id = db.Column(db.Integer, db.ForeignKey("douyin_account.id"), nullable=True)
    # collects（整夹）/ manual_one（单条兜底）/ health_check（定时健康检查）
    type = db.Column(db.String(32), default="collects", nullable=False)
    target_name = db.Column(db.String(128), default="")  # 收藏夹名或链接
    # pending / running / paused / success / partial / failed / aborted
    status = db.Column(db.String(16), default="pending", nullable=False, index=True)
    progress = db.Column(db.Integer, default=0)  # 已采集数（PRD：实时进度）
    total_count = db.Column(db.Integer, default=0)
    success_count = db.Column(db.Integer, default=0)
    fail_count = db.Column(db.Integer, default=0)
    # 断点游标 JSON：{"max_cursor":0,"page":1,"done_ids":[...]}
    cursor_state = db.Column(db.Text, default="{}")
    last_error = db.Column(db.Text, nullable=True)
    consecutive_failures = db.Column(db.Integer, default=0)  # 连续失败≥3 中止（防风控）
    # 0.3 录入进度明细（JSON 数组）：[{"title","status","error","category"}]
    # status: queued/parsing/done/failed —— 前端逐条卡片动画数据源
    items_state = db.Column(db.Text, default="[]")
    # v1.5 1.4 状态机 v2 + ETA
    stage = db.Column(db.String(32), default="")   # init/validate/resolve/paging/enrich/finalize
    pause_reason = db.Column(db.String(32), default="")  # user/cookie/risk/quota/shutdown/…
    resume_count = db.Column(db.Integer, default=0)
    ewma_sec_per_item = db.Column(db.Float, nullable=True)  # 单条耗时 EWMA(α=0.2)
    eta_seconds = db.Column(db.Integer, nullable=True)
    eta_confidence = db.Column(db.Float, default=0.0)  # min(1, samples/20)
    ewma_samples = db.Column(db.Integer, default=0)
    # v1.6.3 转写链（I2）：整夹采集逐条本地 ASR 转写开关（1=开；发起时勾选默认开）
    local_asr = db.Column(db.Integer, default=0)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def to_dict(self) -> dict:
        """序列化（任务进度面板）。"""
        import json

        try:
            cursor = json.loads(self.cursor_state or "{}")
        except json.JSONDecodeError:
            cursor = {}
        try:
            items = json.loads(self.items_state or "[]")
        except json.JSONDecodeError:
            items = []
        from app.utils.errors import classify_error

        return {
            "id": self.id,
            "project_id": self.project_id,
            "type": self.type,
            "target_name": self.target_name,
            "status": self.status,
            # P0-1（20261111）：progress 钳位 ≤total（历史虚涨数据的兜底显示）
            "progress": min(self.progress or 0, self.total_count) if (self.total_count or 0) > 0 else (self.progress or 0),
            "total_count": self.total_count,
            "success_count": self.success_count,
            "fail_count": self.fail_count,
            "last_error": self.last_error,
            "error_category": classify_error(self.last_error or ""),  # 0.3 失败分类
            "items": items,  # 0.3/0.4 逐条状态明细
            "summary": cursor.get("summary"),  # 第一轮 A 组 D4：完成汇总（成功/失败数+错误分类）
            "page": cursor.get("page", 0),
            "stage": self.stage or "",
            "pause_reason": self.pause_reason or "",
            "resume_count": self.resume_count or 0,
            "eta_seconds": self.eta_seconds,
            "eta_confidence": round(self.eta_confidence or 0.0, 2),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            # v1.6.3 转写链：转写开关 + 「已转写 x/N」进度（从逐条明细聚合，前端徽标用）
            "local_asr": bool(self.local_asr),
            "asr_done": sum(
                1 for it in items
                if isinstance(it, dict) and "已本地转写" in str(it.get("note") or "")
            ),
            "asr_total": sum(1 for it in items if isinstance(it, dict) and it.get("status") == "done"),
        }
