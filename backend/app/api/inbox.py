# -*- coding: utf-8 -*-
"""零摩擦入库入口（v1.5 1.5）：书签脚本 → 本地 /inbox 确认页。

用户在抖音/B站/YouTube 页面点书签 → 浏览器顶层导航到
`http://127.0.0.1:<port>/inbox?url=...&title=...&token=...` → 确认页展示
平台/标题/是否已入库 → 点「入库」后走 single_import_impl（后台线程）。

安全边界（本地单机仍要防误用）：
- token 校验（设置键 inbox_token，未配置则端点拒绝——不默认开放）
- 域名白名单：只接受 douyin/v.douyin/bilibili/b23.tv/youtube/youtu.be
- URL 规范化去跟踪参数；按 (platform, aweme_id) 去重
- 限频 10 次/分钟；请求体小；拒绝 file:// 与内网地址（SSRF）
- 顶层导航（不用 fetch 从外站 POST localhost）——规避 CSP/LNA 拦截
"""
from __future__ import annotations

import logging
import re
import time
from collections import deque
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from flask import Blueprint, request
from flask_login import login_user

from app.models import User
from app.services import settings_service
from app.utils.result import fail, ok

bp = Blueprint("inbox", __name__)
logger = logging.getLogger(__name__)

# 域名白名单（含分享短链域）
_ALLOWED_HOSTS = (
    "douyin.com", "v.douyin.com", "iesdouyin.com",
    "bilibili.com", "b23.tv", "biliapi.net",
    "youtube.com", "youtu.be",
)
_TRACKING_PREFIXES = ("utm_", "share_", "from_", "is_from_", "enter_method",
                      "enter_from", "timestamp", "unique_id")
_RATE_WINDOW = 60.0
_RATE_MAX = 10
_hits: deque = deque()


def _rate_ok() -> bool:
    now = time.time()
    while _hits and now - _hits[0] > _RATE_WINDOW:
        _hits.popleft()
    if len(_hits) >= _RATE_MAX:
        return False
    _hits.append(now)
    return True


def _check_token(token: str) -> bool:
    """inbox 口令校验（设置键 inbox_token；未配置=入口关闭）。恒时比较防计时侧信道。"""
    import hmac

    expected = (settings_service.get("inbox_token", "") or "").strip()
    return bool(expected) and hmac.compare_digest((token or "").encode("utf-8"),
                                                   expected.encode("utf-8"))


def normalize_url(url: str) -> str | None:
    """校验域名白名单 + 规范化（去跟踪参数）；不合法返回 None。"""
    url = (url or "").strip()
    if not url:
        return None
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        return None  # 拒绝 file:// 等
    host = (p.hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or re.match(r"10\.|192\.168\.", host):
        return None  # 不接受内网地址（SSRF）
    if not any(host == h or host.endswith("." + h) for h in _ALLOWED_HOSTS):
        return None
    pairs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith(_TRACKING_PREFIXES)]
    return urlunparse((p.scheme, p.netloc, p.path, p.params,
                       urlencode(pairs), ""))  # 去 fragment


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "douyin" in host or host.endswith("iesdouyin.com"):
        return "douyin"
    if "bilibili" in host or host.endswith("b23.tv"):
        return "bilibili"
    return "youtube"


def _existing(url: str, platform: str) -> dict | None:
    """按 URL/视频 ID 判定是否已入库（确认页展示"已存在"）。"""
    from app.services.douyin_collector import extract_aweme_id as _dy_id
    from app.adapters.bilibili.client import _normalize_vid as _bili_id
    from app.adapters.youtube.client import _normalize_yt_id as _yt_id
    from app.models import VideoCard

    vid = ""
    try:
        if platform == "douyin":
            vid = _dy_id(url) or ""
        elif platform == "bilibili":
            vid = _bili_id(url) or ""
        else:
            vid = _yt_id(url) or ""
    except Exception:
        vid = ""
    if not vid:
        return None
    v = VideoCard.query.filter_by(platform=platform, aweme_id=vid).first()
    return {"exists": v is not None, "video_id": vid,
            "title": v.title if v else ""} if vid else None


@bp.get("/inbox-page")
def inbox_page():
    """书签脚本落点：渲染确认页（极简 HTML，不进 Vue 构建）。"""
    url = request.args.get("url") or ""
    title = request.args.get("title") or ""
    token = request.args.get("token") or ""
    # 安全修（20261118）：限频提前到 token 校验之前——失败路径同样计数，
    # 否则恶意页面可对错误 token 无限爆破（正确 token 的正常使用不受影响）
    if not _rate_ok():
        return ("操作太频繁，请稍后再试", 429)
    if not _check_token(token):
        return ("token 无效或未配置（设置 → 零摩擦入口 生成书签）", 403)
    # 安全修（中危反射 XSS）：esc 提前+引号转义——value 属性上下文可闭合注入事件属性；
    # 错误分支回显用户 url 必须转义（旧版裸回显进 text/html=反射 XSS）
    def esc(s: str) -> str:
        return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;"))
    clean = normalize_url(url)
    if not clean:
        return (f"不支持的链接：{esc(url[:80])}", 400)
    platform = detect_platform(clean)
    existing = _existing(clean, platform)
    exists_html = ""
    if existing and existing["exists"]:
        exists_html = ("<p style='color:#b45309'>⚠ 该视频已在库中：《"
                       + esc(existing["title"]) + "》——点入库只更新元数据</p>")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>入库确认</title>
<body style="font-family:'Microsoft YaHei',sans-serif;max-width:560px;margin:40px auto;color:#1f2937">
<h2>加入知识库</h2>
<p><b>平台：</b>{platform}</p>
<p><b>标题：</b>{esc(title) or '（页面未提供）'}</p>
<p><b>链接：</b>{esc(clean)}</p>
{exists_html}
<form method="post" action="/api/inbox">
  <input type="hidden" name="url" value="{esc(clean)}">
  <input type="hidden" name="title" value="{esc(title)}">
  <input type="hidden" name="token" value="{esc(token)}">
  <button style="padding:10px 24px;background:#2563eb;color:#fff;border:0;border-radius:6px;cursor:pointer">
    入库</button>
  <a href="about:blank" onclick="window.close()" style="margin-left:16px">取消</a>
</form>
<p style="color:#6b7280;font-size:13px;margin-top:24px">入库在后台执行，可在「采集任务」查看进度。</p>
</body></html>"""


@bp.post("/inbox")
def inbox_submit():
    """确认入库：去重校验 → 后台 single_import_impl。"""
    url = (request.form.get("url") or (request.get_json(silent=True) or {}).get("url") or "").strip()
    title = (request.form.get("title") or (request.get_json(silent=True) or {}).get("title") or "").strip()
    token = (request.form.get("token") or (request.get_json(silent=True) or {}).get("token") or "").strip()
    # 安全修（20261118）：限频提前（同 inbox-page）——失败路径同样计数防爆破
    if not _rate_ok():
        return fail("操作太频繁，请稍后再试", code=429)
    if not _check_token(token):
        return fail("token 无效或未配置", code=403)
    clean = normalize_url(url)
    if not clean:
        return fail("不支持的链接（仅接受抖音/B站/YouTube 公开链接）", code=400)
    platform = detect_platform(clean)
    existing = _existing(clean, platform)
    if existing and existing["exists"]:
        return ok({"video_id": existing["video_id"], "created": False},
                  msg=f"《{existing['title'][:30]}》已在库，未重复建档")

    import threading

    import app as app_pkg
    from app.api.imports import single_import_impl

    result: dict = {}

    def _worker():
        # P0 修复：Flask-SQLAlchemy 需要 app_context（裸线程访问 db.session 必炸）；
        # single_import_impl 返回 Flask Response，取 get_json() 转 dict
        # P1-0a（20261111）：后台线程补请求上下文+登录态——single_import_impl 内部用
        # current_user.id，裸线程匿名必炸「'NoneType' object has no attribute 'id'」
        try:
            with app_pkg._current_app.app_context(), app_pkg._current_app.test_request_context():
                    try:
                        # inbox 为免登录 token 端点——单用户系统注入 owner 登录态
                        # （single_import_impl 内部 current_user.id 依赖登录态）
                        _u = User.query.order_by(User.id).first()
                        if _u is not None:
                            login_user(_u)
                    except Exception:
                        logger.warning("inbox 线程登录态注入失败（继续按匿名尝试）", exc_info=True)
                    resp = single_import_impl({"url": clean, "ai_level": "basic",
                                               "fetch_transcript": True})
                    try:
                        payload = resp.get_json() if hasattr(resp, "get_json") else resp
                    except Exception as exc:
                        logger.warning("inbox 结果解析失败（按空结果处理）：%s", exc)
                        payload = {}
                    if isinstance(payload, dict):
                        result.update(payload)
                    else:
                        result.update(code=1001, msg="入库返回异常")
        except Exception:
            logger.exception("inbox 入库失败")
            # P1-0a：错误中文化兜底——不把英文异常原文透给用户（B1.7 无栈泄漏）
            result.update(code=1001, msg="入库失败：内部处理异常，请查看 logs/app.log 或重试")

    t = threading.Thread(target=_worker, daemon=True, name="inbox-import")
    t.start()
    t.join(timeout=90)  # 单条入库通常 10~60s
    if t.is_alive() or not result:
        # B4 修复：超时/无结果 ≠ 成功——如实报"处理中"，不谎报已入库
        return ok({"created": None, "platform": platform, "processing": True},
                  msg="入库仍在后台处理，请稍后在「采集任务」查看结果")
    if result.get("code") == 0:
        return ok({"created": True, "platform": platform},
                  msg=result.get("msg") or "已入库")
    return fail(result.get("msg") or "入库失败", code=result.get("code") or 1001)
