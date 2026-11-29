# -*- coding: utf-8 -*-
"""
多平台批量导入 API（v7：B站/YouTube/抖音 三平台统一入口）

职责：
  - B站：我的收藏夹列表 → 整夹批量导入（免逐条粘贴）
  - YouTube：播放列表批量导入
  - 单条链接：平台自动识别（douyin/bilibili/youtube）
  - B站登录态：rookiepy 自动读取 / 手动粘贴（Fernet 加密存储）
文案增强：导入时可选拉取 B站官方 AI 总结 + 字幕 / YouTube 字幕，
  存入身份证的 platform_ai_summary / subtitle_text（AI 增强与问答的优质素材）。
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from pathlib import Path
from urllib.parse import urlparse

from flask import Blueprint, request
from flask_login import current_user
import httpx

from app.adapters.bilibili.client import BilibiliClient, _normalize_vid as _norm_bili
from app.adapters.youtube.client import YoutubeClient, _normalize_yt_id as _norm_yt
from app.api.common import int_param
from app.extensions import db
from app.models import Project
from app.services import audit_service, settings_service
from app.utils.result import ApiError, fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("imports", __name__)


# ---- B站登录态 ----


def _bili_client() -> BilibiliClient:
    """构造 B站客户端：优先用已存 Cookie。"""
    cookie = settings_service.get("bili_cookie")
    return BilibiliClient(cookie=cookie)


@bp.post("/bili-cookie")
def save_bili_cookie():
    """保存 B站登录态。body {"cookie": "..."} 空则 rookiepy 从浏览器自动读取。

    自动读取 .bilibili.com 全部 Cookie 并校验登录态（nav.isLogin）。
    """
    payload = request.get_json(silent=True) or {}
    cookie = (payload.get("cookie") or "").strip()
    source = "manual"
    if not cookie:
        try:
            import rookiepy

            for b in ("edge", "chrome", "brave"):
                fn = getattr(rookiepy, b, None)
                if fn is None:
                    continue
                try:
                    cookies = fn(domains=[".bilibili.com"])
                    if any(c["name"] == "SESSDATA" for c in cookies):
                        cookie = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
                        source = f"auto({b})"
                        break
                except Exception:
                    continue
        except ImportError:
            pass
        if not cookie:
            return fail(
                "未从本机浏览器读到 B站登录态（SESSDATA）——请先在 Edge/Chrome 登录 "
                "www.bilibili.com 后点「自动读取」，或手动粘贴 Cookie",
                code=1002,
            )
    client = BilibiliClient(cookie=cookie)
    if not client.validate_cookie():
        return fail("Cookie 校验未通过（nav.isLogin=false）——请确认是已登录 B站后的 Cookie", code=1002)
    settings_service.save({"bili_cookie": cookie})
    audit_service.log("bili.cookie_saved", {"source": source}, user_id=current_user.id)
    return ok({"source": source}, msg="B站登录态已保存且有效")


@bp.get("/bili-cookie")
def bili_cookie_status():
    """B站登录态状态（脱敏）。"""
    cookie = settings_service.get("bili_cookie")
    if not cookie:
        return ok({"configured": False})
    client = BilibiliClient(cookie=cookie)
    return ok({"configured": True, "valid": client.validate_cookie()})


@bp.get("/bili/folders")
def bili_folders():
    """列出我的 B站收藏夹（需已保存有效登录态）。"""
    client = _bili_client()
    if not settings_service.get("bili_cookie"):
        return fail("未配置 B站登录态——请先点「读取浏览器 B站登录态」", code=1002)
    try:
        folders = asyncio.run(client.list_collects())
    except Exception as exc:
        return fail(f"收藏夹列表获取失败：{str(exc)[:120]}（Cookie 可能过期，请重新保存）", code=1002)
    return ok([
        {"collects_id": f.collects_id, "name": f.name, "total_number": f.total_number}
        for f in folders
    ])


# ---- 批量导入 ----


@bp.post("/batch-import")
def batch_import():
    """整收藏夹 / 播放列表批量导入（分页调用，前端循环至 next_offset=null）。

    body: {
      "platform": "bilibili" | "youtube",
      "source": {"type": "bili_fav", "media_id": "...", "name": "收藏夹名"}
              | {"type": "yt_playlist", "url": "https://www.youtube.com/playlist?list=..."},
      "project_name": "可选",
      "ai_level": "basic" | "enriched" | "full",
      "fetch_transcript": true,   // 拉平台文案（B站AI总结/字幕、YT字幕），默认 true
      "limit": 10, "offset": 0
    }
    返回：{total_seen, imported, updated, failed, next_offset, project_id}
    """
    payload = request.get_json(silent=True) or {}
    platform = payload.get("platform")
    source = payload.get("source") or {}
    ai_level = payload.get("ai_level") or "basic"
    fetch_ts = bool(payload.get("fetch_transcript", True))
    limit = int_param(payload.get("limit"), 10, lo=1, hi=20)  # 20261111：裸 int() 非法值炸 500 → 回落/钳位
    offset = int_param(payload.get("offset"), 0, lo=0)

    if platform == "bilibili":
        return _import_bili_fav(source, ai_level, fetch_ts, limit, offset, payload)
    if platform == "youtube":
        return _import_yt_playlist(source, ai_level, fetch_ts, limit, offset, payload)
    return fail("platform 仅支持 bilibili / youtube（抖音整夹采集请用「发起采集」）")


def _get_or_create_project(name: str, mode: str = "collects") -> Project:
    """按名称复用项目（同收藏夹/播放列表增量更新不重复建）。"""
    project = Project.query.filter_by(user_id=current_user.id, name=name, mode=mode).first()
    if project is None:
        project = Project(
            user_id=current_user.id, name=name, mode=mode,
            status="running",
        )
        db.session.add(project)
        db.session.flush()
        # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用）
        from app.services import folder_service

        folder_service.ensure_project_folder(name)
    return project


def _upsert_many(raws, project, collects_name, collects_id, ai_level, platform,
                 folder_id: int | None = None,
                 overwrite_subtitle: bool = False) -> dict:
    """逐条 upsert（复用既有去重/封面本地化/演示标记逻辑）。

    单条失败不阻断后续，但必须留下可追溯原因（0.4）：日志带堆栈，
    响应附 failed_items（标题 + 错误摘要），供前端/用户自查。
    folder_id：报告#1 搜索「一键入库」选分类——入口已校验存在，入库即归属。
    """
    from app.models import VideoCard
    from app.services import video_service

    imported = updated = failed = upgraded = subtitle_overwritten = 0
    failed_items: list[dict] = []
    video_ids: list[int] = []  # BUG-15 修（20261129）：回传身份证 id——助手闭环「报告位置」数据源
    for raw in raws:
        try:
            res = video_service.upsert_from_raw(
                raw, current_user.id, project,
                collects_name=collects_name, collects_id=collects_id,
                ai_level=ai_level, platform=platform,
                overwrite_subtitle=overwrite_subtitle,
            )
            created = res["created"]
            # BUG-15：统一回查卡片（folder_id 指定分类时顺便归属；收集 id 供助手报告）
            card = VideoCard.query.filter_by(
                platform=platform, aweme_id=raw.aweme_id,
                user_id=current_user.id).first()
            if card is not None:
                if folder_id and card.folder_id != folder_id:
                    card.folder_id = folder_id
                video_ids.append(card.id)
            imported += 1 if created else 0
            updated += 0 if created else 1
            upgraded += 1 if res.get("kb_upgraded") else 0
            subtitle_overwritten += 1 if res.get("subtitle_overwritten") else 0
        except Exception as exc:
            failed += 1
            title = (getattr(raw, "title", "") or getattr(raw, "aweme_id", "") or "")[:80]
            failed_items.append({"title": title, "error": str(exc)[:160]})
            logger.warning("批量导入单条失败 platform=%s id=%s：%s",
                           platform, getattr(raw, "aweme_id", ""), exc, exc_info=True)
    result = {"imported": imported, "updated": updated, "failed": failed, "upgraded": upgraded,
              "subtitle_overwritten": subtitle_overwritten,
              # BUG-15：助手闭环三件——身份证 id 列表 + 项目定位（用户拍板：回答必须报位置）
              # project 对测试/异常调用可能为 None——防御读取不炸
              "video_ids": video_ids,
              "project_id": (project.id if project is not None else None),
              "project_name": (project.name if project is not None else "")}
    if failed_items:
        result["failed_items"] = failed_items
    # v1.8.0 审计⑤：enriched/full 档统一在此调度 AI 增强消费——B站/YouTube 批量、
    # 单条入库此前只设 pending 无执行点（AI 摘要永不生成）；抖音整夹走 collector 自有调度
    if ai_level in ("enriched", "full") and imported + updated > 0:
        _schedule_enrich_batch()
    return result


def _record_single_task(project: Project, title: str, imported: int, failed: int = 0) -> None:
    """BUG-15 修（20261129 拍板）：单条采集写 collect_task 任务表。

    此前单条入库不走任务表——概览「近期任务」看不到助手采集记录，用户以为
    懒人助手没联动（闭环断裂根因之一）。type=single 与整夹采集区分。
    失败静默降级（任务表写入失败不影响入库主链路）。"""
    try:
        from app.models import CollectTask

        db.session.add(CollectTask(
            user_id=current_user.id, project_id=project.id,
            type="single", target_name=(title or "单条采集")[:120],
            status="success" if failed == 0 else "failed",
            progress=1, total_count=1,
            success_count=imported, fail_count=failed,
        ))
        db.session.commit()
    except Exception as exc:
        logger.warning("单条采集任务表写入失败（不影响入库）：%s", exc)
        try:
            db.session.rollback()
        except Exception as exc2:
            logger.debug("回滚失败（忽略）：%s", exc2)


def _single_locate(created: dict) -> dict:
    """BUG-15：从 _upsert_many 结果提取「落库位置」字段（助手回答报位置的数据源）。"""
    vids = created.get("video_ids") or []
    return {
        "project_id": created.get("project_id"),
        "project_name": created.get("project_name"),
        "video_id": vids[0] if vids else None,
        "video_ids": vids,
    }


def _import_bili_fav(source, ai_level, fetch_ts, limit, offset, payload):
    media_id = str(source.get("media_id") or "").strip()
    # 支持直接粘贴收藏夹网页链接：space.bilibili.com/{mid}/favlist?fid=xxx
    if "favlist" in media_id or "bilibili.com" in media_id:
        m = re.search(r"fid=(\d+)", media_id)
        if not m:
            return fail("收藏夹链接里没有 fid 参数——请复制完整链接（形如 space.bilibili.com/xxx/favlist?fid=123）")
        media_id = m.group(1)
    if not media_id:
        return fail("缺少收藏夹 media_id 或收藏夹链接")
    # 公开收藏夹免登录可读；自己的私密夹需要已保存 Cookie
    client = _bili_client()
    try:
        raws, meta = asyncio.run(client.iter_collect_videos(media_id, max_cursor=offset, count=limit))
    except Exception as exc:
        msg = str(exc)[:120]
        if "登录" in msg or "-101" in msg:
            return fail("该收藏夹需要登录态才能读取——请先点「读取浏览器B站登录态」（或确认收藏夹已设为公开）", code=1002)
        return fail(f"B站收藏夹拉取失败：{msg}", code=1002)
    fav_name = source.get("name") or "B站收藏夹"
    project = _get_or_create_project(payload.get("project_name") or fav_name)

    if fetch_ts:
        # 1.5 批量 ASR 兜底开关：官方字幕为空的条目走本地转写（串行慢速，约 30s/条）
        # B-18 修（20261125，默认开）：此前默认关——无字幕条目静默全空（18 分钟课程
        # 0 字实锤）。对齐抖音行为：无字幕→临时下载音频→ASR→即删。
        asr_on = payload.get("asr_fallback")
        if asr_on is None:
            asr_on = settings_service.get("batch_asr_fallback", "1") == "1"
        for raw in raws:
            # 文案链路（D9）：平台 AI 总结(0 token) → 平台字幕 → 本地 ASR。
            # 每级取不到都明示降级原因（修复6：不静默跳过、不拿空当成功）
            summary = asyncio.run(client.get_ai_summary(raw.aweme_id))
            if summary:
                raw.platform_ai_summary = summary
                _mark_chain(raw, "platform_summary", "ok")
            else:
                _mark_chain(raw, "platform_summary", "empty",
                            reason="平台未返回 AI 总结（该视频可能未生成总结）——已降级字幕/本地 ASR")
            sub = asyncio.run(client.get_subtitle(raw.aweme_id))
            if sub:
                _mark_chain(raw, "subtitles", "ok")
            else:
                _mark_chain(raw, "subtitles", "empty", reason="平台无字幕")
            if not sub and asr_on and not raw.subtitle_text:
                sub, _note = _asr_fallback("bilibili", raw, "", "", "extract_only")
                _mark_chain(raw, "asr", "ok" if sub else "failed",
                            reason="" if sub else "本地转写未产出文案")
            elif not sub:
                _mark_chain(raw, "asr", "skipped", reason="未开启批量转写兜底（设置→批量 ASR 兜底）")
            if sub:
                raw.subtitle_text = sub[:20000]

    stats = _upsert_many(raws, project, fav_name, media_id, ai_level, "bilibili")
    project.video_count = (project.video_count or 0) + stats["imported"]
    project.status = "completed"
    db.session.commit()
    # v1.8.0 审计⑤：AI 增强调度已统一收敛到 _upsert_many（本函数不再重复调度）
    has_more = bool(meta.get("has_more"))
    audit_service.log("import.bili_fav", {"media_id": media_id, **stats}, user_id=current_user.id)
    return ok({
        **stats, "total_seen": len(raws),
        "next_offset": meta.get("max_cursor") if has_more else None,
        "project_id": project.id,
    }, msg=f"本批导入 {stats['imported']} 条、更新 {stats['updated']} 条")


def _import_yt_playlist(source, ai_level, fetch_ts, limit, offset, payload):
    url = (source.get("url") or "").strip()
    # watch?v=X&list=Y 混合链接 → 规范化为纯播放列表（否则 yt-dlp 只当单视频处理）
    m = re.search(r"[?&]list=([0-9A-Za-z_\-]+)", url)
    if m:
        url = f"https://www.youtube.com/playlist?list={m.group(1)}"
    if "list=" not in url:
        return fail("请提供 YouTube 播放列表链接（含 list= 参数）")
    client = YoutubeClient()
    try:
        items = asyncio.run(client.iter_playlist(url, limit=500))  # flat 一次拿全，窗口切片
    except Exception as exc:
        msg = str(exc)[:150]
        if "does not exist" in msg or "unable to download" in msg.lower() or "private" in msg.lower():
            return fail(
                "该播放列表不存在或为**私人/未公开列表**（匿名无法读取——"
                "请确认列表已设为公开，或改用公开列表链接）", code=1002)
        return fail(f"播放列表解析失败：{msg}（YouTube 需要代理，请确认代理可用）", code=1002)
    window = items[offset:offset + limit]
    if not window:
        return ok({"imported": 0, "updated": 0, "failed": 0, "total_seen": 0,
                   "next_offset": None, "project_id": None}, msg="播放列表已全部导入")
    pl_name = payload.get("project_name") or f"YouTube播放列表"
    project = _get_or_create_project(pl_name)

    # 1.5 批量 ASR 兜底开关（同 B站收藏夹）
    asr_on = bool(payload.get("asr_fallback")) or \
        settings_service.get("batch_asr_fallback", "0") == "1"
    for raw in window:
        awaitable = client.enrich_with_detail(raw)  # 补全元数据（1~2s/条）
        raw = asyncio.run(awaitable)
        if fetch_ts:
            ts = asyncio.run(client.get_transcript(raw.aweme_id))
            if not ts and asr_on and not raw.subtitle_text:
                ts, _note = _asr_fallback("youtube", raw, "", "", "extract_only")
            if ts:
                raw.subtitle_text = ts[:20000]

    stats = _upsert_many(window, project, pl_name, url, ai_level, "youtube")
    project.video_count = (project.video_count or 0) + stats["imported"]
    project.status = "completed"
    db.session.commit()
    # v1.8.0 审计⑤：AI 增强调度已统一收敛到 _upsert_many
    next_offset = offset + limit if offset + limit < len(items) else None
    audit_service.log("import.yt_playlist", {"url": url, **stats}, user_id=current_user.id)
    return ok({
        **stats, "total_seen": len(items),
        "next_offset": next_offset, "project_id": project.id,
    }, msg=f"本批导入 {stats['imported']} 条、更新 {stats['updated']} 条（列表共 {len(items)} 条）")


def _single_yt_playlist(url: str, payload: dict):
    """single 入口贴 YT 播放列表 → 循环分页整夹（20261126）。

    对称抖音收藏夹在 single 的路由（口令/fid → _start_collects_import）：
    单条框贴列表链接=用户想采这个列表，自动采完而非报「无法识别的平台」。
    复用 batch 的 _import_yt_playlist 单页实现，聚合到终态返回。
    """
    ai_level = payload.get("ai_level") or "basic"
    fetch_ts = bool(payload.get("fetch_transcript", True))
    offset = 0
    total_imported = total_updated = total_failed = 0
    project_id = None
    for _page in range(50):  # 防御上限：50 页 × 20 = 1000 条
        r = _import_yt_playlist(
            {"type": "yt_playlist", "url": url},
            ai_level, fetch_ts, 20, offset, payload)
        body = r.get_json() if hasattr(r, "get_json") else (r or {})
        if not body or body.get("code") != 0:
            return r  # 错误原样透传（解析失败/私人列表等中文引导）
        d = body.get("data") or {}
        total_imported += int(d.get("imported") or 0)
        total_updated += int(d.get("updated") or 0)
        total_failed += int(d.get("failed") or 0)
        project_id = d.get("project_id") or project_id
        nxt = d.get("next_offset")
        if nxt is None:
            break
        offset = int(nxt)
    msg = (f"播放列表已全部导入：新增 {total_imported}、更新 {total_updated}"
           + (f"、失败 {total_failed}" if total_failed else ""))
    return ok({"imported": total_imported, "updated": total_updated,
               "failed": total_failed, "project_id": project_id}, msg=msg)


# ---- 单条链接（平台自动识别） ----


# D6 抖音链接形态白名单：单视频（/video/、/note/、/article/ 图文、modal_id）与收藏夹/合集形态。
# 收藏夹形态对照 f2 源码 utils.py 的 _DOUYIN_MIX_URL_PATTERN = collection/([^/?]*)，
# 另补 App 分享常见的 /favorite/ 与 fid/collection_id 参数形态。
_DOUYIN_VIDEO_PATTERNS = (
    re.compile(r"/video/(\d+)", re.I),
    re.compile(r"/note/(\d+)", re.I),
    re.compile(r"/article/(\d+)", re.I),  # v1.6.3 图文一期：网页版图文文章页
    re.compile(r"modal_id=(\d+)", re.I),
)
_DOUYIN_COLLECT_PATTERNS = (
    re.compile(r"/collection/(\d+)", re.I),
    re.compile(r"/favorite/(\d+)", re.I),
    re.compile(r"[?&](?:fid|collection_id)=(\d+)", re.I),
)


def _classify_douyin_target(url: str) -> tuple[str, str]:
    """抖音 URL/文本 → (kind, id)：kind ∈ video / collection / unknown。

    单视频优先判定（modal_id/视频页是现有白名单语义），收藏夹形态命中即
    路由整夹采集——此前只认 /video/、modal_id、note，收藏夹分享报「无法解析」。
    """
    for p in _DOUYIN_VIDEO_PATTERNS:
        m = p.search(url or "")
        if m:
            return "video", m.group(1)
    for p in _DOUYIN_COLLECT_PATTERNS:
        m = p.search(url or "")
        if m:
            return "collection", m.group(1)
    return "unknown", ""


def _expand_douyin_short(short_url: str) -> str:
    """v.douyin.com 短链 302 展开为最终 URL（失败/落点非抖音域返回空串）。

    安全修（20261118）：落点 host 白名单——与 b23.tv 通道（imports.py 671-673）
    同款纵深：入口 host 已校验，302 落点也必须仍是抖音系域名，防「短链服务
    被劫持/开放重定向」把服务端出站引到任意域。
    """
    try:
        resp = httpx.get(short_url, timeout=10, follow_redirects=True, trust_env=False,
                         headers={"User-Agent": "Mozilla/5.0"})
        final = str(resp.url)
        host = (urlparse(final).hostname or "").lower()
        if host.endswith(".douyin.com") or host.endswith(".iesdouyin.com") \
                or host in ("douyin.com", "iesdouyin.com"):
            return final
        return ""
    except Exception:
        return ""


def _resolve_douyin_share(text: str) -> tuple[str, str, str, str]:
    """抖音分享文本统一解析（D6）→ (kind, id, final_url, code)。

    流程（用户实测形态：「0u:/- U@Y.mq :6pm 04/07 …##code##[抖音口令]」）：
    ① 文本内联明确形态（/video/、/note/、modal_id、/collection/、fid）直接判；
    ② 否则提取口令码 ##xxx## 或 v.douyin.com 短链 → 302 展开 → 判最终形态。
    """
    s = text or ""
    kind, rid = _classify_douyin_target(s)
    if kind != "unknown":
        return kind, rid, s, ""
    code = ""
    m = re.search(r"##([0-9A-Za-z]+)##", s)
    if m:
        code = m.group(1)
        short = f"https://v.douyin.com/{code}/"
    else:
        sm = re.search(r"https?://v\.douyin\.com/[A-Za-z0-9_\-]+/?", s)
        short = sm.group(0) if sm else ""
    if not short:
        return "unknown", "", "", code
    final = _expand_douyin_short(short)
    kind, rid = _classify_douyin_target(final)
    return kind, rid, final, code


_enrich_batch_lock = __import__("threading").Lock()  # 审核修（🟡）：防并发导入多线程重复消费同批 pending


def _schedule_enrich_batch() -> None:
    """后台线程跑 AI 增强批量消费（v1.8.0 审计⑤：B站/YouTube/单条链路的执行点）。

    collector（抖音整夹）有自己的调度；本函数覆盖 imports 全链路——
    enriched/full 档入库后 pending 由这里消费，AI 摘要不再依赖抖音任务顺带清。
    审核修（🟡）：_enrich_batch_lock 串行化——连续导入/与 collector 调度并发时
    多线程同时消费同一批 pending 会重复 LLM 增强（双倍 token 且后写覆盖）。
    """
    import app as app_pkg

    app_instance = app_pkg._current_app

    def _run():
        with app_instance.app_context():
            if not _enrich_batch_lock.acquire(blocking=False):
                return  # 已有批处理在跑——本轮 pending 会被它一并消费
            try:
                from app.services import ai_enrich

                ai_enrich.enrich_pending_batch(limit=200)
            except Exception:
                logger.warning("后台 AI 增强批量失败（不影响导入）", exc_info=True)
            finally:
                _enrich_batch_lock.release()

    threading.Thread(target=_run, daemon=True, name="enrich-batch").start()


def _mark_chain(raw, stage: str, status: str, reason: str = "") -> None:
    """记录文案链路某级状态（D9 content_chain：ok/empty/failed/skipped + reason）。

    平台 AI 总结(0 token) → 平台字幕 → 本地 ASR 三级；取不到必须明示
    降级原因（修复6：不静默跳过、不拿空当成功）。多级原因拼接保留
    （「；」分隔）——第一环的降级原因不被后级覆盖丢失。
    """
    extra = getattr(raw, "extra", None)
    if not isinstance(extra, dict):
        extra = {}
        raw.extra = extra
    chain = extra.setdefault("content_chain", {})
    chain[stage] = status
    if reason:
        # 报告#29：按级落独立 reason 键（{stage}_reason）——详情页三级降级原因不再三行同文
        chain[f"{stage}_reason"] = reason
        old = chain.get("reason") or ""
        if not old:
            chain["reason"] = reason
        elif reason not in old:
            chain["reason"] = f"{old}；{reason}"


def _launch_collect(task_id: int, ai_level: str) -> None:
    """后台线程启动采集状态机（与 api/tasks._launch 同款，不阻塞 API 响应）。"""
    import threading

    import app as app_pkg
    from app.adapters.douyin.collector import Collector

    app_instance = app_pkg._current_app  # create_app 时保存的全局引用

    def _run_with_ctx():
        with app_instance.app_context():
            Collector(task_id, ai_level=ai_level).run()

    threading.Thread(target=_run_with_ctx, daemon=True, name=f"collect-{task_id}").start()


def _start_collects_import(collects_id: str, payload: dict, source_url: str = ""):
    """D6：收藏夹分享形态 → 路由整夹采集（建 CollectTask + 后台状态机）。

    与 api/tasks.start_collect 同口径：演示模式拦截、同收藏夹复用项目、
    任务 target_name=collects_id（collector 按 ID 匹配收藏夹，不猜名称）。
    """
    from datetime import datetime, timedelta

    from app.models import CollectTask, DouyinAccount, Project
    from app.services import mode_service

    if mode_service.is_demo_mode():
        return fail("当前为演示模式，不发起真实采集——请在顶栏切换到「正式模式」", code=403)
    # 每日上限（与 start_collect 同口径：只计真实新增成功条目）
    try:
        daily_limit = int(settings_service.get("collect_daily_limit", "300") or 300)
    except ValueError:
        logger.info("collect_daily_limit 配置非法，回退默认 300")
        daily_limit = 300
    today_count = sum(
        (t.success_count or 0)
        for t in CollectTask.query.filter(
            CollectTask.user_id == current_user.id,
            CollectTask.status.in_(["success", "partial", "running", "paused"]),
        ).all()
        if t.started_at and t.started_at >= datetime.now() - timedelta(days=1)
    )
    if today_count >= daily_limit:
        return fail(f"今日采集量已达上限（{daily_limit} 条），请明天再试或在设置中调整")

    project = Project.query.filter_by(
        user_id=current_user.id, platform="douyin", source_collects_id=collects_id
    ).first()
    if project is None:
        project = Project(
            user_id=current_user.id,
            name=payload.get("project_name") or f"抖音收藏夹 {collects_id}",
            source_collects_id=collects_id,
            source_url=source_url or None,
            mode="collects",
            status="running",
        )
        db.session.add(project)
        db.session.flush()
        # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用）
        from app.services import folder_service

        folder_service.ensure_project_folder(project.name)
    else:
        project.status = "running"

    account = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
    task = CollectTask(
        user_id=current_user.id,
        project_id=project.id,
        account_id=account.id if account else None,
        type="collects",
        target_name=collects_id,
        status="pending",
    )
    db.session.add(task)
    db.session.commit()
    audit_service.log(
        "task.start",
        {"collects_id": collects_id, "via": "share_link"}, user_id=current_user.id,
    )
    _launch_collect(task.id, payload.get("ai_level") or "enriched")
    return ok(
        {"task_id": task.id, "collects_id": collects_id, "routed": "collect",
         "project_id": project.id},
        msg="识别为收藏夹分享，已发起整夹采集（进度见「近期任务」，可展开逐条明细）",
    )




def _get_policy() -> str:
    """读全局视频下载策略（video_store.POLICY_VALUES，非法值回退 POLICY_DEFAULT=extract_only——
    20261111 校订：原注释误写「回退默认 keep」，以代码为准）。"""
    from app.services.video_store import POLICY_DEFAULT, POLICY_KEY, POLICY_VALUES

    v = (settings_service.get(POLICY_KEY, POLICY_DEFAULT) or "").strip()
    return v if v in POLICY_VALUES else POLICY_DEFAULT


def _download_single_video(platform: str, vid: str, title: str, page_url: str,
                           quality: str | None = None) -> tuple[str, str, bool]:
    """单条入库的视频下载（模式三/模式二才会走到这里；模式一不下载）。

    quality（0.6）：keep 模式传 None=读用户画质设置；temp 模式传 "worst"
    （转写素材最低画质，省流量——画质设置仅模式三生效）。
    返回：(video_path 或 "", 错误说明 或 "", 是否本次真实下载)——下载失败**不阻断入库**，
    错误随响应带出；0.6c 复用命中存量文件时 downloaded=False（temp 清理不得删存量）。
    仅单条路径生效；批量导入（收藏夹/播放列表）不下载，避免一次拉几十 GB。
    """
    from app.services.video_downloader import download_platform_video
    from app.services.video_store import platform_dir

    cookie = settings_service.get("bili_cookie") if platform == "bilibili" else ""
    try:
        path, downloaded = download_platform_video(platform, page_url, vid, title or vid,
                                                   platform_dir(platform), cookie,
                                                   quality=quality)
        return str(path), "", bool(downloaded)
    except Exception as exc:
        logger.warning("%s 视频下载失败（入库照常）：%s", platform, exc)
        return "", str(exc)[:160], False


def _asr_fallback(platform: str, raw, v_path: str, v_err: str, policy: str) -> tuple[str, str]:
    """B站/YouTube 官方字幕不可用时的本地模型转写保底（需求：防官方转写用不了）。

    - 模式二/三：视频已下载到 video 目录 → 直接转写本地文件
    - 模式一（extract_only）：临时下载到系统临时目录 → 转写 → finally 删除
      （复用 vkb_asr_ 前缀，不落 video 目录，孤儿由启动清理兜底）
    - 语言自动检测（B站/YouTube 内容不一定是中文）
    返回：(transcript, note)；转写异常/无产出降级空串并说明。
    """
    import shutil

    from app.services import asr

    def _run_asr(path) -> str:
        """转写 + 回填 raw 时间轴（mock 替身返回普通 str 时 segments 为空）。"""
        text = asr.transcribe(path, language=None)
        segs = asr.segments_of(text)
        if segs:
            raw.subtitle_segments = segs
        return text

    from app.services.video_service import page_url_of

    page_url = (page_url_of("bilibili", raw.aweme_id, getattr(raw, "video_url", "") or "")
                if platform == "bilibili"
                else page_url_of("youtube", raw.aweme_id, getattr(raw, "video_url", "") or ""))
    if v_err:
        return "", f"官方字幕不可用且视频下载失败（{v_err[:80]}），无法本地转写"
    if v_path:
        text = _run_asr(v_path)
        if text:
            return text, "官方字幕不可用，已用本地模型转写"
        return "", "官方字幕不可用，本地转写未产出文案（视频按策略处理）"
    if policy != "extract_only":
        return "", ""  # 不应到达：keep/temp 无视频仅当下载失败（v_err 已拦）
    # 0.6c 复用：视频根下已有同 ID 文件 → 直接转写存量文件，零下载零删除
    from app.services.video_store import find_existing_video

    existing = find_existing_video(platform, raw.aweme_id)
    if existing is not None:
        text = _run_asr(existing)
        if text:
            return text, "官方字幕不可用，已复用本地视频转写"
        return "", "官方字幕不可用，本地转写未产出文案（复用的本地视频保留）"
    # 0.1：临时目录放 video/_temp/（替代系统 %TEMP%），孤儿由启动清理兜底
    from app.services.video_store import make_asr_temp_dir

    tmp = make_asr_temp_dir()
    try:
        try:
            from app.services.video_downloader import download_platform_video

            cookie = settings_service.get("bili_cookie") if platform == "bilibili" else ""
            p, _ = download_platform_video(platform, page_url, raw.aweme_id,
                                           raw.title or raw.aweme_id, tmp, cookie,
                                           quality="worst")  # 0.6：转写素材永远最低画质
        except Exception as exc:
            return "", f"官方字幕不可用，临时下载转写素材失败（{str(exc)[:80]}）"
        text = _run_asr(p)
        if text:
            return text, "官方字幕不可用，已临时下载并本地转写（素材已删）"
        return "", "官方字幕不可用，本地转写未产出文案（临时素材已删）"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def single_import_impl(payload: dict):
    """single_import 的纯逻辑体（口令递归用）。"""
    url = (payload.get("url") or "").strip()
    ai_level = payload.get("ai_level") or "basic"
    if not url:
        return fail("请输入链接")
    # 报告#1：搜索「一键入库」可选分类（入口路由已校验存在）；非法值一律忽略
    try:
        folder_id = int(payload.get("folder_id")) if payload.get("folder_id") else None
    except (TypeError, ValueError):
        folder_id = None

    # b23.tv 短链（B站官方分享短链）：跟随 302 展开成 BV 视频页再走 B站通道
    if "b23.tv" in url:
        m = re.search(r"https?://b23\.tv/[A-Za-z0-9]+/?", url)
        if m:
            try:
                r302 = httpx.get(m.group(0), timeout=10, follow_redirects=True, trust_env=False,
                                 headers={"User-Agent": "Mozilla/5.0"})
                # host 后缀精确匹配（SSRF 防御：子串判断可被 evil.com/?x=bilibili.com 绕过）
                _host = (urlparse(str(r302.url)).hostname or "").lower()
                if _host == "bilibili.com" or _host.endswith(".bilibili.com"):
                    payload = dict(payload)
                    payload["url"] = str(r302.url)
                    return single_import_impl(payload)
                return fail(f"b23.tv 短链展开后不是B站页面：{str(r302.url)[:80]}", code=1002)
            except httpx.HTTPError as exc:
                return fail(f"b23.tv 短链展开失败：{str(exc)[:120]}", code=1002)
        return fail("无法识别的 b23.tv 短链", code=1002)

    if _norm_bili(url):
        client = _bili_client()
        try:
            multi_fn = getattr(client, "get_video_detail_multi", None)
            if multi_fn is not None:
                raws = asyncio.run(multi_fn(url))
            else:  # 测试替身/旧客户端只有 get_video_detail——包装成单元素列表
                one = asyncio.run(client.get_video_detail(url))
                raws = [one] if one else []
        except Exception as exc:
            return fail(f"B站视频解析失败：{str(exc)[:120]}", code=1002)
        raws = [r for r in raws if r is not None]
        if not raws:
            return fail("无法识别的B站链接（需要 BV号/av号/视频页链接）")
        raw = raws[0]  # 主视频：文案链路与下载只走主视频（分P/合集各集只落身份证）
        summary = asyncio.run(client.get_ai_summary(raw.aweme_id))
        if summary:
            raw.platform_ai_summary = summary
            _mark_chain(raw, "platform_summary", "ok")
        else:
            # 修复6：AI 总结取空不静默——明示降级原因（链路继续走字幕/ASR）
            _mark_chain(raw, "platform_summary", "empty",
                        reason="平台未返回 AI 总结（该视频可能未生成总结）——已降级字幕/本地 ASR")
        policy = _get_policy()
        fetch_ts = bool(payload.get("fetch_transcript", True))
        segs = []
        sub = ""
        if fetch_ts:
            seg_method = getattr(client, "get_subtitle_segments", None)
            if seg_method is not None:
                segs = asyncio.run(seg_method(raw.aweme_id)) or []
                sub = "\n".join(s["text"] for s in segs)
            else:  # 测试替身/旧客户端只有 get_subtitle
                sub = asyncio.run(client.get_subtitle(raw.aweme_id)) or ""
            _mark_chain(raw, "subtitles", "ok" if sub else "empty",
                        reason="" if sub else "平台无字幕")
        else:
            _mark_chain(raw, "subtitles", "skipped", reason="未勾选拉取文案")
        if segs:
            raw.subtitle_segments = segs  # 0.5：官方字幕时间轴
        # 模式二/三先落视频（本地转写保底要用素材；模式一不预下载）
        from app.services.video_service import page_url_of as _pon

        v_path, v_err, v_dl = ("", "", False)
        if policy in ("keep", "temp"):
            v_path, v_err, v_dl = _download_single_video(
                "bilibili", raw.aweme_id, raw.title,
                _pon("bilibili", raw.aweme_id, getattr(raw, "video_url", "") or ""),
                quality=None if policy == "keep" else "worst")
        asr_note = ""
        if fetch_ts and not sub:
            sub, asr_note = _asr_fallback("bilibili", raw, v_path, v_err, policy)
            _mark_chain(raw, "asr", "ok" if sub else "failed",
                        reason=("" if sub else (asr_note or "本地转写未产出文案")))
        elif sub:
            _mark_chain(raw, "asr", "skipped", reason="已有平台字幕，未触发本地转写")
        else:
            _mark_chain(raw, "asr", "skipped", reason="未勾选拉取文案")
        if sub:
            raw.subtitle_text = sub[:20000]
        project = _get_or_create_project("B站单条入库", mode="manual")
        # 多集（分P/合集）逐集 upsert，同归一个项目；单集时 raws 长度 1、行为不变
        created = _upsert_many(raws, project, "B站单条", "", ai_level, "bilibili",
                               folder_id=folder_id, overwrite_subtitle=fetch_ts)
        # 模式二：字幕（平台/本地保底）+ 身份证均已落库 → 删除视频文件；
        # upsert 失败则保留并提示，避免字幕/身份证丢失后视频也没了；
        # 0.6c：只删本次真实下载的（v_dl），复用的存量文件绝不删
        cleaned = False
        if policy == "temp" and v_path and v_dl and created["failed"] == 0:
            try:
                Path(v_path).unlink()
                cleaned = True
            except OSError as exc:
                logger.warning("模式二视频清理失败（保留）：%s：%s", v_path, exc)
        if len(raws) > 1:
            # 多集（分P/合集）：明示总集数与入库结果（修复：合集/分P 曾只抓 1 集）
            msg = (f"共 {len(raws)} 集，入库 {created['imported']} 集"
                   f"、更新 {created['updated']} 集")
            if created.get("failed"):
                msg += f"、失败 {created['failed']} 集"
        else:
            msg = "已入库" if created["imported"] else "已在库，已更新"
        if created.get("upgraded"):
            msg += f"（已升级 {created['upgraded']} 条为入知识库，向量化中）"
        if cleaned:
            msg += "（视频已提取完成并按策略删除，字幕与身份证已保存）"
        elif v_path:
            msg += f"（视频已下载：{v_path}）"
        elif v_err:
            msg += f"（视频下载失败：{v_err}）"
        if asr_note:
            msg += f"（{asr_note}）"
        # BUG-15 修：写任务表 + 返回补落库位置（项目名/项目id/身份证id）——助手闭环
        _record_single_task(project, raw.title, created["imported"], created.get("failed", 0))
        return ok({"created": created["imported"] > 0, "video_url": raw.video_url,
                   "video_path": "" if cleaned else v_path, "video_error": v_err,
                   "video_cleaned": cleaned, "asr_fallback": bool(asr_note),
                   "total_parts": len(raws),
                   **_single_locate(created)}, msg=msg)

    if _norm_yt(url):
        client = YoutubeClient()
        try:
            raw = asyncio.run(client.get_video_detail(url))
        except Exception as exc:
            return fail(f"YouTube 解析失败：{str(exc)[:120]}（需要代理）", code=1002)
        if raw is None:
            return fail("无法识别的 YouTube 链接")
        policy = _get_policy()
        fetch_ts = bool(payload.get("fetch_transcript", True))
        segs = []
        ts = ""
        # YouTube 无官方 AI 总结（0 token 环不适用）——链路直接从字幕起
        _mark_chain(raw, "platform_summary", "skipped", reason="YouTube 无官方 AI 总结")
        if fetch_ts:
            seg_method = getattr(client, "get_transcript_segments", None)
            if seg_method is not None:
                segs = asyncio.run(seg_method(raw.aweme_id)) or []
                ts = "\n".join(s["text"] for s in segs)
            else:  # 测试替身/旧客户端只有 get_transcript
                ts = asyncio.run(client.get_transcript(raw.aweme_id)) or ""
            _mark_chain(raw, "subtitles", "ok" if ts else "empty",
                        reason="" if ts else "平台无字幕")
        else:
            _mark_chain(raw, "subtitles", "skipped", reason="未勾选拉取文案")
        if segs:
            raw.subtitle_segments = segs  # 0.5：YouTube 字幕时间轴
        v_path, v_err, v_dl = ("", "", False)
        if policy in ("keep", "temp"):
            v_path, v_err, v_dl = _download_single_video(
                "youtube", raw.aweme_id, raw.title,
                f"https://www.youtube.com/watch?v={raw.aweme_id}",
                quality=None if policy == "keep" else "worst")
        asr_note = ""
        if fetch_ts and not ts:
            ts, asr_note = _asr_fallback("youtube", raw, v_path, v_err, policy)
            _mark_chain(raw, "asr", "ok" if ts else "failed",
                        reason=("" if ts else (asr_note or "本地转写未产出文案")))
        elif ts:
            _mark_chain(raw, "asr", "skipped", reason="已有平台字幕，未触发本地转写")
        else:
            _mark_chain(raw, "asr", "skipped", reason="未勾选拉取文案")
        if ts:
            raw.subtitle_text = ts[:20000]
        project = _get_or_create_project("YouTube单条入库", mode="manual")
        created = _upsert_many([raw], project, "YouTube单条", "", ai_level, "youtube",
                               folder_id=folder_id, overwrite_subtitle=fetch_ts)
        cleaned = False
        # 0.6c：只删本次真实下载的（v_dl），复用的存量文件绝不删
        if policy == "temp" and v_path and v_dl and created["failed"] == 0:
            try:
                Path(v_path).unlink()
                cleaned = True
            except OSError as exc:
                logger.warning("模式二视频清理失败（保留）：%s：%s", v_path, exc)
        msg = "已入库" if created["imported"] else "已在库，已更新"
        if created.get("upgraded"):
            msg += f"（已升级 {created['upgraded']} 条为入知识库，向量化中）"
        if cleaned:
            msg += "（视频已提取完成并按策略删除，字幕与身份证已保存）"
        elif v_path:
            msg += f"（视频已下载：{v_path}）"
        elif v_err:
            msg += f"（视频下载失败：{v_err}）"
        if asr_note:
            msg += f"（{asr_note}）"
        # BUG-15 修：同 B站分支——补落库位置 + 写任务表
        locate = _single_locate(created)
        _record_single_task(project, raw.title, created["imported"], created.get("failed", 0))
        return ok({"created": created["imported"] == 1, "video_url": raw.video_url,
                   "video_path": "" if cleaned else v_path, "video_error": v_err,
                   "video_cleaned": cleaned, "asr_fallback": bool(asr_note), **locate}, msg=msg)

    # YouTube 频道页（@handle）：识别得出平台但形态暂不支持——给明确指引而非「无法识别」
    if re.search(r"youtube\.com/@[A-Za-z0-9_.-]+|youtube\.com/channel/", url):
        return fail("暂不支持 YouTube 频道页导入——请粘贴该频道下的某个视频链接或播放列表链接", code=1002)

    # 抖音（v7 浏览器采集流水线：解析→下载→转写→文案）
    if re.search(r"douyin\.com|iesdouyin", url):
        return _douyin_collect(payload)

    # 兜底：无法识别的平台（原实现此处递归自调——参数相同必然无限递归栈溢出 500）
    return fail("无法识别的链接平台——目前支持 抖音 / B站 / YouTube 链接", code=1002)


def _douyin_collect(payload: dict):
    """抖音采集全流程：douyin_collector 解析+下载+转写 → upsert → 一键复制文案。

    支持整段分享文本（自动提取链接/拦截纯口令），视频按全局下载策略处理：
    模式三落 video/{douyin}/{folder}/ 保留；模式二在身份证+字幕落库后删除；
    模式一在系统临时目录 ASR（collector 内 finally 清理），不落 video 目录。
    """
    from app.services import douyin_collector
    from app.services.video_store import platform_dir

    url = (payload.get("url") or "").strip()
    ai_level = payload.get("ai_level") or "basic"
    fetch_ts = bool(payload.get("fetch_transcript", True))
    mode = _get_policy()
    folder = (payload.get("folder") or "待整理").strip()
    # 报告#1：搜索「一键入库」可选分类（入口路由已校验存在）；非法值一律忽略
    try:
        folder_id = int(payload.get("folder_id")) if payload.get("folder_id") else None
    except (TypeError, ValueError):
        folder_id = None

    try:
        result = douyin_collector.collect_single(url, platform_dir("douyin", folder),
                                                 ai_level=ai_level, fetch_transcript=fetch_ts,
                                                 mode=mode)
    except ApiError as exc:
        return fail(exc.message, code=exc.code)
    except ValueError as exc:
        return fail(str(exc))

    raw = result["raw"]
    # D9 文案链路（抖音=平台总结(0token)→字幕→本地 ASR）：platform_summary 由
    # mapper 解析时记入；此处补字幕级（抖音无公开字幕接口）与 ASR 级（collect_single
    # 的转写结果）——取不到明示降级原因，不静默（修复6）
    _mark_chain(raw, "subtitles", "skipped", reason="抖音无公开字幕接口，直接走本地转写")
    if result["transcript"]:
        _mark_chain(raw, "asr", "ok", reason="本地转写已产出文案")
    else:
        _mark_chain(raw, "asr", "empty",
                    reason="本地转写未产出文案（图集/无语音或内容受限）")
    project = _get_or_create_project(payload.get("project_name") or "抖音采集", mode="manual")
    # 终极测试 N1 扩展：单条勾选拉取文案=显式要新文案 → 覆盖旧文案（不再假成功）
    created = _upsert_many([raw], project, "抖音采集", "", ai_level, "douyin",
                           folder_id=folder_id, overwrite_subtitle=fetch_ts)

    # 模式二：字幕（转写文本已进 RawVideo）+ 身份证均落库后，才允许删除视频；
    # upsert 失败或 ASR 未产出文案（字幕是抖音唯一文案来源）则保留并提示（需求五）
    video_cleaned = bool(result["video_cleaned"])  # 模式一：临时文件已在 collector 内清理
    video_path = result["video_path"] or ""
    note = ""
    # 0.6c：temp 删除只删本次真实下载的（downloaded）——复用的存量文件绝不删
    if result.get("temp_video") and video_path and result.get("downloaded"):
        if created["failed"] == 0 and result["transcript"]:
            try:
                Path(video_path).unlink()
                video_cleaned = True
                note = "（字幕与身份证已保存，临时视频已按策略删除）"
            except OSError as exc:
                logger.warning("模式二视频清理失败（保留）：%s：%s", video_path, exc)
                note = "（视频清理失败已保留，可手动删除）"
        elif created["failed"]:
            note = "（入库失败，视频已保留以防字幕丢失）"
        else:
            note = "（转写未产出文案，视频已保留——可在设置切换策略后重试）"
        video_path = "" if video_cleaned else video_path

    audit_service.log("import.douyin_single", {
        "aweme_id": raw.aweme_id, "video": bool(video_path),
        "transcript_len": len(result["transcript"]),
        "video_cleaned": video_cleaned, "policy": mode,
        "vision": ((raw.extra or {}).get("content_chain") or {}).get("vision", ""),
    }, user_id=current_user.id)
    gallery_note = result.get("gallery_note") or ""
    # BUG-15 修：同 B站/YouTube——写任务表 + 返回补落库位置（助手闭环）
    _record_single_task(project, raw.title, created["imported"], created.get("failed", 0))
    return ok({
        "created": created["imported"] == 1,
        "video_url": raw.video_url,
        "copy_text": result["copy_text"],       # 一键复制文案（对标爱媒工具）
        "video_path": video_path,               # 模式三的落盘位置；模式一/二删除后为空
        "video_size": result["video_size"],
        "video_cleaned": video_cleaned,
        "video_reused": bool(result.get("video_reused")),  # 0.6c：本次复用存量零下载
        "downloaded": bool(result.get("downloaded")),      # 0.6c：本次真实下载
        "transcript_len": len(result["transcript"]),
        "images": (raw.extra or {}).get("images") or [],   # 图文一期：图片画廊
        "seconds": result["seconds"],
        **_single_locate(created),
    }, msg=(f"已入库（{'视频+' if video_path else ''}{'文案' if result['transcript'] else '无转写文案——图集/无语音或内容受限'}，耗时 {result['seconds']} 秒）{gallery_note}{note}"
            if created["imported"] else
            f"已在库，{'文案已更新（重转写覆盖）' if result['transcript'] and created.get('subtitle_overwritten') else ('文案未变化（与库中一致）' if result['transcript'] else '无转写文案（图集/无语音或内容受限）')}{gallery_note}{note}"))


@bp.post("/local-folder")
def local_folder_import():
    """2.9 本地视频批量导入：body {"path": 目录, "ai_level": "basic"}。

    扫描 mp4/mkv/webm/mov/avi（递归）→ 指纹去重 → ASR 转写 → 建身份证入库；
    后台任务（CollectTask type=local_import），进度走 /api/tasks/<id> 轮询。
    """
    payload = request.get_json(silent=True) or {}
    folder = (payload.get("path") or "").strip()
    if not folder:
        return fail("请填写视频目录路径")
    from app.services import local_import

    try:
        task_id = local_import.start_import(
            folder, ai_level=payload.get("ai_level") or "basic")
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"导入启动失败：{str(exc)[:120]}", code=1001)
    return ok({"task_id": task_id},
              msg="本地视频导入已开始（转写逐条进行，进度见「近期任务」展开明细）")


@bp.post("/single")
def single_import():
    """单条链接入库：自动识别 douyin / bilibili / youtube。

    注意必须**透传完整 payload**（fetch_transcript / folder 等）——
    此前只重建 {url, ai_level}，前端勾选项全部静默失效（回归测试 test_douyin_cleanup 暴露）。
    """
    payload = request.get_json(silent=True) or {}
    url = (payload.get("url") or "").strip()
    ai_level = payload.get("ai_level") or "basic"
    if not url:
        return fail("请输入链接")
    payload["url"] = url  # 规范化后回填，透传其余字段
    payload["ai_level"] = ai_level  # 缺省处理级别回填（此前变量悬空，basic 档缺省实际未生效）
    # 报告#1：入库前校验所选分类存在——避免「提示成功但分类没挂上」的假成功
    if payload.get("folder_id"):
        from app.models import Folder

        try:
            fid = int(payload["folder_id"])
        except (TypeError, ValueError):
            return fail("所选分类参数非法")
        if db.session.get(Folder, fid) is None:
            return fail("所选分类不存在，请重新选择")
        payload["folder_id"] = fid

    if _norm_bili(url):
        return single_import_impl(payload)
    # 20261126：单条入口贴 YT 播放列表 → 自动整夹（对称抖音收藏夹路由）。
    # 此前落到末尾 fail「无法识别的链接平台」——明明是 YouTube 链接，误导用户；
    # watch?v=X&list=Y 混合链接仍走单条（_norm_yt 认 v=，看该视频语义优先）。
    if re.search(r"youtube\.com/playlist\?", url):
        return _single_yt_playlist(url, payload)
    if _norm_yt(url):
        return single_import_impl(payload)

    # 抖音手机口令（##xxx##[抖音口令]）/ 分享短链文本（D6）：提取口令码或
    # v.douyin.com 短链 → 302 展开 → 按**最终形态**路由：
    #   单视频（/video/、/note/、modal_id）→ 单条入库；
    #   收藏夹/合集（/collection/、/favorite/、fid 等）→ 整夹采集；
    #   展不开/其他形态 → 引导手机端操作获取链接
    # v1.6.3：ŠŠ 口令（App 专属分享格式）先拦截——给人话引导而非「无法识别的链接平台」
    if "ŠŠ" in url:
        from app.services.douyin_collector import is_ss_passcode

        if is_ss_passcode(url):
            return fail(
                "这是抖音 App 的「ŠŠ 口令」分享文本——口令只有手机抖音能识别，网页端无法解析。"
                "两个办法：① 手机上点开这条分享→右上角…→「复制链接」，把得到的 "
                "v.douyin.com 短链粘进来即可；② 在抖音网页版（douyin.com）搜索该文章标题，"
                "复制浏览器地址栏的 www.douyin.com/article/… 链接粘进来",
                code=1002,
            )
    if "##" in url or "抖音口令" in url or "v.douyin.com" in url \
            or "/collection/" in url or re.search(r"[?&]fid=\d+", url):
        kind, rid, final, code = _resolve_douyin_share(url)
        if kind == "video":
            payload["url"] = final or url
            return single_import_impl(payload)
        if kind == "collection" and rid:
            return _start_collects_import(rid, payload, source_url=final)
        return fail(
            ((f"口令/短链「{code}」未能解析出视频或收藏夹" if code
              else "该口令/短链未能解析出视频或收藏夹（可能缺提取码或形态不支持）")
             + "（抖音口令需 App 内识别，或分享的是直播/图集等暂不支持的形态）。"
              "两个办法：① 手机上点开这条分享→右上角…→「复制链接」，把得到的 "
              "v.douyin.com 短链粘进来即可；② 如果分享的是收藏夹，在抖音 App 里打开"
              "该收藏夹→分享→复制链接后用「发起采集」"),
            code=1002,
        )

    return single_import_impl(payload)
