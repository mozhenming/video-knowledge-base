# -*- coding: utf-8 -*-
"""抖音应用内扫码登录（v1.5 1.1）。

原理：登录窗口与采集共用**同一个持久浏览器 profile**（data/browser_profiles/douyin）——
     抖音 Argus 需要的 UIFID/s_v_web_id 由真实浏览器页面铸造，跨 profile 迁移
     Cookie 会出现 Signature Not Found；因此「扫码即登录本体」，采集时直接复用。
流程：启动有头浏览器（若已有 sessionid 直接判定已登录）→ 轮询 sessionid 出现
     → 成功后优雅退出（让 Chromium 把 cookie/IndexedDB 落盘）→ 读出 Cookie 串
     由调用方加密入库（作备份与健康指标，采集以 profile 为准）。

参考实现思路（读思路，不搬代码）：Hannah2227/douyin-favorite-MyLike（MIT）——
     登录窗口与采集引擎共享同一浏览器身份。
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

# 状态机：idle → opening → waiting_scan → logged_in / cancelled / failed / timeout
_LOCK = threading.Lock()
_state: dict = {
    "state": "idle",
    "msg": "",
    "cookie": "",
    "started_at": None,
}


def status() -> dict:
    """查询登录会话状态（前端轮询）。cookie 只回布尔，不回内容。"""
    with _LOCK:
        s = dict(_state)
    return {
        "state": s["state"],
        "msg": s["msg"],
        "has_cookie": bool(s.get("cookie")),
        "started_at": s["started_at"],
    }


def take_cookie() -> str:
    """取走登录成功后的 Cookie 串（即焚——只交一次，防长期驻留）。"""
    with _LOCK:
        cookie, _state["cookie"] = _state["cookie"], ""
    return cookie


def cancel() -> None:
    """取消登录会话（线程检测到后自行收尾）。"""
    with _LOCK:
        if _state["state"] in ("opening", "waiting_scan"):
            _state["state"] = "cancelled"
            _state["msg"] = "已取消登录"
    logger.info("抖音扫码登录被用户取消")


def start(headless: bool = False, timeout: int = 300) -> dict:
    """启动扫码登录（后台线程；立即返回当前状态）。

    headless=False（默认）：必须可见——用户要拿抖音 App 扫屏幕上的二维码。
    """
    from app.adapters.douyin.browser_client import BrowserDouyinClient

    if BrowserDouyinClient.browser_busy():
        return {"state": "failed", "msg": "浏览器 profile 正被采集任务占用，请等采集完成后再登录"}
    with _LOCK:
        if _state["state"] in ("opening", "waiting_scan"):
            return {"state": _state["state"], "msg": "登录窗口已在进行中"}
        _state.update(state="opening", msg="正在打开登录窗口…", cookie="",
                      started_at=int(time.time()))
    t = threading.Thread(target=_worker, args=(headless, timeout),
                         daemon=True, name="douyin-login")
    t.start()
    return status()


def _set(state: str, msg: str = "", cookie: str = "") -> None:
    with _LOCK:
        _state.update(state=state, msg=msg)
        if cookie:
            _state["cookie"] = cookie


def _cancelled() -> bool:
    with _LOCK:
        return _state["state"] == "cancelled"


def _worker(headless: bool, timeout: int) -> None:
    """登录线程：开有头浏览器 → 轮询 sessionid → 成功收尾。"""
    from app.adapters.douyin.browser_client import BrowserDouyinClient

    client = None
    try:
        client = BrowserDouyinClient(cookie="", headless=headless, persistent=True)
        page = client._ensure_page()
        _set("waiting_scan", "请用抖音 App 扫描浏览器里的二维码登录（约 3 分钟内有效）")
        try:
            page.get("https://www.douyin.com/")
        except Exception as exc:
            logger.warning("打开抖音首页失败（继续等扫码）：%s", exc)

        deadline = time.time() + timeout
        while time.time() < deadline:
            if _cancelled():
                return
            try:
                if client.is_logged_in():
                    # 业务探测：user/self 返回非空即登录态可用（防 cookie 半成品）
                    cookie = client.read_cookies()
                    if cookie:
                        _set("logged_in", "登录成功，登录态已保存到本地", cookie=cookie)
                        logger.info("抖音扫码登录成功（cookie 长度 %d）", len(cookie))
                        return
            except Exception as exc:
                logger.info("登录态探测失败（继续等待）：%s", exc)
            time.sleep(3)
        _set("timeout", f"等待超时（{timeout} 秒）——请重新点「扫码登录」")
    except Exception as exc:
        logger.exception("抖音扫码登录异常")
        _set("failed", f"登录窗口启动失败：{str(exc)[:120]}")
    finally:
        if client is not None:
            try:
                client.close()  # 持久 profile 不删；优雅退出让 cookie 落盘
            except Exception:
                pass
