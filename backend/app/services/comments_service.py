# -*- coding: utf-8 -*-
"""评论抓取服务（2.3）。

- B站：REST /x/v2/reply（sort=2 热度）——稳定通道
- 抖音：浏览器通道 XHR 拦截 comment/list——反爬狠，**失败自动放弃不重试**、
  限速加倍、风控特征记日志（计划冲突修正）
- YouTube：暂不支持（yt-dlp 评论提取过重；标明确提示，不做半吊子）
- 两档过滤：likes=纯点赞排序取前 N；llm=点赞粗筛前 10 → LLM 精选 3 条（剔玩梗）
- 重采幂等：已有评论跳过（不重复抓取）
"""
from __future__ import annotations

import json
import logging
import time

logger = logging.getLogger(__name__)


def _settings():
    from app.services import settings_service

    return settings_service


def is_enabled() -> bool:
    return _settings().get("comments_enabled", "0") == "1"


def fetch_for_video(video) -> list[dict] | None:
    """抓取并过滤评论；未开启/已抓过/不支持返回 None（调用方跳过）。

    返回 [{"user", "text", "likes"}]；失败返回 None（放弃不重试）。
    """
    if not is_enabled():
        return None
    if video.comments_list:
        return None  # 重采幂等：已有评论不重复抓
    try:
        count = max(1, min(100, int(_settings().get("comments_count", "20") or 20)))
    except (TypeError, ValueError):
        count = 20
    try:
        raw = _fetch_raw(video, count)
    except Exception as exc:
        # 冲突修正：失败自动放弃不重试——只记日志（风控特征留痕）
        logger.warning("评论抓取放弃（不重试）%s：%s", video.aweme_id, str(exc)[:160])
        return None
    if not raw:
        return []
    return _filter_comments(raw)


def _fetch_raw(video, count: int) -> list[dict]:
    """按平台抓原始评论（限制速加倍：sleep 双倍常规间隔）。"""
    if video.platform == "bilibili":
        return _fetch_bili(video.aweme_id, count)
    if video.platform == "douyin":
        return _fetch_douyin(video.aweme_id, count)
    raise RuntimeError("该平台暂不支持评论抓取（YouTube 评论通道未开放）")


def _fetch_bili(oid: str, count: int) -> list[dict]:
    """B站评论（REST，热度排序）。"""
    import httpx

    time.sleep(1.5)  # 限速加倍（常规 0.75s）
    r = httpx.get(
        "https://api.bilibili.com/x/v2/reply",
        params={"type": 1, "oid": oid, "sort": 2, "pn": 1, "ps": min(count, 49)},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        timeout=15, trust_env=False,
    )
    data = r.json().get("data") or {}
    replies = data.get("replies") or []
    out = []
    for rep in replies[:count]:
        content = ((rep.get("content") or {}).get("message") or "").strip()
        if content:
            out.append({"user": (rep.get("member") or {}).get("uname") or "",
                        "text": content, "likes": int(rep.get("like") or 0)})
    return out


def _fetch_douyin(aweme_id: str, count: int) -> list[dict]:
    """抖音评论（浏览器通道 XHR 拦截；失败即放弃）。"""
    import asyncio

    from app.adapters.douyin.browser_client import BrowserDouyinClient

    time.sleep(3.0)  # 限速加倍（抖音反爬狠）
    client = BrowserDouyinClient(headless=True)
    try:
        body = client._navigate_and_capture(
            f"https://www.douyin.com/video/{aweme_id}",
            "comment/list", wait=6.0)
    finally:
        client.close()
    comments = (body or {}).get("comments") or []
    out = []
    for c in comments[:count]:
        text = (c.get("text") or "").strip()
        if text:
            out.append({"user": (c.get("user") or {}).get("nickname") or "",
                        "text": text, "likes": int(c.get("digg_count") or 0)})
    return out


def fetch_and_store_async(video_id: int) -> None:
    """后台线程抓评论入库（入库主流程不等网络）。"""

    def _worker():
        import app as app_pkg
        from app.extensions import db
        from app.models import VideoCard

        with app_pkg._current_app.app_context():
            v = db.session.get(VideoCard, video_id)
            if v is None or v.deleted_at is not None:
                db.session.remove()
                return
            comments = fetch_for_video(v)
            if comments:
                v.comments = json.dumps(comments, ensure_ascii=False)
                db.session.commit()
                logger.info("评论入库 %s：%d 条", v.aweme_id, len(comments))
            db.session.remove()

    from app.utils import bg

    bg.submit(_worker)  # P3 修（20261119）：共享有界线程池


def _filter_comments(raw: list[dict]) -> list[dict]:
    """两档过滤：likes=纯点赞；llm=粗筛前 10 → LLM 精选 3（剔玩梗）。"""
    mode = (_settings().get("comments_filter", "likes") or "likes").strip()
    ranked = sorted(raw, key=lambda c: c.get("likes", 0), reverse=True)
    if mode != "llm":
        return ranked
    shortlist = ranked[:10]
    try:
        from app.services import llm_client

        if not llm_client.is_configured():
            return shortlist[:3]
        lines = "\n".join(f"{i + 1}. {c['text'][:80]}" for i, c in enumerate(shortlist))
        prompt = (
            "从下面的视频评论中选出最有信息量的 3 条（剔除玩梗/无意义/纯表情），"
            "只输出 JSON 对象，如 {\"picks\":[1,4,7]}：\n" + lines)
        data = llm_client.chat_json([{"role": "user", "content": prompt}])
        # P2 修（20261118）：此前 prompt 要求数组、代码按 dict 取 .get——契约错位
        # 致 LLM 精选 100% 降级；现契约统一为 {"picks":[...]}，并兼容顶层数组旧输出
        picks = data if isinstance(data, list) else (data.get("picks") or data.get("raw") or [])
        if isinstance(picks, str):
            picks = []
        idxs = [int(x) - 1 for x in picks if str(x).isdigit() or isinstance(x, int)]
        chosen = [shortlist[i] for i in idxs if 0 <= i < len(shortlist)][:3]
        return chosen or shortlist[:3]
    except Exception as exc:
        logger.info("LLM 精选失败（回退粗筛）：%s", str(exc)[:80])
        return shortlist[:3]
