# -*- coding: utf-8 -*-
"""
视频健康检查任务

职责：定时抽检视频链接状态（正常/失效/私密/下架，PRD 8 可观测），标记更新。
设计：单机低频（6h 一次）、抽样不超过 20 条/次，避免风控；mock 模式跳过。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from app.extensions import db
from app.models import VideoCard

logger = logging.getLogger(__name__)

BATCH_SIZE = 20  # 每次抽检上限（低频小批量防风控）


def run_health_check() -> int:
    """抽检最近同步时间最久的正常视频，更新状态。

    返回：本次检查条数
    """
    # Mock 模式不做真实网络检查（演示环境无外网时静默跳过）
    import os

    if os.environ.get("VKB_MOCK", "") == "1":
        logger.info("Mock 模式跳过健康检查")
        return 0

    cutoff = datetime.now() - timedelta(days=7)  # 一周内检查过的跳过
    videos = (
        VideoCard.query.filter(VideoCard.status == "normal")
        # P3 修（20261119）：演示/软删不抽检——演示假 URL 曾每 6h 被 HEAD
        .filter(VideoCard.deleted_at.is_(None))
        .filter(db.or_(VideoCard.is_demo.is_(None), VideoCard.is_demo == 0))
        .filter(db.or_(VideoCard.synced_at.is_(None), VideoCard.synced_at < cutoff))
        .limit(BATCH_SIZE)
        .all()
    )
    if not videos:
        logger.info("健康检查：无到期视频")
        return 0

    import httpx

    checked = 0
    for video in videos:
        if not video.video_url:
            continue
        try:
            # 只读 HEAD/GET 状态码判断（携带浏览器 UA 模拟正常访问，不带 Cookie 不做写操作）
            resp = httpx.head(
                video.video_url,
                timeout=10,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            if resp.status_code == 404:
                video.status = "invalid"
            elif resp.status_code in (401, 403):
                video.status = "private"
            video.synced_at = datetime.now()
            checked += 1
        except Exception as exc:
            logger.warning("健康检查视频 %s 失败：%s", video.aweme_id, exc)
    db.session.commit()
    logger.info("健康检查完成：%s 条", checked)
    return checked
