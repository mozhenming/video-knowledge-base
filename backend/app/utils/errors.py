# -*- coding: utf-8 -*-
"""错误分类工具（0.3：采集失败原因分类展示）。

分类：cookie（登录过期）/ risk（风控拦截）/ network（网络问题）/ other。
前端按分类给不同颜色与处置建议（如 cookie → 引导重新登录态）。
"""
from __future__ import annotations

_COOKIE_MARKS = ("cookie", "登录失效", "登录过期", "未登录", "401",
                 "CookieInvalid", "凭证", "sessionid", "过期")
_RISK_MARKS = ("风控", "403", "412", "risk", "blocked", "拦截",
               "Argus", "验证", "captcha", "签名", "Gnarly")
_NETWORK_MARKS = ("timeout", "超时", "connection", "连接", "network",
                   "DNS", "resolve", "refused", "reset", "502", "503", "504")


def classify_error(text: str) -> str:
    """把错误文本归类：cookie / risk / network / other。

    顺序敏感：cookie 优先（风控文案里常夹带 403，但登录失效更前置可处置）。
    空文本归 other。
    """
    s = (text or "").lower()
    if not s.strip():
        return "other"
    if any(m.lower() in s for m in _COOKIE_MARKS):
        return "cookie"
    if any(m.lower() in s for m in _RISK_MARKS):
        return "risk"
    if any(m.lower() in s for m in _NETWORK_MARKS):
        return "network"
    return "other"


# 前端展示用的分类标签与处置建议
CATEGORY_LABELS = {
    "cookie": "登录过期",
    "risk": "风控拦截",
    "network": "网络问题",
    "other": "其他",
}
CATEGORY_HINTS = {
    "cookie": "请在「设置 → 账号」重新获取登录态后重试",
    "risk": "平台风控拦截——建议降低采集频率或稍后重试",
    "network": "网络不稳定——检查网络/代理后重试",
    "other": "详见错误信息",
}
