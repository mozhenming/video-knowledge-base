# -*- coding: utf-8 -*-
"""
Cookie 健康服务（0.3：登录过期强提示；v1.5 1.3 三态判定）

职责：
- 启动后台线程自动校验抖音/B站 Cookie（真实打接口），结果落库
- 给前端横幅/设置红标提供统一状态查询（读库，不打网络）

状态口径（v1.5 三态）：
- valid / invalid（登录态确实过期/无效）/ risk（被风控拦截——不是过期！）/
  network（网络失败）/ unknown（未实测）/ missing（未配置）
判定纪律：**只有 auth 类失败才置 invalid**；risk/network 保留上次有效状态，
避免「风控 403 被误报成登录过期，用户反复重登」。
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_HINTS = {
    "valid": "登录态有效",
    "invalid": "登录态已过期/无效——请在「设置 → 账号」重新获取",
    "risk": "请求被风控拦截（登录态可能仍有效）——建议稍后重试，不要反复重登",
    "network": "网络异常未能校验登录态——检查网络/代理后重试",
    "unknown": "登录态未实测校验——采集时将再次验证",
    "missing": "未配置登录态（公开内容可直接采集）",
}
# 非过期类失败（保留上次有效状态）
_NON_AUTH_STATUSES = ("risk", "network")

# 到期预警阈值（sid_guard 判定的 expires_at 剩余不足此时长 → 横幅预警）
_EXPIRY_WARN_DAYS = 3


def status_from_detail(detail: dict) -> str:
    """把 validate_cookie_detail 的分类 reason 映射到三态状态。

    missing_auth_keys / rejected → invalid（真过期）
    risk_control → risk；network → network；ok → valid
    """
    if detail.get("ok"):
        return "valid"
    reason = detail.get("reason") or ""
    if reason in ("risk_control",):
        return "risk"
    if reason in ("network",):
        return "network"
    return "invalid"


def _apply_status(acc, new_status: str, detail_reason: str = "") -> str:
    """写入账号状态（risk/network 不覆盖已有 valid）。

    返回最终生效状态。
    """
    old = acc.cookie_status or "unknown"
    if new_status in _NON_AUTH_STATUSES and old in ("valid", "unknown"):
        # 保留上次状态，只更新校验时间（用户不被误报过期）
        effective = old
    else:
        effective = new_status
    acc.cookie_status = effective
    acc.last_checked_at = datetime.now()
    return effective


def run_check_async(app_instance) -> None:
    """启动后台线程校验两平台 Cookie（不阻塞启动；失败仅记日志）。"""

    def _worker():
        try:
            with app_instance.app_context():
                _check_douyin()
                _check_bilibili()
        except Exception as exc:
            logger.warning("Cookie 启动校验异常（不影响服务）：%s", exc)

    threading.Thread(target=_worker, daemon=True, name="cookie-health").start()


def _check_douyin() -> None:
    """抖音：复用 DouyinClient.validate_cookie_detail 真实校验并落库（三态）。"""
    from app.extensions import db
    from app.models import DouyinAccount
    from app.services import crypto_service

    acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
    if acc is None:
        return
    try:
        from app.adapters.douyin.client import DouyinClient

        cookie = crypto_service.try_decrypt(acc.cookie_cipher) or ""
        detail = DouyinClient(cookie=cookie, mock=False).validate_cookie_detail()
        status = status_from_detail(detail)
        eff = _apply_status(acc, status, detail.get("reason") or "")
        db.session.commit()
        logger.info("抖音 Cookie 启动校验：%s（探测 %s）", eff, detail.get("reason") or "ok")
    except Exception as exc:
        # P3 修（20261118）：异常回滚——脏 cookie_status 曾留 session 被后续提交连带入库
        from app.extensions import db

        db.session.rollback()
        logger.warning("抖音 Cookie 校验失败（保留原状态）：%s", exc)


def _check_bilibili() -> None:
    """B站：nav 接口判定，结果存设置键（无账号表）。

    nav 响应 code：0=已登录 / -101=未登录（invalid）/ -352|-412=风控（risk）；
    网络异常 → network。BilibiliClient._get 只回 data，业务码从异常文本解析。
    """
    from app.services import settings_service

    bili_cookie = (settings_service.get("bili_cookie", "") or "").strip()
    if not bili_cookie:
        return
    status = "unknown"
    try:
        from app.adapters.bilibili.client import BilibiliClient

        client = BilibiliClient(cookie=bili_cookie)
        data = client._get("/x/web-interface/nav", allow_codes=(-101,))
        status = "valid" if data.get("isLogin") else "invalid"
    except Exception as exc:
        text = str(exc)
        if "code=-352" in text or "code=-412" in text:
            status = "risk"
        elif "code=-101" in text:
            status = "invalid"
        elif any(k in text.lower() for k in ("timeout", "timed out", "connection",
                                             "ssl", "网络", "超时")):
            status = "network"
        else:
            status = "unknown"
        logger.warning("B站 Cookie 校验失败（记 %s）：%s", status, exc)
    # risk/network 不覆盖已有 valid
    old = settings_service.get("bili_cookie_status", "unknown") or "unknown"
    if status in _NON_AUTH_STATUSES and old in ("valid", "unknown"):
        status = old
    settings_service.save({
        "bili_cookie_status": status,
        "bili_cookie_checked_at": datetime.now().isoformat(timespec="seconds"),
    })
    logger.info("B站 Cookie 启动校验：%s", status)


# ---- 到期预警（sid_guard best-effort 解析）----


def parse_sid_guard_expiry(cookie: str) -> datetime | None:
    """从抖音 sid_guard 解析到期时间（URL decode 后按 | 分段：issue_ts|...|duration）。

    best-effort：格式变化/解析失败返回 None（预警只是辅助，不作为有效性结论）。
    """
    from urllib.parse import unquote

    import re

    m = re.search(r"(?:^|;\s*)sid_guard=([^;]+)", cookie or "")
    if not m:
        return None
    try:
        parts = unquote(m.group(1)).split("|")
        issue = int(parts[1])
        duration = int(parts[2])
        return datetime.fromtimestamp(issue + duration)
    except (IndexError, ValueError, OSError):
        return None


def expiry_summary(cookie: str) -> dict:
    """到期信息：{"expires_at": iso|None, "days_left": n|None, "expiring_soon": bool}。"""
    exp = parse_sid_guard_expiry(cookie)
    if exp is None:
        return {"expires_at": None, "days_left": None, "expiring_soon": False}
    days = (exp - datetime.now()) / timedelta(days=1)
    return {
        "expires_at": exp.isoformat(timespec="seconds"),
        "days_left": int(days),
        "expiring_soon": 0 <= days < _EXPIRY_WARN_DAYS,
    }


def get_health() -> dict:
    """前端横幅/红标数据源（纯读库，零网络）。"""
    from app.models import DouyinAccount
    from app.services import crypto_service, settings_service

    out: dict = {}
    # 抖音
    acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
    if acc is None:
        out["douyin"] = {"configured": False, "status": "missing",
                         "hint": _HINTS["missing"], "checked_at": None}
    else:
        st = acc.cookie_status or "unknown"
        st = st if st in _HINTS else "unknown"
        expiry = {"expires_at": None, "days_left": None, "expiring_soon": False}
        try:
            cookie = crypto_service.try_decrypt(acc.cookie_cipher) or ""
            expiry = expiry_summary(cookie)
        except Exception:
            pass
        hint = _HINTS[st]
        if expiry["expiring_soon"] and st in ("valid", "unknown"):
            hint = f"登录态将于 {expiry['expires_at']} 到期（约 {expiry['days_left']} 天）——建议提前重新扫码"
        out["douyin"] = {
            "configured": True,
            "status": st,
            "hint": hint,
            "checked_at": acc.last_checked_at.isoformat(timespec="seconds")
            if acc.last_checked_at else None,
            **expiry,
        }
    # B站
    bili_cookie = (settings_service.get("bili_cookie", "") or "").strip()
    if not bili_cookie:
        out["bilibili"] = {"configured": False, "status": "missing",
                           "hint": _HINTS["missing"], "checked_at": None}
    else:
        st = settings_service.get("bili_cookie_status", "unknown") or "unknown"
        st = st if st in _HINTS else "unknown"
        out["bilibili"] = {
            "configured": True,
            "status": st,
            "hint": _HINTS[st],
            "checked_at": settings_service.get("bili_cookie_checked_at", "") or None,
        }
    return out
