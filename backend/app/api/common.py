# -*- coding: utf-8 -*-
"""
API 通用模块

职责：全局异常处理器（ApiError → JSON）、健康检查、静态封面文件服务。
     login_required 装饰器统一鉴权入口。
上下游：create_app 注册 common 蓝图（/api 前缀）；各蓝图 import current_user。
"""
from __future__ import annotations

import logging
from functools import wraps

from flask import Blueprint, current_app, jsonify, request, send_from_directory
from flask_login import current_user, login_required

from app import config as cfg
from app.utils.result import ApiError, fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("common", __name__)

# 全局鉴权白名单：未登录允许访问的接口（登录、找回密码、免密登录、健康检查）
_AUTH_WHITELIST = {
    "/api/auth/login",
    "/api/auth/security-question",  # 忘记密码查密保问题
    "/api/auth/reset-password",  # 密保答案重置密码
    "/api/auth/auto-login",  # 免密登录（开关受控）
    "/api/health",
    "/api/inbox-page",  # 书签落点（inbox_token 即闸门，见 api/inbox.py）
    "/api/inbox",  # 同上（token+限频+域名白名单在 inbox 内兜底）
}


def register_global_auth(app):
    """注册全局鉴权钩子（防漏加装饰器导致未登录 500）。

    为什么全局而不是逐个 @login_required：接口数量多且新增频繁，一旦漏加，
    未登录时 current_user.id 抛 AttributeError 变 500（bug3 实测现象）。
    before_request 统一拦截：非白名单的 /api/* 一律要求登录，返回 401 JSON。
    """

    @app.before_request
    def _require_login():
        from flask import request as req

        path = req.path
        if not path.startswith("/api/"):
            return None  # 前端静态资源放行
        if path in _AUTH_WHITELIST:
            return None
        if current_user.is_authenticated:
            return None
        return jsonify({"code": 401, "data": None, "msg": "请先登录"}), 401


def int_param(value, default: int | None = None, *, lo: int | None = None,
              hi: int | None = None) -> int:
    """20261111 审计修复（逻辑健壮性）：API 入参整数转换统一入口。

    原各处裸 int(x) 遇非数字抛 ValueError 被全局兜底转 500——契约应为 400。
    default 给定时非法值回落默认（配置读取场景）；不给则抛 ApiError(400)。
    lo/hi 为可选钳位。
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        logger.debug("int_param 非法值 %r，default=%s", value, default)  # 可观测降级
        if default is not None:
            n = default
        else:
            raise ApiError("参数必须是整数", code=400) from None
    if lo is not None and n < lo:
        n = lo
    if hi is not None and n > hi:
        n = hi
    return n


def strict_json_payload() -> dict:
    """严格 JSON 请求体（R5 推广）：有 body 但不是合法 JSON → 400 中文提示。

    此前各端点 get_json(silent=True) or {} 把坏 JSON 静默按空处理返回成功——
    用户以为保存了实际没存（2026-11-09 回归轮实测）。空 body 仍按 {} 兼容。
    """
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        return {}
    data = request.get_json(silent=True)
    if data is None:
        raise ApiError("请求体不是合法 JSON，请检查格式后重试", code=400)
    # 复审修（🟡）：合法 JSON 但非对象（[1,2]/"x"）静默按 {}=客户端以为传参实际被丢
    if not isinstance(data, dict):
        raise ApiError("请求体必须是 JSON 对象（{...}）", code=400)
    return data


@bp.errorhandler(ApiError)
def handle_api_error(exc: ApiError):
    """业务异常 → 统一 JSON 响应。"""
    return jsonify({"code": exc.code, "data": None, "msg": exc.message}), exc.http_status


@bp.errorhandler(404)
def handle_404(_):
    return fail("接口不存在", code=404)


@bp.errorhandler(500)
def handle_500(_):
    current_app.logger.exception("服务器内部错误")
    return fail("服务器内部错误，请查看日志", code=500)


@bp.get("/version")
def version():
    """当前版本号（4.5 检查更新用）。"""
    from app import __version__ as v

    return ok({"version": v})


@bp.post("/check-update")
@login_required
def check_update():
    """4.5 检查更新：对比远端版本 JSON（settings.update_check_url）。

    离线/未配置不报错（latest=None + 提示）；有新版返回下载指引。
    """
    import httpx

    from app import __version__ as cur
    from app.services import settings_service

    url = (settings_service.get("update_check_url", "") or "").strip()
    if not url:
        return ok({"version": cur, "latest": None,
                   "hint": "未配置更新源（设置→检查更新地址）——手动下载新版 Setup 覆盖安装即可"})
    try:
        r = httpx.get(url, timeout=8, trust_env=False)
        data = r.json()
        latest = str(data.get("version") or "")
        download = str(data.get("download_url") or "")
    except Exception:
        current_app.logger.exception("检查更新失败")
        # 不回显异常细节（可能泄漏内网地址/代理配置等环境信息）
        return ok({"version": cur, "latest": None,
                   "hint": "检查更新失败（离线或更新源不可达）——不影响使用"})
    if latest and latest != cur:
        return ok({"version": cur, "latest": latest, "download_url": download,
                   "hint": f"发现新版本 {latest}——请下载新 Setup 覆盖安装（数据保留）"})
    return ok({"version": cur, "latest": latest or cur, "hint": "已是最新版本"})


@bp.get("/health")

def health():
    """本地健康检查：DB 与 sqlite-vec 扩展自检（向导与状态页用）。

    接口在鉴权白名单内（冒烟脚本/前端首屏用），异常详情只进日志不进响应——
    防未登录调用方探测内部错误信息（库路径/扩展版本等）。
    """
    from app.extensions import db

    checks = {"db": False, "vec": False, "mock": bool(current_app.config.get("MOCK"))}
    try:
        db.session.execute(db.text("SELECT 1"))
        checks["db"] = True
    except Exception:
        current_app.logger.exception("健康检查：数据库异常")
        return fail("数据库异常，请查看 logs/ 日志", code=500, data=checks)
    try:
        from app.services import vector_store

        with vector_store.vec_conn() as conn:
            ver = conn.execute("SELECT vec_version()").fetchone()[0]
        checks["vec"] = True
        checks["vec_version"] = ver
    except Exception:
        current_app.logger.exception("健康检查：向量扩展异常")
        return fail("向量扩展异常，请重装 sqlite-vec 依赖", code=500, data=checks)
    return jsonify({"code": 0, "data": checks, "msg": "ok"})


@bp.get("/files/covers/<path:filename>")
def serve_cover(filename: str):
    """本地封面文件服务（PRD：封面必须本地化，禁止外链）。

    路径穿越防护：send_from_directory 自带安全校验。
    """
    # 动态读 cfg.COVERS_DIR（禁模块级绑定——设置页运行中改封面目录后仍能命中）
    return send_from_directory(cfg.COVERS_DIR, filename)


@bp.get("/consent")
def get_consent():
    """查询合规知情同意状态（PRD 5.1 风险提示：同意前禁用采集入口）。"""
    from app.services import settings_service

    accepted = bool(settings_service.get("consent_accepted_at"))
    return jsonify({"code": 0, "data": {"accepted": accepted}, "msg": "ok"})


@bp.post("/consent/accept")
def accept_consent():
    """用户确认合规知情（仅采集本人账号数据、只读、不商用、不二次分发）。"""
    from datetime import datetime

    from app.services import audit_service, settings_service

    settings_service.save({"consent_accepted_at": datetime.now().isoformat()})
    audit_service.log("consent.accept", user_id=current_user.id if current_user.is_authenticated else 1)
    return jsonify({"code": 0, "data": None, "msg": "已确认"})
