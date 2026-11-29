# -*- coding: utf-8 -*-
"""
B站客户端（PlatformAdapter 实现）

职责：视频详情（免登录）、我的收藏夹列表/翻页（SESSDATA）、字幕与 AI 总结
     （SESSDATA + WBI 签名）——统一产出 RawVideo DTO，供 video_service 落身份证。
风控现状（2026-10 实测调研）：B站 Web 接口无抖音式 Argus 签名墙，
     view/收藏夹公开接口免登录可读；字幕/AI 总结需登录态 + WBI。
Cookie：与抖音同机制——用户浏览器登录态，rookiepy 可读（.bilibili.com），
     明文仅存内存，落库走 app_setting（Fernet）。
"""
from __future__ import annotations

import re

import logging
from datetime import datetime
from urllib.parse import quote

import httpx

from app.adapters.base import CollectsFolder, RawVideo
from app.adapters.bilibili.wbi import WbiKeys, sign_wbi

logger = logging.getLogger(__name__)

API_HOST = "https://api.bilibili.com"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)


class BilibiliClient:
    """B站采集客户端（PlatformAdapter 契约子集实现）。"""

    platform = "bilibili"

    def __init__(self, cookie: str = ""):
        self.cookie = (cookie or "").strip()

    # ---- 基础 ----

    def _headers(self) -> dict:
        h = {
            "User-Agent": _UA,
            "Referer": "https://www.bilibili.com/",
            "Accept": "application/json, text/plain, */*",
        }
        if self.cookie:
            h["Cookie"] = self.cookie
        return h

    def _get(self, path: str, params: dict | None = None, timeout: float = 15.0,
             allow_codes: tuple = (-101,)) -> dict:
        """同步 GET（B站直连，不走代理——trust_env=False 防 SOCKS 全局代理炸 httpx）。

        allow_codes：这些业务码不抛错、原样返回 data（如 nav 未登录 -101 时
        data 里仍带 wbi_img 密钥，WBI 初始化要用）。
        """
        r = httpx.get(
            API_HOST + path, params=params, headers=self._headers(),
            timeout=timeout, trust_env=False,
        )
        r.raise_for_status()
        body = r.json()
        code = body.get("code")
        if code != 0 and code not in allow_codes:
            raise RuntimeError(f"B站接口错误 code={code}: {body.get('message', '')[:80]}")
        return body.get("data") or {}

    def _get_wbi(self, path: str, params: dict) -> dict:
        """WBI 签名 GET（用于 conclusion / player wbi/v2 等新接口）。

        1.7 自愈：遇到 -352/-412（风控/WBI 失效）时清缓存重取一次。
        """
        keys = WbiKeys.get(lambda: self._get("/x/web-interface/nav"))
        if not keys:
            raise RuntimeError("获取 WBI 密钥失败（nav 接口异常）")
        signed = sign_wbi(params, *keys)
        try:
            return self._get(path, signed)
        except RuntimeError as exc:
            if "code=-352" not in str(exc) and "code=-412" not in str(exc):
                raise
            logger.info("WBI 请求被拒（%s）——重取密钥重试一次", str(exc)[:60])
            WbiKeys.invalidate()
            keys = WbiKeys.get(lambda: self._get("/x/web-interface/nav"))
            if not keys:
                raise
            return self._get(path, sign_wbi(params, *keys))

    # ---- 视频详情（免登录） ----

    async def get_video_detail_multi(self, vid: str) -> list[RawVideo]:
        """视频详情多集展开：接受 BV 号 / av 号 / 完整 URL，返回逐集 RawVideo 列表。

        为什么展开（2026-11 用户实测缺陷：B站合集/分P 只抓 1 集，多集全丢）：
        view 接口的 pages（同 bvid 分P）与 ugc_season.episodes（合集跨 bvid）
        就是各集清单——主视频照旧 1 条，其余各集各生成 1 条独立身份证。
        单集视频返回 1 元素列表（找不到 pages/ugc_season 时行为不变）。
        """
        bvid = _normalize_vid(vid)
        if not bvid:
            return []
        d = self._get("/x/web-interface/view", {"bvid": bvid} if bvid.startswith("BV") else {"aid": bvid})
        return _raws_from_view(d)

    async def get_video_detail(self, vid: str) -> RawVideo | None:
        """单视频详情（兼容旧签名）：多集时只返回主视频。

        要拿全部分P/合集各集请用 get_video_detail_multi（单条导入已走多集入口）。
        """
        raws = await self.get_video_detail_multi(vid)
        return raws[0] if raws else None

    # ---- 我的收藏夹（SESSDATA） ----

    async def list_collects(self) -> list[CollectsFolder]:
        """列出登录账号的全部收藏夹（含默认收藏夹）。

        up_mid 必传（2026-11 接口改版实证：缺参报业务码 -400「请求错误」，
        极易误判成 Cookie 过期）——从 cookie 的 DedeUserID 取自己的 mid。
        """
        m = re.search(r"DedeUserID=(\d+)", self.cookie or "")
        if not m:
            raise RuntimeError("B站 Cookie 缺 DedeUserID——请重新扫码或保存登录态")
        d = self._get("/x/v3/fav/folder/created/list-all", {"up_mid": m.group(1)})
        out = []
        for f in d.get("list") or []:  # 2026-11 起 list-all（带 up_mid）已含默认收藏夹，不再手动拼兜底
            out.append(CollectsFolder(
                collects_id=str(f.get("id") or ""),
                name=f.get("title") or "未命名收藏夹",
                total_number=int(f.get("media_count") or 0),
            ))
        return out

    async def iter_collect_videos(
        self, collects_id: str, max_cursor: int = 0, count: int = 20
    ) -> tuple[list[RawVideo], dict]:
        """翻页拉取收藏夹视频（pn 从 max_cursor+1 起）。

        返回：(videos, {"has_more", "max_cursor"})
        """
        pn = max_cursor + 1
        d = self._get("/x/v3/fav/resource/list", {
            "media_id": collects_id, "pn": pn, "ps": count,
            "keyword": "", "order": "mtime", "view": "",
        })
        videos = []
        for it in d.get("medias") or []:
            # 失效/神秘占位：bv_id 无效且 bvid 缺失才跳过（有 bvid 兜底继续收）
            if it.get("bv_id") in (None, "", "BV1xx411c7mD") and not it.get("bvid"):
                continue
            bvid = it.get("bvid") or it.get("bv_id") or ""
            if not bvid:
                continue
            videos.append(RawVideo(
                aweme_id=bvid,
                title=it.get("title") or "",
                desc_text=it.get("intro") or "",
                author_nickname=(it.get("upper") or {}).get("name") or "",
                sec_uid=str((it.get("upper") or {}).get("mid") or ""),
                video_url=f"https://www.bilibili.com/video/{bvid}",
                cover_remote_url=(it.get("cover") or ""),
                duration_ms=(it.get("duration") or 0) * 1000,
                publish_time=_ts(it.get("pubtime")),
                play_count=(it.get("cnt_info") or {}).get("play"),
                collect_count=(it.get("cnt_info") or {}).get("collect"),
                digg_count=(it.get("cnt_info") or {}).get("thumb_up"),
                extra={"from_fav": True},
            ))
        has_more = pn * count < int((d.get("info") and d["info"].get("media_count")) or len(videos))
        return videos, {"has_more": has_more, "max_cursor": pn}

    # ---- 站内搜索（v11 平台范围：智能搜索多平台） ----

    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
        """B站站内视频搜索（WBI search/type；带 SESSDATA 更稳，匿名亦可试）。

        返回 RawVideo 列表（复用打分链）；异常 RuntimeError 中文原因。
        """
        page = offset // max(count, 1) + 1
        d = self._get_wbi("/x/web-interface/wbi/search/type", {
            "search_type": "video",
            "keyword": keyword,
            "page": page,
            "page_size": min(max(count, 5), 50),
        })
        code = d.get("code")
        if code not in (None, 0):
            raise RuntimeError(f"B站搜索接口返回 code={code}：{str(d.get('message'))[:60]}")
        results = d.get("result") or []  # _get 已解包 data 层：result 在顶层
        videos = []
        for it in results:
            if it.get("type") not in (None, "video"):  # 过滤 ketang/activity 等杂类
                continue
            bvid = it.get("bvid") or ""
            if not bvid:
                continue
            # 标题含 <em class="keyword"> 高亮标签，剥掉
            title = re.sub(r"<[^>]+>", "", it.get("title") or "")
            videos.append(RawVideo(
                aweme_id=bvid,
                title=title,
                desc_text=re.sub(r"<[^>]+>", "", it.get("description") or "")[:20000],  # B-29：500 曾截平台文案（B-17 同型）
                author_nickname=(it.get("author") or ""),
                sec_uid=str(it.get("mid") or ""),
                video_url=f"https://www.bilibili.com/video/{bvid}",
                cover_remote_url=(it.get("pic") or "").replace("//", "https://", 1) if (it.get("pic") or "").startswith("//") else (it.get("pic") or ""),
                duration_ms=_duration_ms(it.get("duration")),
                publish_time=_ts(it.get("pubdate")),
                play_count=it.get("play"),
                collect_count=it.get("favorites"),
                digg_count=None,
                comment_count=it.get("review"),
                extra={"from_search": True},
            ))
        if not videos:
            raise RuntimeError("B站搜索返回 0 条（可能无登录态被风控，或关键词无结果）")
        return videos[:count]

    # ---- 文案增强（SESSDATA + WBI） ----

    async def get_subtitle(self, vid: str) -> str:
        """拉取视频字幕纯文本（兼容旧调用；时间轴用 get_subtitle_segments）。"""
        segs = await self.get_subtitle_segments(vid)
        return "\n".join(s["text"] for s in segs)

    async def get_subtitle_segments(self, vid: str) -> list[dict]:
        """拉取视频字幕时间轴（0.5）。

        降级链（参考 bili-note 的公开字幕路线）：
        1. `/x/player/v2`（非 WBI，公开字幕，无需 Cookie）
        2. `/x/player/wbi/v2`（WBI 签名，登录态下更全）
        字幕 URL 自带鉴权，只需 UA/Referer；`need_login_subtitle=true` 且列表空
        说明公开字幕不可得，返回空由上层走 ASR 兜底。
        返回：[{"text","start_ms","end_ms"}]；失败返回空列表（不抛错）。
        """
        try:
            bvid = _normalize_vid(vid)
            view = self._get("/x/web-interface/view",
                             {"bvid": bvid} if bvid.startswith("BV") else {"aid": bvid})
            cid = view.get("cid")
            aid = view.get("aid")
            params = {"aid": aid, "cid": cid, "bvid": bvid}
            subs: list[dict] = []
            # 1) 公开接口（不需要登录/WBI）
            try:
                player = self._get("/x/player/v2", params)
                subs = ((player.get("subtitle") or {}).get("subtitles")) or []
            except Exception as exc:
                logger.info("B站公开字幕接口不可用（尝试 WBI）：%s", str(exc)[:80])
            # 2) WBI 接口兜底（登录态下更全）
            if not subs:
                player = self._get_wbi("/x/player/wbi/v2", params)
                subs = ((player.get("subtitle") or {}).get("subtitles")) or []
            if not subs:
                return []
            # 优先 AI 转写（ai-zh），其次 zh-CN/hans
            picked = None
            for s in subs:
                lid = s.get("lan", "")
                if lid == "ai-zh":
                    picked = s
                    break
                if lid in ("zh-CN", "zh-Hans") and picked is None:
                    picked = s
            if not picked:
                picked = subs[0]
            url = (picked.get("subtitle_url") or "")
            if url.startswith("//"):
                url = "https:" + url
            if not url:
                return []
            body = httpx.get(url, headers={"User-Agent": _UA}, timeout=15, trust_env=False).json()
            segs: list[dict] = []
            for b in body.get("body") or []:
                content = (b.get("content") or "").strip()
                if not content:
                    continue
                start, end = b.get("from"), b.get("to")
                segs.append({
                    "text": content,
                    "start_ms": int(float(start) * 1000) if start is not None else None,
                    "end_ms": int(float(end) * 1000) if end is not None else None,
                })
            return segs
        except Exception as exc:
            logger.info("B站字幕获取失败（降级空）：%s", exc)
            return []

    async def get_ai_summary(self, vid: str) -> str:
        """拉取 B站官方 AI 视频总结（时间轴大纲 + 摘要，免 token 的高质量文案）。

        无登录态/无总结返回空串。
        """
        try:
            bvid = _normalize_vid(vid)
            view = self._get("/x/web-interface/view",
                             {"bvid": bvid} if bvid.startswith("BV") else {"aid": bvid})
            cid, aid = view.get("cid"), view.get("aid")
            d = self._get_wbi("/x/web-interface/view/conclusion/get",
                              {"aid": aid, "cid": cid, "bvid": bvid, "up_mid": view.get("owner", {}).get("mid", "")})
            mr = d.get("model_result") or {}
            parts = []
            outline = []
            for sec in mr.get("outline") or []:
                title = sec.get("title") or ""
                bullets = [p.get("content") for p in sec.get("part_outline") or [] if p.get("content")]
                if title:
                    outline.append(f"【{title}】 " + "；".join(bullets))
            if outline:
                parts.append("大纲：" + " / ".join(outline))
            if mr.get("summary"):
                parts.append("摘要：" + mr["summary"])
            return "\n".join(parts)
        except Exception as exc:
            logger.info("B站AI总结获取失败（降级空）：%s", exc)
            return ""

    def validate_cookie(self) -> bool:
        try:
            return bool(self._get("/x/web-interface/nav").get("isLogin"))
        except Exception:
            return False


# ---- 辅助 ----


def _normalize_vid(vid: str) -> str | None:
    """BV号 / av号 / URL → BV 或纯数字 aid。"""
    import re

    s = (vid or "").strip()
    if not s:
        return None
    if m := re.search(r"(BV[0-9A-Za-z]{10})", s):
        return m.group(1)
    if m := re.search(r"/av(\d+)", s):
        return m.group(1)
    if re.fullmatch(r"\d+", s):
        return s
    return None


def _duration_ms(v) -> int | None:
    """B站搜索 duration 兼容解析：'mm:ss'/'hh:mm:ss' 字符串或秒数。"""
    if v is None:
        return None
    s = str(v).strip()
    if ":" in s:
        parts = [int(x) for x in s.split(":") if x.strip().isdigit()]
        if not parts:
            return None
        sec = 0
        for x in parts:
            sec = sec * 60 + x
        return sec * 1000
    try:
        return int(float(s)) * 1000
    except ValueError:
        return None


def _ts(v) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(v)) if v else None
    except (TypeError, ValueError, OSError):
        return None


def _raw_from_view(d: dict) -> RawVideo:
    """view 接口 data → RawVideo。"""
    bvid = d.get("bvid") or f"av{d.get('aid')}"
    stat = d.get("stat") or {}
    return RawVideo(
        aweme_id=bvid,
        title=d.get("title") or "",
        desc_text=d.get("desc") or "",
        author_nickname=(d.get("owner") or {}).get("name") or "",
        sec_uid=str((d.get("owner") or {}).get("mid") or ""),
        video_url=f"https://www.bilibili.com/video/{bvid}",
        cover_remote_url=(d.get("pic") or ""),
        duration_ms=(d.get("duration") or 0) * 1000,
        publish_time=_ts(d.get("pubdate")),
        play_count=stat.get("view"),
        digg_count=stat.get("like"),
        collect_count=stat.get("favorite"),
        comment_count=stat.get("reply"),
        share_count=stat.get("share"),
    )


def _part_extra(part: str, part_title: str, season_title: str,
                total_parts: int, parent_bvid: str) -> dict:
    """多集元数据契约（前端展示分P/合集归属）。

    字段固定五键：part（"P3"）/ part_title（集标题）/ season_title（合集名，
    非合集为空串）/ total_parts（所属集合总集数）/ parent_bvid（主视频 bvid）。
    """
    return {
        "part": part,
        "part_title": part_title or "",
        "season_title": season_title or "",
        "total_parts": int(total_parts or 1),
        "parent_bvid": parent_bvid,
    }


def _raws_from_view(d: dict) -> list[RawVideo]:
    """view 接口 data → [主视频, 分P其余各集…, 合集其余各集…]。

    为什么展开（2026-11 用户实测缺陷：合集/分P 只抓 1 集、多集全丢）：
    - 分P（pages）：同 bvid 多分P，除当前 P 外每 P 一个 RawVideo——
      分P 无独立 bvid，唯一键用 f"{bvid}_p{page}"（稳定不随接口变动）；
    - 合集（ugc_season.episodes）：跨视频集数各有独立 bvid，去重后每集一条，
      唯一键用各集 bvid。
    每集 extra 带多集契约 _part_extra；title 统一拼
    f"{主标题} - P{序号} {集标题}"（截断 80），主视频 title 照旧不拼。
    单集（pages ≤1 且无合集）返回单元素列表——行为与旧版完全一致。
    """
    if not d:
        return []
    main = _raw_from_view(d)
    bvid = d.get("bvid") or main.aweme_id
    main_title = d.get("title") or ""
    pages = d.get("pages") or []
    season = d.get("ugc_season") or {}
    # 真实 API 的合集集数嵌在 sections[].episodes[]（2026-11-09 浏览器实测：
    # 顶层 episodes 只是兼容旧形态，mock 测试曾用扁平结构漏掉真实嵌套）
    episodes = list(season.get("episodes") or [])
    if not episodes:
        for sec in (season.get("sections") or []):
            episodes.extend(sec.get("episodes") or [])
    season_title = season.get("title") or ""

    out = [main]
    if len(pages) <= 1 and not episodes:
        return out  # 单集：无 pages 多分P、无合集——保持旧行为（extra 不加契约）

    # ---- 分P 展开：主视频是当前 P（cid 匹配，缺省第 1 P），其余各 P 逐条生成 ----
    main_page = 1
    for pg in pages:
        if pg.get("cid") and pg.get("cid") == d.get("cid"):
            try:
                main_page = int(pg.get("page") or 1)
            except (TypeError, ValueError):
                logger.debug("分P page 字段非法，按 P1 处理：%r", pg.get("page"))
                main_page = 1
            break
    total_parts = max(len(pages), 1)
    main_part_title = ""
    for pg in pages:
        try:
            page_no = int(pg.get("page") or 0)
        except (TypeError, ValueError):
            logger.debug("分P page 字段非法已跳过：%r", pg.get("page"))
            continue
        part_title = pg.get("part") or ""
        if page_no == main_page:
            main_part_title = part_title
            continue
        out.append(RawVideo(
            aweme_id=f"{bvid}_p{page_no}",
            title=f"{main_title} - P{page_no} {part_title}"[:80],
            desc_text=main.desc_text,
            author_nickname=main.author_nickname,
            sec_uid=main.sec_uid,
            video_url=f"https://www.bilibili.com/video/{bvid}?p={page_no}",
            cover_remote_url=main.cover_remote_url,
            duration_ms=(pg.get("duration") or 0) * 1000,
            publish_time=main.publish_time,
            extra=_part_extra(f"P{page_no}", part_title, season_title,
                              total_parts, bvid),
        ))

    # ---- 合集展开：episodes 各有独立 bvid，跳过主视频所在集（已生成）----
    ep_total = max(len(episodes), 1)
    main_ep_index = None
    for idx, ep in enumerate(episodes, 1):
        ep_bvid = ep.get("bvid") or ""
        if ep_bvid and ep_bvid == bvid:
            main_ep_index = idx
            continue
        arc = ep.get("arc") or {}
        ep_title = ep.get("title") or arc.get("title") or ""
        ep_page = ep.get("page") or {}
        ep_stat = arc.get("stat") or {}
        ep_key = ep_bvid or f"{bvid}_ep{idx}"
        out.append(RawVideo(
            aweme_id=ep_key,
            title=f"{main_title} - P{idx} {ep_title}"[:80],
            desc_text=arc.get("desc") or "",
            author_nickname=(arc.get("owner") or {}).get("name") or main.author_nickname,
            sec_uid=str((arc.get("owner") or {}).get("mid") or "") or main.sec_uid,
            video_url=f"https://www.bilibili.com/video/{ep_key}",
            cover_remote_url=arc.get("pic") or main.cover_remote_url,
            duration_ms=(ep_page.get("duration") or arc.get("duration") or 0) * 1000,
            publish_time=_ts(arc.get("pubdate")) or main.publish_time,
            play_count=ep_stat.get("view"),
            digg_count=ep_stat.get("like"),
            collect_count=ep_stat.get("favorite"),
            comment_count=ep_stat.get("reply"),
            share_count=ep_stat.get("share"),
            extra=_part_extra(f"P{idx}", ep_title, season_title, ep_total, bvid),
        ))

    # ---- 主视频补契约：合集归属优先（外层结构），否则分P归属 ----
    if main_ep_index is not None:
        ep = episodes[main_ep_index - 1]
        ep_title = ep.get("title") or (ep.get("arc") or {}).get("title") or ""
        main.extra.update(_part_extra(f"P{main_ep_index}", ep_title,
                                      season_title, ep_total, bvid))
    elif len(pages) > 1:
        main.extra.update(_part_extra(f"P{main_page}", main_part_title,
                                      season_title, total_parts, bvid))
    return out
