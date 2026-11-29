# -*- coding: utf-8 -*-
"""
调度器任务注册模块

职责：注册 APScheduler 定时任务——视频链接健康检查、token 报告汇总。
为什么用 APScheduler：单机轻量、无需 Redis/Celery 依赖（PRD：APScheduler/Celery 按规模）。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def register_jobs(app, scheduler) -> None:
    """注册全部定时任务（create_app 调用，此时 scheduler 尚未 start）。

    参数：app — Flask 应用（job 内需 app_context 访问 DB）
          scheduler — BackgroundScheduler 实例
    """

    def health_check_job():
        """每 6 小时抽检视频链接状态（正常/失效/私密/下架，PRD 8 可观测）。"""
        with app.app_context():
            try:
                from app.tasks.health_check import run_health_check

                run_health_check()
            except Exception:
                logger.exception("健康检查任务异常")

    def token_report_job():
        """每日 0 点汇总昨日 token 消耗（成本可观测）。"""
        with app.app_context():
            try:
                from app.tasks.token_report import run_token_report

                run_token_report()
            except Exception:
                logger.exception("token 报告任务异常")

    def auto_collect_job():
        """2.7 收藏夹定期增量（每小时 tick 检查到点执行；upsert 幂等不重复入库）。"""
        with app.app_context():
            try:
                from app.services.auto_collect import tick as auto_collect_tick

                auto_collect_tick()
            except Exception:
                logger.exception("定时增量采集异常")

    scheduler.add_job(
        health_check_job, "interval", hours=6, id="health_check", replace_existing=True
    )
    scheduler.add_job(token_report_job, "cron", hour=0, minute=5, id="token_report", replace_existing=True)
    scheduler.add_job(auto_collect_job, "interval", hours=1, id="auto_collect",
                      replace_existing=True)
    logger.info("定时任务已注册：健康检查(6h)、token 报告(每日0:05)、收藏夹增量(每小时 tick)")
