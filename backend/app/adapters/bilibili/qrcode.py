# -*- coding: utf-8 -*-
"""B站网页扫码登录（v1.5 1.2）。

官方网页扫码流程（参考实现思路：lycohana/BiliSum，MIT）：
- 生成：`https://passport.bilibili.com/x/passport-login/web/qrcode/generate`
  → 返回 `url`（二维码内容）与 `qrcode_key`，有效期约 180 秒
- 轮询：`https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=...`
  → `data.code`：86101 待扫码 / 86090 已扫待确认 / 86038 已过期 / 0 成功
  成功时 Set-Cookie 里带 SESSDATA/bili_jct/DedeUserID/buvid3，从响应 cookie 提取

边界：不做自动刷新（B站刷新链需要 ac_time_value，未保存）；过期让用户重扫。
"""
from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

API_HOST = "https://passport.bilibili.com"
_GENERATE = f"{API_HOST}/x/passport-login/web/qrcode/generate"
_POLL = f"{API_HOST}/x/passport-login/web/qrcode/poll"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

# 轮询状态码 → 语义（B站官方约定）
_POLL_CODES = {86101: "pending", 86090: "scanned", 86038: "expired"}

_NEED_KEYS = ("SESSDATA", "bili_jct")


def create_qrcode(timeout: float = 15.0) -> dict:
    """生成登录二维码。

    返回：{"qr_url": 二维码内容, "qrcode_key": 轮询键, "expires_in": 180}
    """
    r = httpx.get(_GENERATE, params={"source": "main-fe-header"},
                  headers={"User-Agent": _UA, "Referer": "https://www.bilibili.com/"},
                  timeout=timeout, trust_env=False)
    r.raise_for_status()
    body = r.json()
    if body.get("code") != 0:
        raise RuntimeError(f"B站二维码生成失败：{body.get('message', '')[:80]}")
    data = body.get("data") or {}
    url = data.get("url") or ""
    key = data.get("qrcode_key") or ""
    if not url or not key:
        raise RuntimeError("B站二维码响应缺少 url/qrcode_key（接口可能已改版）")
    return {"qr_url": url, "qrcode_key": key,
            "expires_in": int(data.get("expires_in") or 180)}


def _cookies_from_response(resp) -> str:
    """从轮询响应提取 B站 Cookie 串（Set-Cookie jar → k=v; k=v）。"""
    pairs = []
    for c in resp.cookies.jar:
        pairs.append(f"{c.name}={c.value}")
    return "; ".join(pairs)


def poll_qrcode(qrcode_key: str, timeout: float = 15.0) -> dict:
    """轮询扫码状态。

    返回：{"status": "pending|scanned|expired|ok|failed", "cookie": "..."(仅 ok), "msg": "..."}
    """
    try:
        r = httpx.get(_POLL, params={"qrcode_key": qrcode_key},
                      headers={"User-Agent": _UA, "Referer": "https://www.bilibili.com/"},
                      timeout=timeout, trust_env=False)
        r.raise_for_status()
        body = r.json()
    except Exception as exc:
        logger.warning("B站扫码轮询失败：%s", exc)
        return {"status": "failed", "msg": f"轮询失败：{str(exc)[:80]}"}
    if body.get("code") != 0:
        return {"status": "failed", "msg": f"轮询接口错误：{body.get('message', '')[:80]}"}
    data = body.get("data") or {}
    code = data.get("code")
    if code in _POLL_CODES:
        return {"status": _POLL_CODES[code],
                "msg": {"pending": "等待扫码", "scanned": "已扫码，请在手机上确认",
                        "expired": "二维码已过期，请重新生成"}[_POLL_CODES[code]]}
    if code != 0:
        return {"status": "failed", "msg": f"扫码失败（code={code}）"}
    # 成功：cookie 来自响应 Set-Cookie；个别环境需用 cookie_info 字段兜底
    cookie = _cookies_from_response(r)
    if not cookie:
        info = (data.get("cookie_info") or {}).get("cookies") or []
        cookie = "; ".join(f"{c.get('name')}={c.get('value')}" for c in info if c.get("name"))
    if not all(k in cookie for k in _NEED_KEYS):
        return {"status": "failed", "msg": "登录成功但未取到 SESSDATA（请重试）"}
    return {"status": "ok", "cookie": cookie, "msg": "登录成功"}
