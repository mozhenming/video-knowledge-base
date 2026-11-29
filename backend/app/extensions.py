# -*- coding: utf-8 -*-
"""
扩展实例模块

职责：集中创建 Flask 扩展的全局实例（db / login_manager / scheduler），
     避免循环导入；在 create_app 中按需 init_app。
上下游：被全部 models 与 api/tasks 引用。
"""
from __future__ import annotations

from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

# SQLAlchemy 实例：所有模型继承 db.Model
db = SQLAlchemy()

# Flask-Login：会话登录态管理（本地单用户登录）
login_manager = LoginManager()
login_manager.login_view = "auth.login"  # 未登录跳转登录页（API 场景返回 401 由 common 处理）

# APScheduler：异步采集、健康检查、token 报告（在 tasks/scheduler.py 注册 job）
# 延迟初始化：extensions.scheduler 在 create_app 里赋值，避免测试环境副作用
scheduler = None  # type: ignore


def init_scheduler(app):
    """创建并启动 APScheduler 实例（应用工厂调用）。

    参数：app — Flask 应用实例
    返回：APScheduler BackgroundScheduler 实例
    """
    global scheduler
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler(daemon=True, timezone="Asia/Shanghai")
    return scheduler
