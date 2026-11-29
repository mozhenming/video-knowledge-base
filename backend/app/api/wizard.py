# -*- coding: utf-8 -*-
"""
首次使用向导 API

职责：向导步骤状态记录（前端展示进度；三步：配置模型 → 配置登录态 → 首次采集）。
向导本身在前端串联各已有接口，此处仅记录完成标志（存 settings）。
条目2：支持「上一步」——步骤进度可回退（只动进度，已填数据不丢）。
"""
from __future__ import annotations

from flask import Blueprint
from flask_login import current_user, login_required

from app.models import DouyinAccount, Project
from app.services import bootstrap, settings_service
from app.api.common import strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("wizard", __name__)


@bp.get("/status")
@login_required
def status():
    """向导三步完成状态（前端据此显示进度与跳转）。"""
    llm_ok = bool(settings_service.get("llm_base_url") and settings_service.get("llm_model"))
    has_account = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).count() > 0
    has_project = Project.query.filter_by(user_id=current_user.id).count() > 0
    # v1.6.3 G2：向导亮徽标「已自动加载本地模型」——本地 Embedding 已生效即视为自动链成功
    auto_models = ""
    try:
        from app.services import model_scan

        tgt = model_scan.current_embedding_target()
        if tgt.get("kind") == "local":
            auto_models = tgt.get("name") or ""
    except Exception:
        auto_models = ""
    return ok(
        {
            "step1_model": llm_ok,
            "step2_cookie": has_account,
            "step3_collect": has_project,
            "consent": bool(settings_service.get("consent_accepted_at")),
            "current_step": bootstrap.get_wizard_step(current_user.id),  # 条目2：当前进度（可回退）
            "auto_models": auto_models,  # 非空=「已自动加载本地模型 <名>」徽标
        }
    )


@bp.post("/step")
@login_required
def set_step():
    """条目2：记录向导当前步骤（允许回退到更小步骤；已填数据不丢）。

    body: {"step": 0|1|2|3}
    """
    payload = strict_json_payload()
    try:
        step = int(payload.get("step"))
    except (TypeError, ValueError):
        return fail("step 必须是 0-3 的整数")
    if not 0 <= step <= 3:
        return fail("step 必须是 0-3 的整数")
    saved = bootstrap.save_wizard_step(current_user.id, step)
    return ok({"current_step": saved}, msg="步骤已记录（可随时上一步，已填内容不会丢失）")
