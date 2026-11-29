# -*- coding: utf-8 -*-
"""懒人模式 API（3.2 内嵌编排 / 3.3 一键流程 / R3 治理）。

- POST /api/agent/chat：一句话/一个链接/一张图自动干活（预算制 function calling）
- POST /api/agent/flow：一键流程（full_collect / health_check）
- GET /api/agent/history：会话历史（按 session_id）
- POST /api/agent/history/clear：清空会话历史（建议15①「新对话/清空历史」）
- POST /api/agent/vision-probe：识图能力探测（建议3，1x1 测试图）
"""
from __future__ import annotations

import json
import logging
import re

from flask import Blueprint, request
from flask_login import current_user, login_required

from app.api.common import strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("agent", __name__)
logger = logging.getLogger(__name__)

# 图片输入约束（建议3：截图提问）：最多 4 张，单张 base64 约 ≤2MB
MAX_IMAGES = 4
MAX_IMAGE_B64_CHARS = 3_000_000
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _norm_session_id(raw) -> str:
    """会话 id 规整（默认 u{uid}；自定义 id 只允许安全字符，防注入/超长）。"""
    sid = (str(raw).strip() if raw else "") or f"u{current_user.id}"
    return sid if _SESSION_ID_RE.match(sid) else f"u{current_user.id}"


@bp.post("/chat")
@login_required
def chat():
    """agent 对话：body {message, images?, session_id?, budget_tokens?}。

    images：data URL 数组（截图提问）；预算默认 2 万 token（R3 成本护栏）。
    """
    from app.services import agent_orchestrator

    payload = strict_json_payload()
    message = (payload.get("message") or "").strip()
    images_raw = payload.get("images")
    if images_raw and not isinstance(images_raw, list):
        return fail("images 必须是 data URL 数组")
    if len(images_raw or []) > MAX_IMAGES:
        return fail(f"最多附 {MAX_IMAGES} 张图")
    images = []
    for item in images_raw or []:
        text = str(item or "").strip()
        if not text:
            continue
        if not text.startswith("data:image/"):
            text = "data:image/png;base64," + text  # 裸 base64 按 png 处理
        if len(text) < 1024:
            return fail("图片数据过短，请重新粘贴/上传")
        if len(text) > MAX_IMAGE_B64_CHARS:
            return fail("单张图片过大（约 2MB 上限），请压缩后再发")
        images.append(text)
    if not message and not images:
        return fail("请输入指令（一句话、一个链接或一张截图）")

    budget = payload.get("budget_tokens")
    try:
        budget = max(1000, int(budget)) if budget else agent_orchestrator.DEFAULT_BUDGET
    except (TypeError, ValueError) as exc:
        logger.info("budget_tokens 非法，回退默认预算：%s", exc)
        budget = agent_orchestrator.DEFAULT_BUDGET
    # I1 防重入：同一会话上一条指令未执行完时拒绝新指令（180s TTL 兜底）
    from app.services import busy_guard

    sid = _norm_session_id(payload.get("session_id"))
    guard_key = f"agent:{sid}"
    guard_token = busy_guard.acquire(guard_key)
    if not guard_token:
        wait = busy_guard.remaining(guard_key)
        return fail(
            f"上一条指令还在执行中（约还需 {wait} 秒）——请等它完成再发下一条",
            code=409,
        )
    try:
        result = agent_orchestrator.run(
            message or "（看图回答）",
            session_id=sid,
            budget_tokens=budget, images=images)
    finally:
        busy_guard.release(guard_key, guard_token)
    return ok(result)


@bp.post("/flow")
@login_required
def flow():
    """一键流程：body {kind: "full_collect"|"health_check", url?}。"""
    payload = strict_json_payload()
    kind = (payload.get("kind") or "").strip()
    from app.services import agent_orchestrator

    if kind == "full_collect":
        url = (payload.get("url") or "").strip()
        if not url:
            return fail("请提供视频链接")
        result = agent_orchestrator.flow_full_collect(url)
    elif kind == "health_check":
        result = agent_orchestrator.flow_health_check()
    else:
        return fail("kind 只能是 full_collect / health_check")
    # 报告⑯：一键流程结果此前只在前端内存——刷新即丢；落库 assistant 行随会话恢复
    try:
        from app.extensions import db as _db
        from app.models import AgentChat

        _db.session.add(AgentChat(
            session_id=_norm_session_id(payload.get("session_id")),
            role="assistant",
            content=f"【一键流程】{result.get('flow')} 完成（结果见上方对话）",
            meta=json.dumps({"flow": kind, "result_summary": {
                k: result.get(k) for k in ("flow", "report", "total")
            }}, ensure_ascii=False, default=str)))
        _db.session.commit()
    except Exception as exc:
        logger.warning("一键流程结果落库失败（不影响返回）：%s", exc)
    return ok(result, msg=f"一键流程完成：{result.get('flow')}")


@bp.get("/sessions")
@login_required
def agent_sessions():
    """懒人助手历史会话列表（报告⑯：可切换历史对话，仿问答会话列表）。

    按AssistantChat user 行 group_by session_id；标题=首问前 40 字。
    """
    from sqlalchemy import func

    from app.extensions import db
    from app.models import AgentChat

    rows = (db.session.query(
                AgentChat.session_id,
                func.max(AgentChat.created_at).label("last_at"),
                func.count(AgentChat.id).label("msg_count"))
            .filter(AgentChat.role == "user")
            .group_by(AgentChat.session_id)
            .order_by(db.desc("last_at"))
            .limit(50).all())
    out = []
    for r in rows:
        first = (AgentChat.query.filter_by(session_id=r.session_id, role="user")
                 .order_by(AgentChat.id).first())
        out.append({
            "session_id": r.session_id,
            "title": ((first.content or "（空会话）")[:40] if first else "（空会话）"),
            "last_at": r.last_at.isoformat(timespec="seconds") if r.last_at else None,
            "msg_count": r.msg_count,
        })
    return ok(out)


@bp.get("/history")
@login_required
def history():
    """会话历史（最近 50 条）：?session_id=自定义会话（默认 u{uid}）。"""
    from app.models import AgentChat

    sid = _norm_session_id(request.args.get("session_id"))
    rows = AgentChat.query.filter_by(session_id=sid) \
        .order_by(AgentChat.id.desc()).limit(50).all()
    return ok([r.to_dict() for r in reversed(rows)])


@bp.post("/history/clear")
@login_required
def clear_history():
    """清空会话历史（建议15①）：body {session_id?}（默认 u{uid}）。"""
    from app.extensions import db
    from app.models import AgentChat

    payload = strict_json_payload()
    sid = _norm_session_id(payload.get("session_id"))
    deleted = AgentChat.query.filter_by(session_id=sid).delete()
    db.session.commit()
    logger.info("agent 会话历史已清空 session=%s rows=%s", sid, deleted)
    return ok({"deleted": deleted}, msg="历史已清空，可开始新对话")


@bp.post("/vision-probe")
@login_required
def vision_probe():
    """识图能力探测（建议3）：发 1x1 测试图，返回当前模型是否识图。"""
    from app.services import agent_orchestrator

    return ok(agent_orchestrator.probe_vision())


@bp.post("/confirm")
@login_required
def agent_confirm():
    """人工放行（v1.8.4 三档权限）：确认/取消 agent 待确认操作。

    body {request_id, approve?=true}。令牌不进 LLM——确认只经本端点（用户点界面
    按钮触发），服务端凭 request_id 一次性执行；approve=false=用户点「取消」。
    """
    from app.services import agent_tools

    payload = strict_json_payload()
    rid = (payload.get("request_id") or "").strip()
    if not rid:
        return fail("缺少 request_id")
    approve = payload.get("approve")
    out = agent_tools.confirm_request(rid, approve=True if approve is None else bool(approve))
    if out.get("status") == "error":
        return fail(out.get("message", "确认失败"))
    return ok(out, msg=out.get("msg", "已确认执行"))
