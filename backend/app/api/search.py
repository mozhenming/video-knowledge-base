# -*- coding: utf-8 -*-
"""
智能搜索 API（功能2）

职责：意图澄清、多方向搜索、继续追问、会话读取、对比导出、一键入库、
     搜索记录（PRD 6.x / AC-6-x）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, request
from flask_login import current_user

from app.services import audit_service, export_service, search_pipeline
from app.api.common import strict_json_payload
from app.utils.result import fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("search", __name__)


def _strip_demo(result):
    """条目7：搜索结果强制过滤演示条目（演示内容不得进搜索结果）。

    识别双保险：aweme_id demo*/mock* 前缀 或 local_video_id 指向 is_demo 身份证。
    演示模式放行并给条目打 is_demo 标（前端「演示」角标）；正式模式强制剔除。
    """
    if not result or not isinstance(result, dict):
        return result
    from app.extensions import db
    from app.models import VideoCard
    from app.services import mode_service

    include_demo = mode_service.want_include_demo()

    def _demo(it: dict) -> bool:
        aweme = str(it.get("aweme_id") or "")
        if aweme.startswith(("demo", "mock")):
            return True
        lid = it.get("local_video_id")
        if lid:
            v = db.session.get(VideoCard, int(lid))
            return v is not None and mode_service.is_demo_record(v)
        return False

    for g in result.get("groups") or []:
        items = g.get("items") or []
        marked = []
        for it in items:
            flag = _demo(it)
            if flag:
                it["is_demo"] = True
            if include_demo or not flag:
                marked.append(it)
        g["items"] = marked
    return result


@bp.post("/start")
def start():
    """发起搜索（需求不足 → 返回澄清问题；否则直接多方向结果）。

    body: {"query": "..."}
    """
    payload = strict_json_payload()
    # I1/L4 防重入：同用户上一轮搜索未完成时拒绝重复发起（180s TTL 兜底）
    from app.services import busy_guard

    guard_key = f"search:{payload.get('session_id') or current_user.id}"
    guard_token = busy_guard.acquire(guard_key)
    if not guard_token:
        wait = busy_guard.remaining(guard_key)
        return fail(
            f"上一轮搜索还在进行中（约还需 {wait} 秒）——请等它出结果，或在「搜索记录」里查看最新进度",
            code=409,
        )
    try:
        result = search_pipeline.start(payload.get("query") or "",
                                       deep_think=payload.get("deep_think"),
                                       opts=_opts_from(payload))
    except RuntimeError as exc:
        return fail(str(exc), code=1002)
    except ValueError as exc:
        # B-04 防御（20261124）：UnicodeEncodeError 是 ValueError 子类——frozen 形态
        # 兜底路径曾抛 GBK 编码错给用户看乱码，转人话并记日志
        if isinstance(exc, UnicodeEncodeError):
            logger.error("search 编码异常（B-04 现场）：%r", exc)
            return fail("搜索结果含异常字符导致处理失败——请换关键词重试", code=1002)
        return fail(str(exc))
    finally:
        busy_guard.release(guard_key, guard_token)
    return ok(_strip_demo(result))


@bp.post("/answer-clarify")
def answer_clarify():
    """回答澄清问题继续搜索。"""
    payload = strict_json_payload()
    try:
        result = search_pipeline.answer_clarify(
            payload.get("session_id") or "",
            payload.get("query") or "",
            payload.get("answers") or [],
            deep_think=bool(payload.get("deep_think")),
            opts=_opts_from(payload),
        )
    except RuntimeError as exc:
        return fail(str(exc), code=1002)
    except ValueError as exc:
        # v13 bug#29：伪造/过期 session 校验失败快速返回 400，不触发全链路搜索
        return fail(str(exc))
    return ok(_strip_demo(result))


@bp.post("/refine")
def refine():
    """方向不对继续追问重搜（2–3 轮收敛）。"""
    payload = strict_json_payload()
    try:
        result = search_pipeline.refine(
            payload.get("session_id") or "",
            payload.get("query") or "",
            payload.get("direction") or "",
            deep_think=bool(payload.get("deep_think")),
            opts=_opts_from(payload),
        )
    except RuntimeError as exc:
        return fail(str(exc), code=1002)
    except ValueError as exc:
        # B-04 防御（20261124）：UnicodeEncodeError 是 ValueError 子类——frozen 形态
        # 兜底路径曾抛 GBK 编码错给用户看乱码，转人话并记日志
        if isinstance(exc, UnicodeEncodeError):
            logger.error("search 编码异常（B-04 现场）：%r", exc)
            return fail("搜索结果含异常字符导致处理失败——请换关键词重试", code=1002)
        return fail(str(exc))
    return ok(_strip_demo(result))


def _opts_from(payload: dict) -> dict | None:
    """提取搜索参数（v11 任务二 2.5：本次临时调整；None=用设置默认）。

    v13 bug#30：兼容 {"opts": {...}} 嵌套传法——原先嵌套结构被静默忽略，
    调用方参数不生效且无任何提示（压测发现）。嵌套键不覆盖顶层同名键。
    """
    nested = payload.get("opts")
    src = dict(payload)
    if isinstance(nested, dict):
        for k, v in nested.items():
            if v is not None and k not in src:
                src[k] = v
    opts: dict = {}
    if src.get("video_limit") is not None:
        opts["search_video_limit"] = src.get("video_limit")
    if src.get("web_limit") is not None:
        opts["search_web_limit"] = src.get("web_limit")
    # v1.6.3 K1 修复：platforms 显式空列表/空串 = 不搜任何平台（「仅本地」场景）——
    # 原真值判断把 [] 吞掉，仅本地开关在 API 层永远失效（回退设置默认三平台）
    if "platforms" in src:
        p = src.get("platforms")
        if isinstance(p, (list, tuple)):
            opts["platforms"] = [str(x).strip() for x in p if str(x).strip()]
        else:
            opts["platforms"] = [x.strip() for x in str(p or "").split(",") if x.strip()]
    if src.get("source_mode"):
        opts["source_mode"] = src.get("source_mode")
    # 审查#B1：手动源临时勾选此前被静默丢弃（幽灵参数）——本次搜索直接生效，不必点「应用」持久化
    if src.get("manual_sources") is not None:
        opts["search_manual_sources"] = src.get("manual_sources")
    if src.get("github_enabled") is not None and str(src.get("github_enabled")) != "":
        opts["github_enabled"] = bool(src.get("github_enabled"))
    if src.get("local_enabled") is not None:
        opts["local_enabled"] = bool(src.get("local_enabled"))
    if src.get("card_enabled") is not None:
        opts["card_enabled"] = bool(src.get("card_enabled"))  # v1.6.3 本地身份证源
    return opts or None


@bp.get("/sessions/<session_id>")
def session_detail(session_id: str):
    """读取搜索会话结果。"""
    data = search_pipeline.get_session(session_id)
    if data is None:
        return fail("搜索会话不存在", code=404)
    return ok(_strip_demo(data))


@bp.get("/records")
def records():
    """搜索记录列表。"""
    return ok(search_pipeline.list_records())


@bp.post("/sessions/<session_id>/export")
def export(session_id: str):
    """对比结果导出（Excel 默认 / Word，AC-6-4）。"""
    payload = strict_json_payload()
    fmt = payload.get("format", "xlsx")
    data = search_pipeline.get_session(session_id)
    if data is None:
        return fail("搜索会话不存在", code=404)
    result = export_service.export_search(data, fmt)
    audit_service.log("export.search", {"session_id": session_id, "format": fmt},
                      user_id=current_user.id)
    return ok(result, msg="导出成功")


@bp.post("/import")
def import_video():
    """一键入库（AC-6-5/6-7：不重复建档）。"""
    payload = strict_json_payload()
    aweme_id = payload.get("aweme_id")
    if not aweme_id:
        return fail("缺少 aweme_id")
    try:
        result = search_pipeline.import_video(
            aweme_id, payload.get("project_id"), payload.get("folder_id")
        )
    except (RuntimeError, ValueError) as exc:
        return fail(str(exc))
    audit_service.log("video.search_import", {"aweme_id": aweme_id}, user_id=current_user.id)
    return ok(result, msg=result.get("message", "入库成功"))
