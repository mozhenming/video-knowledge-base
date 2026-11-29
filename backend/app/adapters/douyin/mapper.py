# -*- coding: utf-8 -*-
"""
抖音响应解析器（raw JSON → 统一 DTO）

职责：把抖音接口原始 JSON 解析为 RawVideo / CollectsFolder。
为什么直接解析 raw：f2 的 Filter 模型列表字段可能不全（M0 调研结论），
     直接取原始 dict 最稳；字段缺失一律留空不抛错（PRD：缺字段不阻断采集）。
"""
from __future__ import annotations

import logging
from datetime import datetime

from app.adapters.base import CollectsFolder, RawVideo

logger = logging.getLogger(__name__)


def _ts_to_dt(ts) -> datetime | None:
    """毫秒/秒时间戳 → datetime（字段缺失或非法返回 None）。"""
    try:
        ts = int(ts)
        if ts > 1e12:  # 毫秒
            ts //= 1000
        return datetime.fromtimestamp(ts)
    except (TypeError, ValueError, OSError):
        return None


class parse_collect_videos:
    """收藏夹相关响应解析（静态方法集合）。"""

    @staticmethod
    def list_from_collects_response(resp: dict) -> list[CollectsFolder]:
        """收藏夹列表响应 → CollectsFolder 列表。"""
        items = []
        # f2 返回结构：{"collects_list": [...]} 或嵌套 status_data，做双路径兼容
        raw_list = resp.get("collects_list") or resp.get("data", {}).get("collects_list") or []
        for it in raw_list:
            try:
                cid = str(it.get("collects_id", ""))
                # P0-2（20261111）：名称多键兼容——抖音接口实名为 collects_name（f2/browser 通道
                # 一直用该键，HTTP 通道此前只认 name 导致下拉全空「（N 条）」无法辨识）；
                # 全空时降级「收藏夹<ID后6位>」兜底可辨识
                name = (
                    (it.get("collects_name") or "").strip()
                    or (it.get("name") or "").strip()
                    or (it.get("collects_title") or "").strip()
                )
                if not name and cid:
                    name = f"收藏夹{cid[-6:]}"
                items.append(
                    CollectsFolder(
                        collects_id=cid,
                        name=name,
                        total_number=int(it.get("total_number") or 0),
                        cover_url =it.get("cover_url") or (it.get("covers") or [{}])[0].get("url_list", [""])[0] if it.get("covers") else "",
                    )
                )
            except Exception as exc:
                logger.warning("收藏夹条目解析跳过：%s", exc)
        return items

    @staticmethod
    def parse_video_page(resp: dict) -> tuple[list[RawVideo], dict]:
        """收藏夹作品分页响应 → (videos, page_meta)。

        直接解析 aweme_list 原始数组（不依赖 Filter）。
        """
        raw_list = resp.get("aweme_list") or resp.get("data", {}).get("aweme_list") or []
        videos = [parse_detail(it) for it in raw_list]
        videos = [v for v in videos if v is not None]
        has_more = bool(resp.get("has_more") or resp.get("data", {}).get("has_more"))
        # 翻页游标键名（D-R2 根因，2026-11-09 实采证实）：接口实测返回 cursor（如 10），
        # f2 Filter 侧才叫 max_cursor——只认 max_cursor 恒取 0 → collector 同页死循环
        # 狂刷列表接口（实测 421 页/167+ 次请求，险触发风控）。两键都认 + data 兜底。
        max_cursor = 0
        for src in (resp, resp.get("data") or {}):
            if not isinstance(src, dict):
                continue
            v = src.get("max_cursor")
            if v is None:
                v = src.get("cursor")
            if v is not None:
                try:
                    max_cursor = int(v)
                    break
                except (TypeError, ValueError):
                    logger.debug("翻页游标值非数字已跳过：%r", v)
                    continue
        return videos, {"has_more": has_more, "max_cursor": max_cursor}


# 平台 AI 总结候选路径（2026-11 对照 f2 源码与抖音接口字段变化收敛）：
# f2 的 Filter 模型不解析总结字段；老键 aigc_summary 大面积为空后，接口把
# 总结挪进 extra_info / aigc_info，且可能以 dict（text/summary 子键）返回。
# 逐路径尝试、取到即用；全空时按「empty + 原因」明示降级（绝不静默当成功）。
_AI_SUMMARY_PATHS = (
    ("aigc_summary",),
    ("ai_summary",),
    ("ai_summary_v2",),
    ("summary",),
    ("desc_extra", "aigc_summary"),
    ("desc_extra", "ai_summary"),
    ("extra_info", "aigc_summary"),
    ("extra_info", "ai_summary"),
    ("aigc_info", "summary"),
    ("aigc_info", "text"),
)


def _summary_text(node) -> str:
    """总结节点取文本：str 直接用；dict 取 text/summary/content/desc 子键。"""
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        for k in ("text", "summary", "content", "desc"):
            v = node.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return ""


def _extract_ai_summary(item: dict) -> tuple[str, str]:
    """按候选路径提取平台 AI 总结。返回 (文本, 命中路径；未命中为空)。"""
    for path in _AI_SUMMARY_PATHS:
        node = item
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
            if node is None:
                break
        text = _summary_text(node)
        if text:
            return text, ".".join(path)
    return "", ""


def _extract_caption(item: dict, video: dict) -> str:
    """平台字幕/文案候选键（caption_info 两级 + caption_infos 数组 + text 键）。"""
    nodes = [
        item.get("caption_info"), video.get("caption_info"),
        item.get("caption_infos"), video.get("caption_infos"),
    ]
    for node in nodes:
        if isinstance(node, list):
            node = node[0] if node else None
        if isinstance(node, dict):
            for k in ("caption", "caption_text", "text"):
                v = node.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        elif isinstance(node, str) and node.strip():
            return node.strip()
    return ""


# 信息流「内容摘要」候选路径（R3-B P3 补充通道）：抖音 feed/详情响应里平台方
# 生成的摘要类字段（desc_summary / share_info 内摘要 / xtuanyan 等）——与
# _AI_SUMMARY_PATHS（平台 AI 总结）分离，取到作**备用文案源**（不顶替总结/字幕）。
_FEED_SUMMARY_PATHS = (
    ("desc_summary",),
    ("content_summary",),
    ("feed_summary",),
    ("share_info", "summary"),
    ("share_info", "content_summary"),
    ("share_info", "share_desc"),
    ("xtuanyan",),
    ("xty_info", "text"),
    ("desc_extra", "summary"),
)


def _extract_feed_summary(item: dict, video: dict | None = None) -> tuple[str, str]:
    """提取信息流「内容摘要」（R3-B 备用文案源）。返回 (文本, 命中路径；未命中为空)。

    逐候选路径尝试（_FEED_SUMMARY_PATHS），节点为 str 直接用、dict 取
    text/summary/content/desc 子键（复用 _summary_text 口径）。
    """
    for path in _FEED_SUMMARY_PATHS:
        node = item
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
            if node is None:
                break
        text = _summary_text(node)
        if text:
            return text, ".".join(path)
    return "", ""


def parse_detail(item: dict) -> RawVideo | None:
    """单条视频原始 dict → RawVideo（字段全面防御式取值）。

    平台 AI 总结/字幕：多候选路径提取（_AI_SUMMARY_PATHS）；取数结果写入
    extra.content_chain（D9 契约）——取到 ok，取不到 empty+原因，链路明示降级。
    R3-B：信息流「内容摘要」提取（_extract_feed_summary）——总结与字幕双空时
    填 subtitle_text 作备用文案（[内容摘要] 前缀），原文恒存 extra.video_feed_summary，
    content_chain 独立标注 feed_summary 级（ok/skipped/empty）。
    """
    if not item or not item.get("aweme_id"):
        return None
    try:
        author = item.get("author") or {}
        video = item.get("video") or {}
        # 封面：优先 cover 域的 url_list 首项
        cover_urls = (video.get("cover") or video.get("origin_cover") or {}).get("url_list") or []
        # 图文笔记（图集形态）：有 images——图片进 extra.images（≤9），
        # 封面取首图；aweme_id/desc/author 等通用字段提取照常（图集与视频同构）
        images: list[str] = []
        for it in (item.get("images") or [])[:9]:
            if isinstance(it, dict):
                urls = it.get("url_list") or []
                if urls and urls[0]:
                    images.append(str(urls[0]))
            elif isinstance(it, str) and it:
                images.append(it)
        # 有图即图集（2026-11-10 T51.2 修复：真实图文的 play_addr 有动效占位 URL，
        # 此前 not play_addr 判定被占位骗过致图文误走下载）
        is_gallery = bool(images)
        # 统计
        statistics = item.get("statistics") or {}
        # 平台 AI 总结（0 token 链路第一环）+ 字幕候选键
        ai_summary, ai_path = _extract_ai_summary(item)
        subtitle = _extract_caption(item, video)
        # R3-B P3：信息流「内容摘要」备用文案源（独立标注级，不与三级链冲突）
        feed_sum, feed_path = _extract_feed_summary(item, video)
        # D9 文案链路状态：第一环取不到时明示 empty+原因（供降级字幕/ASR 与详情展示）
        first_reason = "" if ai_summary else (
            "平台详情未返回 AI 总结（已尝试 aigc_summary/extra_info/aigc_info 等字段）——"
            "已降级走字幕/本地 ASR"
        )
        chain = {
            "platform_summary": "ok" if ai_summary else "empty",
            "reason": first_reason,
        }
        # 报告#29：按级独立 reason 键（详情页三级降级原因不再三行同文）
        if first_reason:
            chain["platform_summary_reason"] = first_reason
        if ai_summary:
            chain["platform_summary_source"] = ai_path
        # R3-B 新级「feed 摘要」（独立标注，插在字幕级之前的补充级）：
        # ok=总结与字幕双空时已填 subtitle_text 作备用文案（带 [内容摘要] 前缀）；
        # skipped=已有总结或字幕（摘要仅存 ai_extra 备查，不顶替高级文案）；
        # empty=信息流未返回摘要。三级（平台总结→字幕→ASR）优先级/触发不受影响。
        if feed_sum:
            if ai_summary or subtitle:
                chain["feed_summary"] = "skipped"
            else:
                chain["feed_summary"] = "ok"
                subtitle = f"[内容摘要] {feed_sum}"
                chain["reason"] = (
                    "平台未返回 AI 总结与字幕——已用信息流内容摘要作备用文案"
                )
            chain["feed_summary_source"] = feed_path
        else:
            chain["feed_summary"] = "empty"
        extra = {"content_chain": chain}
        if feed_sum:
            extra["video_feed_summary"] = feed_sum  # 别名恒存 ai_extra（原文备查）
        if images:
            extra["images"] = images
        return RawVideo(
            aweme_id=str(item.get("aweme_id")),
            title=(item.get("desc") or "")[:500],  # 抖音无独立 title，desc 即文案标题
            desc_text=item.get("desc") or "",
            author_nickname=author.get("nickname") or "",
            sec_uid=author.get("sec_uid") or "",
            # 图文笔记页面是 /note/ 形态（/video/ 链接对图集会 404）
            video_url=(f"https://www.douyin.com/note/{item.get('aweme_id')}" if is_gallery
                       else f"https://www.douyin.com/video/{item.get('aweme_id')}"),
            cover_remote_url=cover_urls[0] if cover_urls else (images[0] if images else ""),
            platform_ai_summary=ai_summary,
            subtitle_text=subtitle,
            digg_count=_int_or_none(statistics.get("digg_count")),
            collect_count=_int_or_none(statistics.get("collect_count")),
            comment_count=_int_or_none(statistics.get("comment_count")),
            play_count=_int_or_none(statistics.get("play_count")),
            share_count=_int_or_none(statistics.get("share_count")),
            duration_ms=int(video.get("duration") or 0) or None,
            publish_time=_ts_to_dt(item.get("create_time")),
            extra=extra,
        )
    except Exception as exc:
        logger.warning("视频条目解析失败 aweme_id=%s：%s", item.get("aweme_id"), exc)
        return None


def parse_search_list(resp: dict) -> list[RawVideo]:
    """站内搜索响应 → RawVideo 列表。

    搜索响应结构：data 数组内每条含 aweme_info（V5 待用户实测收敛候选键）。
    风控软拦截会返回 HTTP 200 + data=[]（或 data 为 None）——必须按类型收敛，
    不能用 `resp.get("data") or resp.get("data", {}).get("data")`：data 为空 list
    时后者会对 list 调 .get 抛 AttributeError（历史线上 bug）。
    """
    data = resp.get("data") if isinstance(resp, dict) else None
    if isinstance(data, dict):  # 部分版本 data 内再套一层 data
        data = data.get("data")
    if not isinstance(data, list):
        data = []
    videos = []
    for entry in data:
        item = entry.get("aweme_info") if isinstance(entry, dict) else None
        if item is None and isinstance(entry, dict) and entry.get("aweme_id"):
            item = entry
        parsed = parse_detail(item) if item else None
        if parsed:
            videos.append(parsed)
    return videos


def _int_or_none(v) -> int | None:
    """int 转换容错（None/字符串数字都可）。"""
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None
