# -*- coding: utf-8 -*-
"""
采集任务 API

职责：发起整夹采集（收藏夹名匹配/失败列全部供勾选）、任务进度、暂停/继续/取消、
     单条链接手动入库（PRD 5.2 / AC-5.2-x）。
匹配规则（PRD 5.2 事实边界）：名称匹配不到绝不猜测——返回全部收藏夹名供选择。
"""
from __future__ import annotations

import asyncio
import threading

from flask import Blueprint, request
from flask_login import current_user

from app.adapters.douyin.client import DouyinClient
from app.api.common import strict_json_payload
from app.extensions import db
from app.models import CollectTask, Project
from app.services import audit_service, settings_service
from app.utils.result import fail, ok

bp = Blueprint("tasks", __name__)


@bp.get("/collects/options")
def collects_options():
    """列出当前登录态的全部收藏夹（名称匹配失败时前端展示供勾选，AC-5.2-3）。

    query: ?source_url=...（链接仅记录，ID 不从 URL 猜——PRD 事实边界）
    通道：HTTP 客户端被 Argus 风控（403）时自动降级浏览器代理通道（v7 同款）。
    """
    client = _client_or_fail()
    try:
        folders = asyncio.run(client.list_collects())
    except Exception as exc:
        if not _looks_risk_blocked(exc):
            return fail(f"获取收藏夹列表失败：{str(exc)[:80]}", code=1002)
        # 浏览器代理通道：真实 Chromium 过风控后拦截 collects/list XHR
        try:
            from app.adapters.douyin.browser_client import BrowserDouyinClient

            bc = BrowserDouyinClient(cookie=_active_cookie_or_empty(), headless=True)
            try:
                folders = asyncio.run(bc.list_collects())
            finally:
                bc.close()
            if not folders:
                return fail(
                    "浏览器通道也未读到收藏夹——请确认抖音账号已有收藏，"
                    "或登录态未过期（设置→抖音登录态）", code=1002)
        except Exception as bexc:
            return fail(
                f"获取收藏夹列表失败：HTTP 通道被风控（{str(exc)[:60]}），"
                f"浏览器通道也失败（{str(bexc)[:80]}）", code=1002)
    return ok(
        [
            {"collects_id": f.collects_id, "name": f.name, "total_number": f.total_number}
            for f in folders
        ]
    )


def _looks_risk_blocked(exc: Exception) -> bool:
    """判断异常是否为抖音风控类拦截（403/风控/签名中止）。"""
    text = str(exc)
    return any(k in text for k in ("403", "风控", "CollectAborted", "Status Code"))


def _active_cookie_or_empty() -> str:
    """当前用户激活抖音账号的 Cookie 明文（无账号返回空串=游客）。"""
    from app.models import DouyinAccount
    from app.services import crypto_service

    acc = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
    return (crypto_service.try_decrypt(acc.cookie_cipher) or "") if acc else ""


@bp.post("/collect")
def start_collect():
    """发起整夹采集。

    body: {"collects_id": "...", "collects_name": "...", "source_url": "...",
           "project_name": "...", "ai_level": "basic|enriched|full", "resume_task_id": 123}
    匹配失败场景：前端拿到 options 列表让用户选，选中后携带 collects_id 再调本接口。
    """
    payload = strict_json_payload()
    # v4 条3：演示模式不发起真实采集（防误操作）
    from app.services import mode_service

    if mode_service.is_demo_mode():
        return fail("当前为演示模式，不发起真实采集——请在顶栏切换到「正式模式」", code=403)
    collects_id = (payload.get("collects_id") or "").strip()
    collects_name = (payload.get("collects_name") or "").strip()
    source_url = payload.get("source_url") or ""
    ai_level = payload.get("ai_level") or settings_service.get("default_ai_level", "enriched")
    # v1.6.3 转写链（I2）：整夹采集逐条本地 ASR 转写——勾选默认开启（用户拍板）
    local_asr = bool(payload.get("local_asr", True))

    # 断点续采：直接复用原任务
    resume_task_id = payload.get("resume_task_id")
    if resume_task_id:
        # 复审修（🟡）：int 裸转换（"abc"→500）——try 回落无任务（走新建分支）
        try:
            task = db.session.get(CollectTask, int(resume_task_id))
        except (TypeError, ValueError):
            task = None
        if task and task.user_id == current_user.id:
            # 后端#24：仅 running 拒绝重复续采（防双状态机并发翻页 cursor 互覆/进度双计）；
            # paused（手动暂停）是合法续采场景，success/partial 亦走正常续采
            if task.status == "running":
                return fail("任务正在采集中，无需重复发起续采")
            task.status = "pending"
            # 审计修复（X5）：未显式传 local_asr 时沿用原任务开关——此前默认 True
            # 会把用户关转写的旧任务静默打开（每条多 30~60 秒且改变产出预期）
            if payload.get("local_asr") is not None:
                task.local_asr = 1 if local_asr else 0
            db.session.commit()
            _launch(task.id, ai_level, resume=True)
            return ok(task.to_dict(), msg="已从断点继续采集")

    if not collects_id:
        return fail("请先选择收藏夹（输入名称后系统会列出匹配项供确认）")

    # 项目：同收藏夹复用同一项目（AC-5.3-4 增量更新不重复建）
    project = Project.query.filter_by(
        user_id=current_user.id, platform="douyin", source_collects_id=collects_id
    ).first()
    is_new_project = False  # R4.2 b2：新建项目才自动建同名一级分类（commit 后再建）
    if project is None:
        project = Project(
            user_id=current_user.id,
            name=payload.get("project_name") or collects_name or "未命名采集",
            source_collects_name=collects_name or None,
            source_collects_id=collects_id,
            source_url=source_url or None,
            mode="collects",
            status="running",
        )
        db.session.add(project)
        db.session.flush()
        is_new_project = True
    else:
        project.status = "running"
        project.last_sync_at = None

    # 每日上限检查（1.7：只计真实新增成功条目——更新/失败/跳过不占额度）
    try:
        daily_limit = int(settings_service.get("collect_daily_limit", "300") or 300)
    except ValueError:
        daily_limit = 300
    from datetime import datetime, timedelta

    today_count = sum(
        (t.success_count or 0)
        for t in CollectTask.query.filter(
            CollectTask.user_id == current_user.id,
            CollectTask.status.in_(["success", "partial", "running", "paused"]),
        ).all()
        if t.started_at and t.started_at >= datetime.now() - timedelta(days=1)
    )
    if today_count >= daily_limit:
        return fail(f"今日采集量已达上限（{daily_limit} 条），请明天再试或在设置中调整")

    # B-26 修（20261125）：同目标防堆叠——同收藏夹已有进行中/待启动任务时拒绝新建
    # （用户实测同一收藏夹堆 9+ 条重复任务行）。要重跑请先「断点续采」或等旧任务终态。
    dup = (CollectTask.query.filter(
        CollectTask.user_id == current_user.id,
        CollectTask.target_name == collects_id,
        CollectTask.status.in_(["pending", "running"]),
    ).first()) if collects_id else None
    if dup is not None:
        return fail(f"该收藏夹已有进行中的任务（#{dup.id}，{dup.status}）——请等待完成或先「断点续采」，避免重复堆叠", code=409)

    account = _active_account_id()
    task = CollectTask(
        user_id=current_user.id,
        project_id=project.id,
        account_id=account,
        type="collects",
        target_name=collects_id,
        status="pending",
        local_asr=1 if local_asr else 0,
    )
    db.session.add(task)
    db.session.commit()
    # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用；
    # 放 commit 后调用：daily_limit 拦截时不留项目/分类残留）
    if is_new_project:
        from app.services import folder_service

        folder_service.ensure_project_folder(project.name)
    audit_service.log(
        "task.start",
        {"collects_name": collects_name, "ai_level": ai_level, "local_asr": local_asr},
        user_id=current_user.id,
    )
    _launch(task.id, ai_level)
    return ok(task.to_dict(), msg="采集任务已启动" + ("（已开启本地转写，每条耗时更久，进度见任务明细）" if local_asr else ""))


@bp.post("/<int:task_id>/pause")
def pause(task_id: int):
    """暂停任务（页边界生效；保留已采数据）。

    0.7 R4 语义修正：置 paused（与 cancel 的 aborted 区分）——运行线程在页边界
    检测到 paused/aborted 都停；paused 可断点续采，aborted 是取消。
    """
    task = _owned_task(task_id)
    if task is None:
        return fail("任务不存在", code=404)
    if task.status == "running":
        task.status = "paused"
        db.session.commit()
    return ok(task.to_dict(), msg="已暂停（可断点续采）")


@bp.post("/<int:task_id>/resume")
def resume(task_id: int):
    """断点续采：从 cursor_state 恢复。"""
    task = _owned_task(task_id)
    if task is None:
        return fail("任务不存在", code=404)
    if task.status not in ("paused", "aborted", "failed", "partial"):  # partial=部分完成可续采（第一轮 A 组 D4）
        return fail("当前状态不可续采")
    # 0.3：新 run 语义——清掉上一次的终态与错误，避免前端继续显示旧失败原因
    task.status = "pending"
    task.last_error = None
    task.finished_at = None
    task.consecutive_failures = 0
    task.resume_count = (task.resume_count or 0) + 1  # 1.4：用户续采次数（API 层单点计）
    db.session.commit()
    # 复审修（🟡）：续采沿用原任务处理级别（cursor_state 记录还原）——旧版用默认级别，
    # full 档任务 pause 后 resume 静默变 enriched（产出预期改变，X5 同类）
    import json as _json

    try:
        _cursor = _json.loads(task.cursor_state or "{}")
    except (ValueError, TypeError):
        _cursor = {}
    _ai_level = _cursor.get("ai_level") or settings_service.get("default_ai_level", "enriched")
    _launch(task.id, _ai_level, resume=True)
    return ok(task.to_dict(), msg="已从断点继续")


@bp.post("/<int:task_id>/cancel")
def cancel(task_id: int):
    """取消任务。"""
    task = _owned_task(task_id)
    if task is None:
        return fail("任务不存在", code=404)
    task.status = "aborted"
    db.session.commit()
    return ok(task.to_dict(), msg="任务已取消")


@bp.get("/<int:task_id>")
def detail(task_id: int):
    """任务进度查询（前端轮询）。"""
    task = _owned_task(task_id)
    if task is None:
        return fail("任务不存在", code=404)
    return ok(task.to_dict())


@bp.get("")
def list_tasks():
    """近期任务列表（报告#15：演示任务不混入——经项目 is_demo 过滤）。"""
    # B-25 修（20261125）：卡死任务收割——running 且 30 分钟无进度更新自动标失败
    # （用户实测「采集中 95%」长期悬挂=服务重启后 worker 丢失的孤儿任务）。
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    try:
        stale = (CollectTask.query
                 .filter_by(user_id=current_user.id, status="running")
                 .filter(CollectTask.updated_at < _dt.now() - _td(minutes=30))
                 .all())
        for t in stale:
            t.status = "failed"
            t.last_error = ((t.last_error or "") + "｜自动标记：超 30 分钟无进度更新（疑似卡死/服务重启，可断点续采）")[-500:]  # B-31：字段真名 last_error
        if stale:
            db.session.commit()
            __import__('logging').getLogger(__name__).warning("卡死任务收割 %d 条（B-25）", len(stale))
    except Exception:
        __import__('logging').getLogger(__name__).warning("卡死任务收割失败（不阻塞列表）", exc_info=True)
    demo_pids = [p.id for p in Project.query.filter_by(is_demo=1).all()]
    q = CollectTask.query.filter_by(user_id=current_user.id)
    if demo_pids:
        # 血泪#8：project_id 可能是 NULL——notin_ 遇 NULL 恒假，必须 or_ 两段式
        q = q.filter(db.or_(CollectTask.project_id.is_(None),
                            CollectTask.project_id.notin_(demo_pids)))
    tasks = (
        q.order_by(CollectTask.id.desc())
        .limit(20)
        .all()
    )
    return ok([t.to_dict() for t in tasks])


@bp.post("/<int:task_id>/complete")
def mark_complete(task_id: int):
    """手动标记任务完成（报告⑨：partial/paused/failed 此前无「标记完成」出口）。

    适用场景：缺口为已失效视频、无需断点续采；running 状态禁止（先暂停）。
    """
    from datetime import datetime

    task = _owned_task(task_id)
    if task is None:
        return fail("任务不存在", code=404)
    if task.status == "running":
        return fail("任务仍在运行——请先暂停或等结束后再标记完成")
    if task.status == "success":
        return ok(task.to_dict(), msg="任务已是完成状态")
    prev_status = task.status
    task.status = "success"
    task.finished_at = datetime.now()
    task.pause_reason = ""
    db.session.commit()
    audit_service.log("task.mark_complete", {"task_id": task.id,
                                             "prev_status": prev_status},
                      user_id=current_user.id)
    return ok(task.to_dict(), msg="已手动标记完成")


# ---- 内部辅助 ----

def _owned_task(task_id: int) -> CollectTask | None:
    """取当前用户的任务（越权防护）。"""
    task = db.session.get(CollectTask, task_id)
    if task and task.user_id == current_user.id:
        return task
    return None


def _active_account_id() -> int | None:
    """取 active 抖音账号 id。"""
    from app.models import DouyinAccount

    acc = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
    return acc.id if acc else None


def _client_or_fail() -> DouyinClient:
    """构造客户端：mock 环境直通；真实模式要求已配置账号。"""
    from app.config import Config
    from app.models import DouyinAccount
    from app.services import crypto_service

    if Config.MOCK:
        return DouyinClient(mock=True)
    acc = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
    if acc is None:
        raise ApiErrorLocal("尚未配置抖音登录态，请先在设置中添加")
    cookie = crypto_service.try_decrypt(acc.cookie_cipher) or ""
    return DouyinClient(cookie=cookie)


class ApiErrorLocal(Exception):
    """局部异常（转 JSON 400）。"""


@bp.errorhandler(ApiErrorLocal)
def _handle_local(exc):
    return fail(str(exc), code=1002)


def _launch(task_id: int, ai_level: str, resume: bool = False) -> None:
    """后台线程启动采集状态机（不阻塞 API 响应）。"""
    import app as app_pkg
    from app.adapters.douyin.collector import Collector

    app_instance = app_pkg._current_app  # create_app 时保存的全局引用

    def _run_with_ctx():
        with app_instance.app_context():
            # 复审修（🟡）：ai_level 记入 cursor_state——续采时还原原档（见 resume 分支）
            import json as _json

            t = db.session.get(CollectTask, task_id)
            if t is not None:
                try:
                    cur = _json.loads(t.cursor_state or "{}")
                except (ValueError, TypeError):
                    cur = {}
                if cur.get("ai_level") != ai_level:
                    cur["ai_level"] = ai_level
                    t.cursor_state = _json.dumps(cur, ensure_ascii=False)
                    db.session.commit()
            Collector(task_id, ai_level=ai_level).run(resume=resume)

    threading.Thread(target=_run_with_ctx, daemon=True, name=f"collect-{task_id}").start()
