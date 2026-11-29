# -*- coding: utf-8 -*-
"""
抖音登录态 API

职责：账号列表、auto-cookie 一键读取、手动粘贴、校验、删除（PRD 5.1 / AC-5.1-x）。
安全：Cookie 加密入库；响应永不包含明文或密文。
"""
from __future__ import annotations

import logging
from datetime import datetime

from flask import Blueprint, request
from flask_login import current_user

from app.adapters.douyin import cookie_service
from app.adapters.douyin.client import DouyinClient
from app.extensions import db
from app.models import CollectTask, DouyinAccount
from app.services import audit_service, crypto_service
from app.api.common import strict_json_payload
from app.utils.result import ApiError, fail, ok

bp = Blueprint("accounts", __name__)
logger = logging.getLogger(__name__)


@bp.get("/health")
def cookie_health():
    """Cookie 健康状态（0.3：顶部横幅/设置红标数据源，纯读库）。"""
    from app.services.cookie_health import get_health

    return ok(get_health())


@bp.get("/login-status")
def login_status():
    """D8：三平台登录态统一查询（概览页加载/保存/扫码后同步；纯读库零网络）。

    抖音/B站复用 cookie_health.get_health()（三态判定 + 失败分类文案：
    invalid=登录过期 / risk=风控 / network=网络）；YouTube 公开内容免登录。
    """
    from app.services.cookie_health import get_health

    health = get_health()
    return ok(
        {
            "douyin": health.get("douyin")
            or {"configured": False, "status": "missing", "hint": "未配置登录态（公开内容可直接采集）", "checked_at": None},
            "bilibili": health.get("bilibili")
            or {"configured": False, "status": "missing", "hint": "未配置登录态（公开内容可直接采集）", "checked_at": None},
            "youtube": {
                "configured": False,
                "status": "guest",
                "hint": "YouTube 公开内容免登录（需代理环境可访问）",
                "checked_at": None,
            },
        }
    )


@bp.get("")
def list_accounts():
    """账号列表（Cookie 只回状态不回内容）。"""
    accounts = DouyinAccount.query.filter_by(user_id=current_user.id).all()
    return ok([a.to_dict() for a in accounts])


@bp.post("/auto-cookie")
def auto_cookie():
    """auto-cookie 一键读取本机浏览器登录态（AC-5.1-1）。

    body: {"browser": "chrome|edge|firefox..."}
    """
    payload = strict_json_payload()
    browser = payload.get("browser", "chrome")
    cookie = cookie_service.obtain_cookie_auto(browser)  # 失败抛 ApiError 中文引导
    return _save_account(cookie, source="auto")


@bp.post("/cdp-cookie")
def cdp_cookie():
    """一键读取（推荐·v4 条1②）：CDP 接管浏览器自动获取 Cookie（Chrome127+ 加密问题的可靠替代）。

    失败时前端引导「一键脚本」通道（不比 auto-cookie 更差）。
    """
    cookie = cookie_service.obtain_cookie_via_cdp()
    return _save_account(cookie, source="cdp")


@bp.post("/manual")
def manual_cookie():
    """手动粘贴 Cookie（AC-5.1-2 兜底路径）；兼容整段请求头——自动提取 Cookie。

    body: {"cookie": "...", "force": bool}
    force=true 时跳过真实校验强制保存（凭证键齐全但被风控拦截的场景——
    采集链路会做实际验证，不让用户卡死在校验环节）。
    """
    payload = strict_json_payload()
    raw = payload.get("cookie") or ""
    force = bool(payload.get("force"))
    # 智能提取（v2 bug6）：用户粘贴整段请求头/任意抓包文本都行
    extracted = cookie_service.parse_cookie_from_any_text(raw)
    cookie = extracted["cookie"] if extracted["ok"] else cookie_service.obtain_cookie_manual(raw)
    return _save_account(cookie, source="manual", force=force)


@bp.post("/parse-cookie")
def parse_cookie():
    """Cookie 智能提取器（v2 bug6：降低抓包定位成本）。

    body: {"text": "任意粘贴的抓包内容/整段请求头"}
    返回：提取到的 Cookie 串、键值清单（sessionid 等关键键高亮）、来源提示
    （只做解析不保存——用户确认后再调 /manual 保存）
    """
    payload = strict_json_payload()
    result = cookie_service.parse_cookie_from_any_text(payload.get("text") or "")
    return ok(result)


def _save_account(cookie: str, source: str, force: bool = False):
    """校验有效性 → 加密入库（替换旧 active 账号的登录态）。

    校验失败按四类给可操作建议（v4 条1①：「写入失败原因不明」要讲清为什么、怎么办）。
    force=True：凭证键齐全时跳过真实校验（风控拦截场景的出口——采集时再实测）。
    """
    client = DouyinClient(cookie=cookie, mock=False)
    detail = client.validate_cookie_detail()
    if not detail["ok"]:
        # force 出口：结构完整（非 missing_auth_keys）时允许强制保存
        if force and detail["reason"] != "missing_auth_keys":
            pass  # 跳过校验直接入库（cookie_status 记 unknown，采集前会再验）
        else:
            force_hint = ""
            if detail["reason"] == "risk_control" and cookie_service.validate_cookie_shape(cookie):
                force_hint = "。凭证键看起来完整，也可点「强制保存（跳过校验）」先入库，实际采集时会再验证"
            return fail(
                f"{detail['message']}。{detail['suggestion']}。"
                f"（提示：不配 Cookie 也可以用「单条视频链接入库」收录公开视频）{force_hint}",
                code=1002,
                data={"reason": detail["reason"], "force_available": cookie_service.validate_cookie_shape(cookie)},
            )
    # 单 active：旧账号置 inactive（保留历史数据）
    DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).update(
        {"is_active": 0}
    )
    account = DouyinAccount(
        user_id=current_user.id,
        cookie_cipher=crypto_service.encrypt(cookie),
        # force 保存时校验未实测——记 unknown（采集前会再验证），不冒充 valid
        cookie_status="valid" if detail["ok"] else "unknown",
        last_checked_at=datetime.now() if detail["ok"] else None,
        source=source,
        is_active=1,
    )
    db.session.add(account)
    db.session.commit()
    audit_service.log("cookie.update", {"source": source, "valid": detail["ok"]}, user_id=current_user.id)
    msg = "登录态已保存且校验有效" if detail["ok"] else "登录态已强制保存（未实测校验，采集时将再次验证）"
    return ok(account.to_dict(), msg=msg)


@bp.post("/qr-login/start")
def qr_login_start():
    """v1.5 1.1 应用内扫码登录：打开有头浏览器（持久 profile），用户抖音 App 扫码。

    登录窗口与采集共用同一浏览器 profile——不迁移 Cookie（UIFID 同源）。
    登录成功后 Cookie 额外加密入库作备份/健康指标（采集以 profile 为准）。
    """
    from app.adapters.douyin import profile_login

    result = profile_login.start(headless=False)
    return ok(result, msg=result.get("msg") or "登录窗口已打开，请用抖音 App 扫码")


@bp.get("/qr-login/status")
def qr_login_status():
    """扫码登录状态轮询（前端 2s 一次）。"""
    from app.adapters.douyin import profile_login

    return ok(profile_login.status())


@bp.post("/qr-login/cancel")
def qr_login_cancel():
    """取消扫码登录（窗口线程自行收尾）。"""
    from app.adapters.douyin import profile_login

    profile_login.cancel()
    return ok(msg="已取消登录")


@bp.post("/qr-login/commit")
def qr_login_commit():
    """登录成功后提交：取走 Cookie 串（即焚）→ 加密入库（备份/健康指标）。"""
    from app.adapters.douyin import profile_login

    cookie = profile_login.take_cookie()
    if not cookie:
        return fail("登录尚未完成（或 Cookie 已提交过），请先扫码登录", code=1002)
    # 扫码成功本身即登录证明（真实浏览器会话）；force 跳过 HTTP 二次校验
    # ——刚登录的 Cookie 打接口也常被 Argus 403，误判过期会让用户反复扫码
    return _save_account(cookie, source="qr", force=True)


@bp.post("/bili-qr/start")
def bili_qr_start():
    """v1.5 1.2 B站网页扫码：生成二维码（前端渲染 + 轮询 poll）。"""
    from app.adapters.bilibili import qrcode as bili_qr

    try:
        return ok(bili_qr.create_qrcode(), msg="二维码已生成，请用哔哩哔哩 App 扫码")
    except Exception as exc:
        return fail(f"二维码生成失败：{str(exc)[:120]}", code=1002)


@bp.post("/bili-qr/poll")
def bili_qr_poll():
    """轮询扫码状态；成功时回 cookie 串（前端再调 commit 保存）。"""
    from app.adapters.bilibili import qrcode as bili_qr

    payload = strict_json_payload()
    key = (payload.get("qrcode_key") or "").strip()
    if not key:
        return fail("缺少 qrcode_key", code=400)
    return ok(bili_qr.poll_qrcode(key))


@bp.post("/bili-qr/commit")
def bili_qr_commit():
    """扫码成功后保存 B站登录态（存设置键 bili_cookie，与手动/自动通道同口径）。"""
    from app.services import settings_service

    payload = strict_json_payload()
    cookie = (payload.get("cookie") or "").strip()
    if "SESSDATA=" not in cookie:
        return fail("Cookie 缺少 SESSDATA，请重新扫码", code=1002)
    settings_service.save({
        "bili_cookie": cookie,
        "bili_cookie_status": "valid",
        "bili_cookie_checked_at": datetime.now().isoformat(timespec="seconds"),
    })
    audit_service.log("bili.cookie_saved", {"source": "qr"}, user_id=current_user.id)
    return ok({"configured": True}, msg="B站登录态已保存（扫码）")


@bp.get("/<int:account_id>")
def get_account(account_id: int):
    """单账号详情（Cookie 只回状态）。"""
    account = db.session.get(DouyinAccount, account_id)
    if account is None or account.user_id != current_user.id:
        return fail("账号不存在", code=404)
    return ok(account.to_dict())


@bp.post("/<int:account_id>/validate")
def validate(account_id: int):
    """手动触发 Cookie 有效性校验（更新状态与最近校验时间）。"""
    account = db.session.get(DouyinAccount, account_id)
    if account is None or account.user_id != current_user.id:
        return fail("账号不存在", code=404)
    cookie = crypto_service.try_decrypt(account.cookie_cipher) or ""
    detail = DouyinClient(cookie=cookie).validate_cookie_detail()
    account.cookie_status = "valid" if detail["ok"] else "invalid"
    account.last_checked_at = datetime.now()
    db.session.commit()
    audit_service.log("cookie.validate", {"valid": detail["ok"], "reason": detail["reason"]}, user_id=current_user.id)
    if detail["ok"]:
        return ok({"valid": True}, msg="校验有效")
    return fail(f"{detail['message']}。{detail['suggestion']}", code=1002, data={"reason": detail["reason"]})


@bp.post("/bili/clear")
def clear_bili():
    """清空 B站登录态（报告#7：B站卡此前无清空入口，与抖音卡不同构）。

    bili_cookie 存 settings 敏感键（Fernet 加密）；置空后历史数据保留，
    健康态随下次校验自动回到「未配置」。
    """
    from app.services import settings_service

    # 只清 bili_cookie 本体——健康状态键由下次校验自动刷新（避免 save 对状态键做格式校验拦路）
    settings_service.save({"bili_cookie": ""})
    audit_service.log("cookie.bili_clear", {}, user_id=current_user.id)
    return ok(msg="已清空 B站登录态（已采集数据保留）")


@bp.delete("/<int:account_id>")
def delete(account_id: int):
    """删除登录态（AC-5.1-4：Cookie 清除、任务停止、历史数据保留）。"""
    account = db.session.get(DouyinAccount, account_id)
    if account is None or account.user_id != current_user.id:
        return fail("账号不存在", code=404)
    # 停止该账号相关运行中任务
    CollectTask.query.filter(
        CollectTask.account_id == account_id,
        CollectTask.status.in_(["pending", "running"]),
    ).update({"status": "aborted", "last_error": "登录态已删除"})
    db.session.delete(account)
    db.session.commit()
    # P1：同步清除持久浏览器 profile（否则 Edge 缓存/登录态 100~500MB 清不掉）
    profile_note = ""
    try:
        from app.adapters.douyin.browser_client import BrowserDouyinClient, profile_dir

        if not BrowserDouyinClient.browser_busy():
            import shutil

            d = profile_dir()
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
                d.mkdir(parents=True, exist_ok=True)
                profile_note = "，浏览器登录 profile 已清除"
    except Exception as exc:
        logger.warning("浏览器 profile 清除失败（不影响登录态删除）：%s", exc)
    audit_service.log("cookie.delete", {"account_id": account_id}, user_id=current_user.id)
    return ok(msg=f"登录态已删除，已采集数据保留{profile_note}")
