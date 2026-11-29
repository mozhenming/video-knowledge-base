# -*- coding: utf-8 -*-
"""
轻量数据迁移（v4 条3：给存量库补 is_demo 字段并回填）

职责：SQLite 的 ALTER TABLE 容错补列 + 演示数据回填。
为什么不引 Alembic：单机作品集项目、表少变更少，启动时幂等 ALTER + 回填
     足够；失败不阻断启动（记 warning，功能降级为前缀嗅探判定）。
"""
from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger(__name__)


def run_light_migrations() -> None:
    """执行全部轻量迁移（幂等，可重复启动）。"""
    from app.extensions import db

    _add_column_safe("video_card", "is_demo", "INTEGER DEFAULT 0")
    # C7-3（20261117）：手写笔记占位身份证标记（笔记走导入制→占位 VideoCard+chunk source_type=note）
    _add_column_safe("video_card", "is_note", "INTEGER DEFAULT 0")
    _add_column_safe("project", "is_demo", "INTEGER DEFAULT 0")
    # v5 bug1：分类树按演示/正式两棵视图分离（预置模板树划归演示视图）
    _add_column_safe("folder", "view_scope", "TEXT DEFAULT 'real'")
    # v6 BUG-3：回收站——记录删除时磁盘目录去向与时间（供还原）
    _add_column_safe("folder", "trash_path", "TEXT")
    _add_column_safe("folder", "trashed_at", "TEXT")
    # 0.3 录入进度明细：每条视频的状态（解析中/入库成功/失败原因），JSON 数组
    _add_column_safe("collect_task", "items_state", "TEXT DEFAULT '[]'")
    # 1.3 知识生命周期：normal/junk/stale（垃圾检索跳过、古早降权标注）
    _add_column_safe("video_card", "knowledge_state", "TEXT DEFAULT 'normal'")
    # 2.3 评论（独立字段不进检索）
    _add_column_safe("video_card", "comments", "TEXT DEFAULT '[]'")
    # 0.5 字幕/ASR 时间轴（引用跳时间点、Timestamp Hit 评测依据）
    _add_column_safe("video_card", "subtitle_segments", "TEXT DEFAULT '[]'")
    # v1.5 1.4 任务状态机 v2 + ETA（EWMA 单条耗时）
    _add_column_safe("collect_task", "stage", "TEXT DEFAULT ''")
    _add_column_safe("collect_task", "pause_reason", "TEXT DEFAULT ''")
    _add_column_safe("collect_task", "resume_count", "INTEGER DEFAULT 0")
    _add_column_safe("collect_task", "ewma_sec_per_item", "REAL")
    _add_column_safe("collect_task", "eta_seconds", "INTEGER")
    _add_column_safe("collect_task", "eta_confidence", "REAL DEFAULT 0")
    _add_column_safe("collect_task", "ewma_samples", "INTEGER DEFAULT 0")
    _add_column_safe("study_schedule", "step", "INTEGER")
    # R4.2 b1：⭐收藏独立标记（与 knowledge_state 正交；检索加权 ×1.3）
    _add_column_safe("video_card", "starred", "INTEGER DEFAULT 0")
    # R4.3 c1：📚待学习独立标记 + 学习状态机（none/queued/learning/done）
    _add_column_safe("video_card", "to_learn", "INTEGER DEFAULT 0")
    _add_column_safe("video_card", "learn_state", "TEXT DEFAULT 'none'")
    # v1.6.3 转写链（I2/AS-0）：整夹采集逐条本地 ASR 转写开关（任务级勾选，默认开）
    _add_column_safe("collect_task", "local_asr", "INTEGER DEFAULT 0")
    _backfill_demo_flags()
    _backfill_folder_scope()


def _backfill_folder_scope() -> None:
    """回填分类视图归属（v5 bug1）。

    规则：预置树节点（附录 C 模板 + 演示视频挂靠）→ demo；
         其余（用户真实自建/磁盘扫描导入）→ real。
    只回填 view_scope 为 NULL 的行（用户显式调整过的不覆盖）。
    """
    from app.extensions import db

    try:
        db.session.execute(
            db.text("UPDATE folder SET view_scope = 'demo' WHERE is_preset = 1 AND view_scope IS NULL")
        )
        db.session.execute(
            db.text("UPDATE folder SET view_scope = 'real' WHERE view_scope IS NULL")
        )
        db.session.commit()
    except Exception as exc:
        logger.warning("分类视图归属回填失败（不阻断启动）：%s", exc)
        db.session.rollback()


def _add_column_safe(table: str, column: str, ddl: str) -> None:
    """ALTER TABLE ADD COLUMN（列已存在则跳过）。

    注意 catch SQLAlchemy 的 OperationalError（它包装 sqlite3 错误，
    不是同一个异常类——只 catch sqlite3.OperationalError 会漏）。
    """
    from app.extensions import db

    try:
        db.session.execute(db.text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        db.session.commit()
        logger.info("迁移：已添加 %s.%s", table, column)
    except Exception as exc:
        # duplicate column 属正常（已迁移过）；其他错误记警告不阻断启动
        if "duplicate column" not in str(exc).lower():
            logger.warning("迁移 %s.%s 失败（不阻断启动）：%s", table, column, exc)
        db.session.rollback()


def _backfill_demo_flags() -> None:
    """回填演示标记（历史 seed/mock 数据没有字段，按前缀识别）。"""
    from app.extensions import db

    try:
        db.session.execute(
            db.text(
                "UPDATE video_card SET is_demo = 1 "
                "WHERE (aweme_id LIKE 'demo%' OR aweme_id LIKE 'mock%') "
                "AND (is_demo IS NULL OR is_demo = 0)"
            )
        )
        db.session.execute(
            db.text(
                "UPDATE project SET is_demo = 1 "
                "WHERE source_collects_id LIKE 'demo%' "
                "AND (is_demo IS NULL OR is_demo = 0)"
            )
        )
        db.session.commit()
    except Exception as exc:
        logger.warning("演示标记回填失败（不阻断启动）：%s", exc)
        db.session.rollback()
