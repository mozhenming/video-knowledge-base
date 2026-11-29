# -*- coding: utf-8 -*-
"""
认证 API

职责：本地登录/登出/改密/当前用户（PRD 4.3 单用户本地登录）。
安全：登录错误递增锁定（错 5 次锁 1 分钟，之后每再错 2 次翻倍、8 分钟封顶）；
     密码用 werkzeug 哈希比对。
"""
from __future__ import annotations

import time

from flask import Blueprint, jsonify, request, session
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import db
from app.models import User
from app.services import audit_service
from app.api.common import strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("auth", __name__)

# 登录防爆破（0.5）：错误 5 次锁 1 分钟，之后每再错 2 次翻倍（1→2→4→8 分钟封顶）
_login_state: dict[str, dict] = {}  # username -> {"fails": int, "locked_until": float}
_FAILS_TO_LOCK = 5          # 首次锁定门槛
_EXTRA_FAILS_PER_DOUBLE = 2  # 之后每再错 2 次锁定时长翻倍
_LOCK_BASE = 60.0           # 首次锁 1 分钟
_LOCK_MAX = 480.0           # 封顶 8 分钟

# 密保答案重置同样防爆破：答案可比对就必须限次，否则可离线字典爆破后接管账号
# 10 分钟窗口内累计错 5 次即锁定（与响应文案「请 10 分钟后再试」一致）
_LOCK_WINDOW = 600.0
_LOCK_THRESHOLD = 5
_reset_failures: list[float] = []


def _lock_duration(fails: int) -> float:
    """按累计失败次数计算本次锁定时长（秒）：第 1 次锁 60s，每再错 2 次翻倍，480s 封顶。"""
    if fails < _FAILS_TO_LOCK:
        return 0.0
    rounds = (fails - _FAILS_TO_LOCK) // _EXTRA_FAILS_PER_DOUBLE + 1
    return min(_LOCK_BASE * (2 ** (rounds - 1)), _LOCK_MAX)


def _prune_login_state() -> None:
    """20261111 审计修复（资源泄漏）：_login_state 原无任何清理——恶意脚本轮换用户名
    可使条目无界增长。超上限时淘汰「锁定已过期」的条目（锁定中的保留，维持锁定强度）。"""
    if len(_login_state) <= 512:
        return
    now = time.time()
    for name in list(_login_state.keys()):
        if len(_login_state) <= 512:
            break
        st = _login_state.get(name)
        if st is not None and st["locked_until"] <= now:
            _login_state.pop(name, None)


def _lock_info(username: str) -> dict | None:
    """账号锁定状态：锁定中返回 {"locked": True, "remain": 剩余秒}；否则 {"locked": False, "fails": 已错次数}。"""
    st = _login_state.get(username)
    if not st:
        return None
    now = time.time()
    if st["locked_until"] > now:
        return {"locked": True, "remain": int(st["locked_until"] - now) + 1}
    return {"locked": False, "fails": st["fails"]}


def _reset_locked() -> bool:
    """密保重置是否处于锁定窗口内（单账号，全局计数）。"""
    global _reset_failures
    now = time.time()
    _reset_failures = [t for t in _reset_failures if now - t < _LOCK_WINDOW]
    return len(_reset_failures) >= _LOCK_THRESHOLD


@bp.post("/login")
def login():
    """登录：校验用户名密码；递增锁定（0.5：错 5 次锁 1 分钟，之后每再错 2 次翻倍，8 分钟封顶）。

    响应附 lock 信息（前端显示剩余次数/锁定倒计时）：
    {"locked": bool, "remain": 秒, "fails_left": 剩余可错次数}
    """
    payload = strict_json_payload()
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""
    if not username or not password:
        return fail("请输入用户名和密码")

    info = _lock_info(username)
    if info and info["locked"]:
        return fail(f"失败次数过多，账号已锁定，请 {info['remain']} 秒后再试", code=403,
                    data={"locked": True, "remain": info["remain"]})

    user = User.query.filter_by(username=username).first()
    if user is None or not user.check_password(password):
        _prune_login_state()
        st = _login_state.setdefault(username, {"fails": 0, "locked_until": 0.0})
        st["fails"] += 1
        audit_service.log("auth.login_failed", {"username": username})
        fails = st["fails"]
        # 锁定触发：首次到 5 次；之后每再错 2 次（第 7/9/11… 次）触发翻倍锁定
        if fails >= _FAILS_TO_LOCK and (fails - _FAILS_TO_LOCK) % _EXTRA_FAILS_PER_DOUBLE == 0:
            duration = _lock_duration(fails)
            st["locked_until"] = time.time() + duration
            mins = int(duration // 60) or 1
            return fail(f"用户名或密码错误，失败 {fails} 次——账号已锁定 {mins} 分钟",
                        code=403,
                        data={"locked": True, "remain": int(duration) + 1})
        if fails < _FAILS_TO_LOCK:
            left = _FAILS_TO_LOCK - fails
            return fail(f"用户名或密码错误（再错 {left} 次将锁定 1 分钟）", code=401,
                        data={"locked": False, "fails_left": left})
        left = _EXTRA_FAILS_PER_DOUBLE - (fails - _FAILS_TO_LOCK) % _EXTRA_FAILS_PER_DOUBLE
        return fail(f"用户名或密码错误（再错 {left} 次将重新锁定）", code=401,
                    data={"locked": False, "fails_left": left})

    login_user(user)
    session["user_id"] = user.id
    session.permanent = True  # BUG-12 修：Cookie 从会话级变为按 PERMANENT_SESSION_LIFETIME 持久化
    _login_state.pop(username, None)
    audit_service.log("auth.login", {"username": username}, user_id=user.id)
    return ok(user.to_dict(), msg="登录成功")


@bp.post("/logout")
@login_required
def logout():
    """登出：清除会话。

    体验修（20261118）：免密登录开启时登出会被 auto-login 立即登回（历史 #3）——
    响应带 auto_login_enabled 标志与明确提示，前端据此 toast 而非「静默弹回」。
    """
    logout_user()
    session.pop("user_id", None)
    from app.services import settings_service

    auto_login = (settings_service.get("local_auto_login", "0") or "0").strip() == "1"
    return ok({"auto_login_enabled": auto_login},
              msg="已退出登录" if not auto_login
              else "免密登录开启中，退出后将自动重新进入；共享电脑请先到「设置 → 账户与安全」关闭免密")


@bp.post("/password")
@login_required
def change_password():
    """修改密码：校验旧密码后设置新密码（哈希存储）。"""
    payload = strict_json_payload()
    old_pwd = payload.get("old_password") or ""
    new_pwd = payload.get("new_password") or ""
    if len(new_pwd) < 6:
        return fail("新密码至少 6 位")
    user = User.query.get(current_user.id)
    if user is None or not user.check_password(old_pwd):
        return fail("旧密码错误")
    user.set_password(new_pwd)
    from app.extensions import db

    db.session.commit()
    audit_service.log("auth.password_change", user_id=user.id)
    return ok(msg="密码已修改")


@bp.get("/me")
@login_required
def me():
    """当前用户信息（含向导完成标志与合规状态，供前端首屏路由）。"""
    from app.services import settings_service

    consent = bool(settings_service.get("consent_accepted_at"))
    configured = bool(settings_service.get("llm_base_url") and settings_service.get("llm_model"))
    return ok(
        {
            "user": current_user.to_dict(),
            "consent_accepted": consent,
            "llm_configured": configured,
        }
    )


# ---- 忘记密码（密保找回）与免密登录（v2 建议4）----

@bp.get("/security-question")
def security_question():
    """免登录获取密保问题（登录页「忘记密码」用）。"""
    from app.services import settings_service

    question = settings_service.get("security_question")
    return ok({"question": question or ""})


@bp.post("/reset-password")
def reset_password():
    """通过密保答案重置密码。

    body: {"answer": "...", "new_password": "..."}
    """
    from app.services import audit_service, settings_service

    payload = strict_json_payload()
    answer = (payload.get("answer") or "").strip()
    new_pwd = payload.get("new_password") or ""
    if len(new_pwd) < 6:
        return fail("新密码至少 6 位")
    if _reset_locked():
        audit_service.log("auth.reset_locked")
        return fail("尝试次数过多，请 10 分钟后再试", code=403)
    saved = settings_service.get("security_answer")  # 内部返回明文
    if not saved:
        return fail("尚未设置密保问题，请联系管理员在设置页补设（或查看部署说明）")
    # 答案比对（不区分大小写、去首尾空格）；恒时比较防计时侧信道
    import hmac

    if not hmac.compare_digest(saved.strip().lower().encode("utf-8"),
                               answer.lower().encode("utf-8")):
        _reset_failures.append(time.time())
        audit_service.log("auth.reset_failed", {"reason": "answer_mismatch"})
        return fail("密保答案不正确", code=403)
    _reset_failures.clear()
    user = User.query.filter_by(username="admin").first()
    if user is None:
        return fail("账号不存在", code=404)
    user.set_password(new_pwd)
    db.session.commit()
    audit_service.log("auth.reset_password", {"method": "security_qa"}, user_id=user.id)
    return ok(msg="密码已重置，请用新密码登录")


@bp.post("/auto-login")
def auto_login():
    """免密登录：设置中开启「无需密码登录」后，启动时自动建会话（私人设备场景）。

    为什么可接受：单机本机应用、服务只绑定 127.0.0.1；开关默认关，
    由用户显式开启（设置页有风险提示）。
    """
    from app.services import settings_service

    if settings_service.get("local_auto_login", "0") != "1":
        return fail("未开启免密登录", code=403)
    user = User.query.filter_by(username="admin").first()
    if user is None:
        return fail("账号不存在", code=404)
    login_user(user)
    session["user_id"] = user.id
    session.permanent = True  # BUG-12 修：与密码登录同款持久化
    audit_service.log("auth.auto_login", user_id=user.id)
    return ok(user.to_dict(), msg="已免密进入")
