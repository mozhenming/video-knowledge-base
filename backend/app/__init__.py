# -*- coding: utf-8 -*-
"""
应用工厂模块

职责：create_app() 创建 Flask 应用——加载配置、初始化扩展、建向量表、
     注册全部蓝图与静态托管、首启种子（admin 账号）。
上下游：run.py 与 scripts/init_db.py 调用；是后端唯一组装点（路由不写 SQL 的前提）。
"""
from __future__ import annotations

import logging

from flask import Flask, send_from_directory

from app.config import Config, FRONTEND_DIST
from app.extensions import db, init_scheduler, login_manager
from app.utils.logging_setup import setup_logging

__version__ = "1.8.7"  # 1.8.7 = 20261124 全量测试修复封包轮（deep-test 全量+压力+供应商矩阵：8+6 bug 全清——B-01 门禁债/B-02 安装器假选项/B-03 f2 打包/B-04 GBK 兜底/B-05 yt-dlp frozen 双处/B-06 MCP context 双处/B-07 采集限时/B-10 mock 属性/B-12 缺口明细/B-13 vision 降级/B-14 转写 context+意图分类/Emb 切换 UX/guard 文案；pytest 632×N 全绿）；1.8.6 = 20261120 全链路真实测试+七项挂账+六真 bug 修复+两轮审核+封包轮；1.8.5 = 20261119 前端 UI 全量治理轮（样张库选型落地：登录页光晕浅色/统计卡图标块/状态枚举全站中文映射/导航分组/横幅高度根治/搜索框自适应/设置页 label 统一+说明收拢/emoji 全清+AppIcon 体系/tokens 设计令牌/鲸鱼娘品牌资产入库落地）；1.8.4 = 20261118 二轮修复（agent 三档权限+P2 体验批+构建链重构）；1.8.3 = 20261118 从零安装测试+三路安全审计修复轮（向量链三层根修/changelog 路径根修/安全收口 P1×2+P2×7/wikilink 双链复活/前端加固，pytest 587×2 全绿）；1.8.1 = 20261116 全量修复轮：bug 清单一至十一批全收口（条 1-9+N1-N40+O1-O6）+三轮代码审核（发现即修）+UI 排布重设计+评测调优复验；1.8.0 = 20261115 三档链路审计修复+三合一总结+GPU+图谱可视化；1.7.1 = 20261115 转写引擎顺序可调（asr_engine_chain 四档）+Diarize 前缀清洗+AI 质量评测轮

logger = logging.getLogger(__name__)


def create_app(config_class: type[Config] = Config) -> Flask:
    """创建并配置 Flask 应用。

    参数：config_class — 配置类（测试可注入）
    返回：Flask 实例
    """
    setup_logging()
    app = Flask(__name__, static_folder=None)  # 静态托管手动接管（SPA fallback）
    app.config.from_object(config_class)
    config_class.init_app(app)
    from app.config import apply_tempdir_redirect

    apply_tempdir_redirect()  # C 盘红线：tempfile/jieba 全部改道项目内 video/_temp/

    # ---- 扩展初始化 ----
    db.init_app(app)
    login_manager.init_app(app)

    # 未登录访问受保护页面/接口的处理：API 返回 JSON 401（而非重定向 HTML）
    @login_manager.unauthorized_handler
    def _unauthorized():
        from flask import jsonify

        return jsonify({"code": 401, "data": None, "msg": "请先登录"}), 401

    from app.models import User

    @login_manager.user_loader
    def load_user(user_id: str):
        """Flask-Login 回调：按 id 加载用户（单用户模式恒为 1）。"""
        return db.session.get(User, int(user_id))

    # ---- 建表 + 向量表（幂等）----
    with app.app_context():
        from app import models  # noqa: F401  导入触发全部模型注册
        from app.services import folder_service, vector_store
        from app.services.bootstrap import ensure_admin

        # 0.6b：待恢复备份包（上次导入后重启）——必须在任何 SQL 之前做文件级覆盖
        try:
            from app.services.backup_service import run_pending_restore

            _restore_report = run_pending_restore()
            if _restore_report:
                logger.info("备份文件恢复完成：%s（向量稍后重建）", _restore_report)
        except Exception as exc:
            logger.warning("备份恢复失败（不影响启动）：%s", exc)
        db.create_all()
        # 建表维度跟随设置 emb_dims（配了真实找料模型就按它的维度建，缺省才用默认）——
        # 建表后再换模型走「一键重建」做维度迁移（rebuild_service；全量测试第一遍教训）
        dims = int(app.config.get("EMB_DIMS", vector_store.DEFAULT_DIMS))
        try:
            from app.services import settings_service

            dims = int(settings_service.get("emb_dims") or 0) or dims
        except Exception as exc:
            logger.debug("emb_dims 不可用，用默认维度 %s：%s", dims, exc)
        # 全新安装修复（20261118）：本地模型就位时表维度跟随本地模型实际输出——
        # 此前只跟 emb_dims 设置（默认 1536），内置 640 维本地模型的首启种子向量
        # 全部写入失败且 need_rebuild 空表跳过 → 语义检索开箱即坏（静默降级关键词）
        try:
            from app.services import model_scan

            target = model_scan.current_embedding_target()
            if target.get("kind") == "local" and target.get("dims"):
                if dims != int(target["dims"]):
                    logger.info("向量建表维度跟随本地模型：%s → %s（%s）",
                                dims, target["dims"], target.get("name", ""))
                dims = int(target["dims"])
        except Exception as exc:
            logger.debug("本地模型维度探测失败，按 emb_dims 建表：%s", exc)
        vector_store.init_vector_tables(dims)
        from app.services.migrate import run_light_migrations

        run_light_migrations()  # v4 条3：存量库补 is_demo 等轻量迁移（幂等）
        ensure_admin()  # 首启种子：admin/admin123
        folder_service.sync_preset_tree()  # 附录 C 预置树幂等同步（demo 视图树）
        folder_service.scan_library_to_real_tree()  # v5 bug1：磁盘已有目录导入正式树（幂等）

        # v9 视频下载策略支撑：首启确保 video/{douyin,bilibili,youtube} 目录存在；
        # 清理模式一被强杀遗留的系统临时 ASR 现场（孤儿，>6h 才动）
        from app.services.storage_service import apply_path_settings
        from app.services.video_store import cleanup_orphan_asr_temps, ensure_default_dirs

        apply_path_settings()  # 0.1：自定义产物路径回放到 config（跨会话持久）
        ensure_default_dirs()
        cleanup_orphan_asr_temps()
        # v1.6.3 G2 模型自动配置链：首启检测安装包自带模型 → 自动写配置 → 需要时自动重建
        # （测试/Mock 跳过——pytest 每次create_app不该有副作用；幂等标记防重复改配置）
        if not app.config.get("TESTING") and not app.config.get("MOCK"):
            try:
                from app.services.bootstrap import auto_configure_models

                _auto = auto_configure_models()
                if _auto.get("configured"):
                    logger.info("模型自动配置链：%s", _auto.get("msg"))
            except Exception:
                logger.warning("模型自动配置链失败（不影响启动）", exc_info=True)
        # 0.3：启动后台校验抖音/B站 Cookie（过期→前端横幅/设置红标强提示）
        from app.services.cookie_health import run_check_async

        run_check_async(app)
        # 0.6b：待重建向量（备份恢复后的第二段——换机 embedding 配置可能不同，统一重做）
        try:
            from app.services.backup_service import finalize_restore

            finalize_restore()
        except Exception as exc:
            logger.warning("恢复后向量重建失败（不影响启动，可在设置手动重建）：%s", exc)

    # ---- 蓝图注册 ----
    from app.api.auth import bp as auth_bp
    from app.api.settings import bp as settings_bp
    from app.api.accounts import bp as accounts_bp
    from app.api.tasks import bp as tasks_bp
    from app.api.projects import bp as projects_bp
    from app.api.videos import bp as videos_bp
    from app.api.folders import bp as folders_bp
    from app.api.qa import bp as qa_bp
    from app.api.search import bp as search_bp
    from app.api.stats import bp as stats_bp
    from app.api.export import bp as export_bp
    from app.api.wizard import bp as wizard_bp
    from app.api.common import bp as common_bp
    from app.api.imports import bp as imports_bp
    from app.api.wiki import bp as wiki_bp
    from app.api.agent import bp as agent_bp
    from app.api.inbox import bp as inbox_bp
    from app.api.study import bp as study_bp
    from app.api.docs import bp as docs_bp

    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(settings_bp, url_prefix="/api/settings")
    app.register_blueprint(accounts_bp, url_prefix="/api/accounts")
    app.register_blueprint(tasks_bp, url_prefix="/api/tasks")
    app.register_blueprint(projects_bp, url_prefix="/api/projects")
    app.register_blueprint(videos_bp, url_prefix="/api/videos")
    app.register_blueprint(folders_bp, url_prefix="/api/folders")
    app.register_blueprint(qa_bp, url_prefix="/api/qa")
    app.register_blueprint(search_bp, url_prefix="/api/search")
    app.register_blueprint(stats_bp, url_prefix="/api/stats")
    app.register_blueprint(export_bp, url_prefix="/api/export")
    app.register_blueprint(wizard_bp, url_prefix="/api/wizard")
    app.register_blueprint(common_bp, url_prefix="/api")
    app.register_blueprint(imports_bp, url_prefix="/api/imports")
    app.register_blueprint(inbox_bp, url_prefix="/api")
    app.register_blueprint(study_bp, url_prefix="/api/study")
    app.register_blueprint(wiki_bp, url_prefix="/api/wiki")
    app.register_blueprint(agent_bp, url_prefix="/api/agent")
    app.register_blueprint(docs_bp, url_prefix="/api/docs")

    # 全局鉴权（防漏加装饰器致未登录 500——bug3 修复）
    from app.api.common import register_global_auth

    register_global_auth(app)

    # 全局业务异常处理（v2 bug 图4：auto-cookie 失败曾报英文 500——
    # blueprint 级 errorhandler 只管自己的蓝图，必须注册 app 级才全站生效）
    from app.utils.result import ApiError

    @app.errorhandler(ApiError)
    def _handle_api_error(exc: ApiError):
        from flask import jsonify

        return jsonify({"code": exc.code, "data": None, "msg": exc.message}), exc.http_status

    # HTTPException 透传（D7 修复：405/404/400 等规范状态码与 JSON 说明，
    # 不再被下方 Exception 兜底吞成 500——如 POST /api/settings 路由只注册了
    # GET/PUT 时应报 405 而非 500）
    from werkzeug.exceptions import HTTPException

    @app.errorhandler(HTTPException)
    def _handle_http_exception(exc: HTTPException):
        from flask import jsonify
        from flask import request as req

        if req.path.startswith("/api/"):
            # 413 人话化（20261118 上传上限配套）：werkzeug 默认 description 是英文
            msg = exc.description or exc.name
            if exc.code == 413:
                # P3 修（20261118）：上限数字引用 config.MAX_CONTENT_LENGTH——
                # 与配置单点联动，防文案与真实上限双写漂移
                limit = app.config.get("MAX_CONTENT_LENGTH") or 0
                cap = f"{limit / (1024 ** 3):g}GB" if limit else "已配置上限"
                msg = f"上传内容超过大小上限（{cap}）——备份包过大请分批或清理视频文件后再试"
            return (
                jsonify(
                    {
                        "code": exc.code or 500,
                        "data": None,
                        "msg": msg,
                    }
                ),
                exc.code,
            )
        return exc  # 页面路径保留 werkzeug 原响应

    # 兜底 500/未捕获异常（v4 图6：保存重建向量曾报英文 500）——
    # API 路径统一返回 JSON 中文提示；SPA 页面路径保留 HTML（不影响前端路由）
    @app.errorhandler(500)
    @app.errorhandler(Exception)
    def _handle_unexpected(exc):
        from flask import jsonify
        from flask import request as req

        logger.exception("未捕获异常：%s %s", req.method, req.path)
        if req.path.startswith("/api/"):
            return (
                jsonify({"code": 500, "data": None, "msg": "服务器内部错误，请查看 logs/ 日志（已保留你的数据）"}),
                500,
            )
        return exc if not isinstance(exc, Exception) else ("服务器内部错误", 500)

    # ---- 前端 dist 静态托管（hash 路由：非 /api 路径统一回 index.html）----
    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def spa(path: str):
        """SPA 托管：命中真实文件则返回文件，否则回 index.html（hash 路由兜底）。"""
        if path.startswith("api/"):
            from flask import jsonify

            return jsonify({"code": 404, "data": None, "msg": "接口不存在"}), 404
        if path and (FRONTEND_DIST / path).is_file():
            return send_from_directory(FRONTEND_DIST, path)
        return send_from_directory(FRONTEND_DIST, "index.html")

    # ---- 后台调度器（采集健康检查、token 报告）----
    sched = init_scheduler(app)
    from app.tasks.scheduler import register_jobs

    register_jobs(app, sched)
    with app.app_context():
        sched.start()
    app.scheduler = sched  # 便于关闭与测试

    logger.info("应用创建完成（Mock 模式：%s）", "开" if app.config.get("MOCK") else "关")

    # 保存全局引用：采集等后台线程需要 app_context（api/tasks._launch 使用）
    import sys

    sys.modules["app"]._current_app = app
    # L1 存量清零改为手动脚本 scripts/backfill_vectors.py——启动钩子会在 pytest
    # 的每次 create_app 重复触发全库重建（实测 512 条测试跑不完），撤钩子改手动。
    return app
