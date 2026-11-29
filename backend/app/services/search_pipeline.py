# -*- coding: utf-8 -*-
"""
智能搜索流水线（功能2 主流程）

职责：意图澄清（≤3 追问 / 不答则多方向兜底）→ 多方向站内搜索 →
     两段式打分 → 分组结果 + 已入库标注 → 多轮收敛（PRD 6.x / AC-6-x）。
"""
from __future__ import annotations

import json
import logging
import uuid


from app.adapters.base import RawVideo
from app.extensions import db
from app.models import SearchRecord, VideoCard
from app.prompts import prompt_loader
from app.services import llm_client, score_service, settings_service
from app.utils.context import current_uid

logger = logging.getLogger(__name__)

CLARIFY_MAX = 3  # 最多追问轮数（PRD 6.1）


def start(raw_query: str, deep_think: bool | None = None, opts: dict | None = None) -> dict:
    """发起搜索：先判断是否需要意图澄清。

    参数：deep_think — 深度思考开关（None 用设置默认 deep_think_search）
    返回：{"stage": "clarify"|"results", "clarify": {...}, "session_id": str, ...}
    """
    session_id = uuid.uuid4().hex
    raw_query = (raw_query or "").strip()
    if not raw_query:
        raise ValueError("请输入搜索需求")
    _resolve_opts(opts)  # 入口即校验（深测 P2：非法 platforms 不能等到澄清后才报）
    if deep_think is None:
        deep_think = settings_service.get("deep_think_search", "0") == "1"

    # 意图澄清（LLM 判断缺口；无 LLM 直接多方向兜底）
    clarify = _clarify(raw_query, deep_think=bool(deep_think))
    if clarify and clarify.get("need_clarify"):
        _save_record(raw_query, session_id, clarify_round=1, keywords=[], direction=None, results=[])
        return {"stage": "clarify", "session_id": session_id, "clarify": clarify, "raw_query": raw_query}

    return _search_multi_direction(raw_query, session_id, clarify_hints="", clarify_round=0,
                                   deep_think=bool(deep_think), opts=opts)


def answer_clarify(session_id: str, raw_query: str, answers: list[str], deep_think: bool = False,
                   opts: dict | None = None) -> dict:
    """用户回答追问 → 生成 hints 继续搜索（第 2 轮）。"""
    # v13 bug#29：伪造/过期 session_id 曾直接触发全链路真实搜索（LLM+三平台采集，
    # 分钟级耗时+token 浪费）——入口先校验会话存在
    snap = get_session(session_id)
    if snap is None:
        raise ValueError("搜索会话不存在，请重新发起搜索")
    # 报告#9：原始需求以会话首轮记录为准——澄清期间主框被误改不再污染新记录
    raw_query = snap["raw_query"] or raw_query
    hints = "；".join(a for a in answers if a and a.strip())
    _resolve_opts(opts)
    return _search_multi_direction(raw_query, session_id, clarify_hints=hints, clarify_round=1,
                                   deep_think=deep_think, opts=opts)


def refine(session_id: str, raw_query: str, new_direction: str, deep_think: bool = False,
           opts: dict | None = None) -> dict:
    """方向不对继续追问重搜（2–3 轮收敛，AC-6-6）。"""
    snap = get_session(session_id)
    if snap is None:
        raise ValueError("搜索会话不存在，请重新发起搜索")
    # 报告#9：同 answer_clarify——原始需求始终取会话首轮记录，防主框误改污染
    raw_query = snap["raw_query"] or raw_query
    _resolve_opts(opts)
    return _search_multi_direction(
        raw_query, session_id, clarify_hints=new_direction, clarify_round=2,
        deep_think=deep_think, opts=opts
    )


def _clarify(raw_query: str, deep_think: bool = False) -> dict | None:
    """意图澄清：LLM 识别缺口；未配置/失败返回 None（直接搜索）。"""
    if not llm_client.is_configured():
        return None
    prompt = prompt_loader.render("search_clarify", raw_query=raw_query)
    try:
        result = llm_client.chat(
            [{"role": "user", "content": prompt}], json_mode=True, thinking=deep_think
        )
        data = llm_client._loads_loose(result["content"])
        return {
            "need_clarify": bool(data.get("need_clarify")),
            "summary": str(data.get("summary") or ""),
            # v3 模板：追问上限 3→5（前端按 questions 动态渲染，无需同步截断）
            "questions": [str(q) for q in (data.get("questions") or [])][:5],
            "missing_aspects": [str(m) for m in (data.get("missing_aspects") or [])],
        }
    except Exception as exc:
        logger.info("澄清失败直接搜索：%s", exc)
        return None


def _gen_directions(raw_query: str, hints: str) -> list[dict]:
    """生成多方向关键词组。

    LLM 可用：search_keywords 模板；不可用：直接用原句+拆词规则兜底（保证可搜）。
    """
    if llm_client.is_configured():
        prompt = prompt_loader.render(
            "search_keywords", raw_query=raw_query, clarified_hints=hints or "（无）"
        )
        try:
            data = llm_client.chat_json([{"role": "user", "content": prompt}])
            directions = data.get("directions") or []
            cleaned = [
                {"direction": str(d.get("direction") or "方向")[:10],
                 "keywords": str(d.get("keywords") or raw_query)}
                for d in directions if isinstance(d, dict)
            ]
            if cleaned:
                return cleaned[:5]
        except Exception as exc:
            logger.info("关键词生成失败用规则兜底：%s", exc)
    # 规则兜底：原句 + 核心词（拆空格/引号）
    base = [{"direction": "综合", "keywords": raw_query}]
    if hints:
        base.append({"direction": "补充条件", "keywords": f"{raw_query} {hints}"})
    return base


def _browser_client():
    """构造浏览器版搜索客户端（HTTP 被 Argus 风控时降级）；不可用返回 None。"""
    from app.config import Config

    if Config.MOCK:
        return None
    try:
        from app.adapters.douyin.browser_client import BrowserDouyinClient
        from app.models import DouyinAccount
        from app.services import crypto_service

        acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
        cookie = crypto_service.try_decrypt(acc.cookie_cipher) or "" if acc else ""
        return BrowserDouyinClient(cookie=cookie, headless=True)
    except Exception as exc:
        logger.warning("浏览器搜索通道构造失败：%s", exc)
        return None


def _search_multi_direction(
    raw_query: str,
    session_id: str,
    clarify_hints: str,
    clarify_round: int,
    deep_think: bool = False,
    opts: dict | None = None,
) -> dict:
    """多平台视频搜索 + 联网增强 → 粗筛 → 精打 → 分组结果 + AI 综合答案。

    opts（v11 任务二，None 读设置默认）：
      video_limit — 视频结果总数上限 1-15
      web_limit   — 联网结果上限 0-10（0=关闭）
      platforms   — ["douyin","bilibili","youtube"] 子集
      source_mode — auto/manual（联网源选择）
    """
    o = _resolve_opts(opts)
    per_platform = max(o["video_limit"], 10)

    directions = _gen_directions(raw_query, clarify_hints)

    groups: list[dict] = []
    notices: list[str] = []
    browser_client = None  # 抖音 HTTP 被 Argus 403 时惰性降级（真浏览器过风控）
    try:
        # ---- 源零：本地两通道（1.4 + v1.6.3 两源拆分——零外网；「只勾本地」时唯一通道） ----
        # 本地知识库=向量+关键词混合检索（已入知识库内容）；本地身份证=字段关键词直查
        kw = (directions[0]["keywords"] if directions else raw_query)
        seen_local_ids: set[int] = set()
        if o["local_enabled"]:
            try:
                from app.services import rag_retriever

                hits = rag_retriever.hybrid_search(kw, top_k=min(per_platform, 8))
                local_items = []
                for h in hits:
                    v = h.video
                    if v is None:
                        continue
                    # P2 修（20261118）：正式模式演示内容不进结果——与身份证 LIKE/
                    # identity 两通道口径统一（此前 hybrid 通道无过滤致演示泄漏）
                    from app.services import mode_service

                    if not mode_service.want_include_demo() and mode_service.is_demo_record(v):
                        continue
                    seen_local_ids.add(v.id)
                    local_items.append({
                        "aweme_id": v.aweme_id,
                        "platform": v.platform,
                        "title": v.title,
                        "author": v.author_nickname,
                        "brief": v.brief_desc[:120],
                        "video_url": v.video_url,
                        "is_demo": bool(getattr(v, "is_demo", False)),  # 全量审核 P2：演示徽标字段
                        "digg_count": v.digg_count,
                        "collect_count": v.collect_count,
                        "comment_count": v.comment_count,
                        "duration_ms": v.duration_ms,
                        "publish_time": v.publish_time.isoformat() if v.publish_time else None,
                        "total": round(min(h.score * 100, 100), 1),
                        "scores": {"intent": 0, "quality": 0, "fresh": 0, "completeness": 0},
                        "reason": "本地知识库命中（语义向量/关键词检索已入库内容）",
                        "missing_info": [],
                        "degraded": False,
                        "in_library": True,
                        "local_video_id": v.id,
                        "stale": h.stale,
                    })
                if local_items:
                    groups.append({"direction": "本地知识库 · 语义命中",
                                   "keywords": kw, "items": local_items})
            except Exception as exc:
                logger.warning("本地知识库搜索失败（其余源继续）：%s", exc)
        if o["card_enabled"]:
            try:
                import re as _re

                from app.models import VideoCard as _VC

                # brief_desc 是 Python property（非列）——LIKE 走底层列 title/desc_text/author；
                # AI 方向词组（「省冠 碰瓷大师」）整串 LIKE 匹配不到 → 按词拆开任一命中
                words = [w for w in _re.split(r"[\s,，、/|]+", kw or "") if len(w.strip()) >= 2]
                if not words:
                    words = [kw] if kw else []
                _likes = []
                for w in words[:5]:  # ≤5 词防条件爆炸
                    # 后端#1：LIKE 通配符转义（对齐 projects.py _like_kw 口径）——「100%通过」「PS_基础」不再误命中
                    # （raw string 消 SyntaxWarning："\%" 无效转义序列，Py3.12+ 将报错）
                    _w = w.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
                    _likes += [_VC.title.ilike(f"%{_w}%", escape="\\"), _VC.desc_text.ilike(f"%{_w}%", escape="\\"), _VC.author_nickname.ilike(f"%{_w}%", escape="\\")]
                cards = (
                    _VC.query.filter(
                        _VC.user_id == 1,
                        _VC.deleted_at.is_(None),
                        _VC.is_demo.isnot(True),
                        db.or_(*_likes),
                    )  # 审计修复：VideoCard 无 created_at 列（原写法必炸 AttributeError 被吞，
                       # 本地身份证源 100% 无结果）——按平台发布时间+id 倒序
                    .order_by(_VC.publish_time.desc(), _VC.id.desc())
                    .limit(min(per_platform, 8)).all()
                )
                card_items = []
                for v in cards:
                    if v.id in seen_local_ids:
                        continue  # 知识库通道已命中：不重复出卡
                    card_items.append({
                        "aweme_id": v.aweme_id,
                        "platform": v.platform,
                        "title": v.title,
                        "author": v.author_nickname,
                        "brief": v.brief_desc[:120],
                        "video_url": v.video_url,
                        "is_demo": bool(getattr(v, "is_demo", False)),  # 全量审核 P2：演示徽标字段
                        "digg_count": v.digg_count,
                        "collect_count": v.collect_count,
                        "comment_count": v.comment_count,
                        "duration_ms": v.duration_ms,
                        "publish_time": v.publish_time.isoformat() if v.publish_time else None,
                        "total": 60.0,
                        "scores": {"intent": 0, "quality": 0, "fresh": 0, "completeness": 0},
                        "reason": "本地身份证命中（标题/简介/作者关键词匹配）",
                        "missing_info": [],
                        "degraded": False,
                        "in_library": True,
                        "local_video_id": v.id,
                        "stale": False,
                    })
                # N16 身份证物理分库：向量+关键词双通道命中合并进本组（语义改写/
                # 口语化查询 LIKE 命中不了，identity_vec 补语义召回；去重已出卡条目）
                try:
                    from app.services.identity_retriever import identity_search

                    seen_aweme = {it["aweme_id"] for it in card_items}
                    for hit in identity_search(kw, top_k=min(per_platform, 8)):
                        v = _VC.query.get(hit["video_id"])
                        if v is None or v.id in seen_local_ids or v.aweme_id in seen_aweme:
                            continue
                        if v.is_demo:
                            continue
                        seen_aweme.add(v.aweme_id)
                        dist = hit.get("dist")
                        total = 75.0 if not hit.get("vec_hit") else (90.0 if (dist is not None and dist <= 0.3) else 80.0)
                        card_items.append({
                            "aweme_id": v.aweme_id, "platform": v.platform,
                            "title": v.title, "author": v.author_nickname,
                            "brief": v.brief_desc[:120], "video_url": v.video_url,
                            "is_demo": bool(getattr(v, "is_demo", False)),  # 全量审核 P2：演示徽标字段
                            "digg_count": v.digg_count, "collect_count": v.collect_count,
                            "comment_count": v.comment_count, "duration_ms": v.duration_ms,
                            "publish_time": v.publish_time.isoformat() if v.publish_time else None,
                            "total": total,
                            "scores": {"intent": 0, "quality": 0, "fresh": 0, "completeness": 0},
                            "reason": "本地身份证向量命中（语义检索·干净素材库）" if hit.get("vec_hit") else "本地身份证关键词命中（FTS）",
                            "missing_info": [], "degraded": False,
                            "in_library": True, "local_video_id": v.id, "stale": False,
                        })
                except Exception as exc:
                    logger.warning("身份证向量通道失败（LIKE 结果保留）：%s", exc)
                if card_items:
                    groups.append({"direction": "本地身份证 · 向量+关键词命中",
                                   "keywords": kw, "items": card_items})
            except Exception as exc:
                logger.warning("本地身份证搜索失败（其余源继续）：%s", exc)

        # ---- 平台一：抖音（保留多方向分组结构） ----
        if "douyin" in o["platforms"]:
            client = _client()
            for d in directions:
                keywords = d["keywords"]
                try:
                    import asyncio

                    raw_videos: list[RawVideo] = asyncio.run(client.search_posts(keywords, offset=0, count=max(per_platform, 15)))
                except Exception as exc:
                    logger.warning("方向「%s」HTTP 搜索失败：%s", d["direction"], exc)
                    raw_videos = []
                    if browser_client is None:
                        browser_client = _browser_client()
                    if browser_client is not None:
                        try:
                            raw_videos = asyncio.run(
                                browser_client.search_posts(keywords, offset=0, count=max(per_platform, 15))
                            )
                            logger.info("方向「%s」浏览器通道命中 %s 条", d["direction"], len(raw_videos))
                        except Exception as exc2:
                            logger.warning("方向「%s」浏览器通道也失败：%s", d["direction"], exc2)
                            raw_videos = []
                if raw_videos:
                    items = _score_to_items(raw_query, raw_videos, per_platform, deep_think, platform="douyin")
                    if items:
                        groups.append({"direction": d["direction"], "keywords": keywords, "items": items})
            if not groups and directions:
                notices.append("抖音站内搜索本轮无结果（可能风控/关键词过窄）——可稍后重试或查看联网补充")

        # ---- 平台二：B站（独立成组） ----
        if "bilibili" in o["platforms"]:
            kw = (directions[0]["keywords"] if directions else raw_query)
            try:
                import asyncio as _aio
                raws = _aio.run(_bili_client().search_posts(kw, count=per_platform))
                items = _score_to_items(raw_query, raws, per_platform, deep_think, platform="bilibili")
                if items:
                    dname = directions[0]["direction"] if directions else "综合"
                    groups.append({"direction": f"B站 · {dname}", "keywords": kw, "items": items})
                else:
                    notices.append("B站搜索未解析出有效结果")
            except Exception as exc:
                notices.append(f"B站搜索失败：{exc}")

        # ---- 平台三：YouTube（需代理；不可达给 VPN 提示） ----
        if "youtube" in o["platforms"]:
            kw = (directions[0]["keywords"] if directions else raw_query)
            try:
                import asyncio as _aio2
                raws = _aio2.run(_yt_client().search_posts(kw, count=per_platform))
                items = _score_to_items(raw_query, raws, per_platform, deep_think, platform="youtube")
                if items:
                    dname = directions[0]["direction"] if directions else "综合"
                    groups.append({"direction": f"YouTube · {dname}", "keywords": kw, "items": items})
                else:
                    notices.append("YouTube 搜索未解析出有效结果")
            except Exception as exc:
                msg = str(exc)
                if "无法访问 YouTube" in msg:
                    # 已是人类可读的 VPN 引导文案，原样透出
                    notices.append(f"YouTube 搜索失败：{msg}")
                else:
                    # 报告#10：yt-dlp 内部语法/英文技术细节不透出给用户
                    notices.append("YouTube 站内搜索暂不可用，本轮已自动跳过（可稍后重试或检查代理/网络）")
                    logger.warning("YouTube 搜索失败：%s", msg[:300])

        # ---- 视频总数上限（任务书 2.5：条数限制真实生效） ----
        groups = _truncate_groups(groups, o["video_limit"])

        # ---- 联网增强（网页 + GitHub；只展示不入库） ----
        web = {"pages": [], "repos": []}
        engines: list[str] = []
        if o["web_limit"] > 0 and settings_service.get("web_search_enabled", "0") == "1":
            gh_kw = directions[0]["keywords"] if directions else raw_query
            pages, repos, web_notes, used = _web_enhance(raw_query, o, gh_keywords=gh_kw)
            web = {"pages": pages, "repos": repos}
            notices.extend(web_notes)
            engines = used
        elif o["web_limit"] > 0:
            notices.append("联网搜索未开启——可在右上角 ⚙ 打开或到设置页启用")
    finally:
        if browser_client is not None:
            try:
                browser_client.close()
            except Exception:
                pass

    # ---- AI 综合答案（视频 + 网页 + GitHub 融合，带来源角标） ----
    answer = _synthesize(raw_query, groups, web)

    result = {
        "stage": "results",
        "session_id": session_id,
        "raw_query": raw_query,
        "clarify_round": clarify_round,
        "groups": groups,
        "answer": answer,
        "web": web,
        "notices": notices,
        "engines": engines,
        "opts": o,
        "degraded": all(i["degraded"] for g in groups for i in g["items"]) if groups else True,
    }
    _save_record(
        raw_query,
        session_id,
        clarify_round=clarify_round,
        keywords=[d["keywords"] for d in directions],
        # 报告#22：方向列恒空——落库时写入本轮实际生成的方向名
        direction="、".join(d["direction"] for d in directions) if directions else None,
        results=groups,
    )
    return result


def _resolve_opts(opts: dict | None) -> dict:
    """解析搜索参数：显式传入优先，否则读设置默认（v11 任务二 2.5）。"""
    def _int(key: str, default: int, lo: int, hi: int) -> int:
        try:
            v = int((opts or {}).get(key, settings_service.get(key, str(default)) or default))
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    def _platforms() -> list[str]:
        raw_given = (opts or {}).get("platforms")
        # 1.4：显式传空列表 = 不搜任何平台（「只勾本地知识库」场景，零外网）；
        # 未显式传入才读设置，设置也空 → 默认三平台
        raw = raw_given if raw_given is not None else settings_service.get(
            "search_platforms", "douyin,bilibili,youtube")
        valid = {"douyin", "bilibili", "youtube"}
        # v13 bug#30：API 可传 JSON 数组——str(list) 再 split 会带上引号括号，
        # 部分合法数组（["douyin","kuaishou"]）被误判为全非法；数组走原生遍历
        if isinstance(raw, (list, tuple)):
            given = [str(x).strip() for x in raw if str(x).strip()]
        else:
            given = [x.strip() for x in str(raw).split(",") if x.strip()]
        # 显式传入且全部非法 → 报错（深测 P2：静默回退 douyin 掩盖调用错误）；
        # 含部分合法值 → 只保留合法的（容错）；来自设置的空值 → 默认三平台
        if given and not (set(given) & valid):
            raise ValueError(f"平台范围只能是 douyin/bilibili/youtube 的组合，收到：{raw}")
        plats = [x for x in given if x in valid]
        # 1.4：空=不搜平台（「只勾本地/只联网」组合）；初装默认三平台由 get 的 default 兜底
        return plats

    mode = str((opts or {}).get("source_mode") or settings_service.get("search_source_mode", "auto") or "auto")
    gh = (opts or {}).get("github_enabled")
    if gh is None:  # 未显式传入 → 读设置默认（v12 bug#27：⚙ 开关必须即时生效，不等持久化）
        gh = settings_service.get("search_github_enabled", "1") == "1"
    local = (opts or {}).get("local_enabled")
    if local is None:
        local = settings_service.get("search_local_enabled", "1") == "1"
    card = (opts or {}).get("card_enabled")
    if card is None:
        card = settings_service.get("search_card_enabled", "1") == "1"
    return {
        "video_limit": _int("search_video_limit", 15, 1, 15),
        "web_limit": _int("search_web_limit", 10, 0, 10),
        "platforms": _platforms(),
        "source_mode": mode if mode in ("auto", "manual") else "auto",
        "github_enabled": bool(gh),
        "local_enabled": bool(local),  # 1.4：本地知识库源开关（向量+关键词混合检索）
        "card_enabled": bool(card),    # v1.6.3：本地身份证源开关（字段关键词直查）
        # 审查#B1：本次请求的手动源临时勾选（None=未临时指定，走设置默认）——
        # 旧版此值在 API 层被静默丢弃，面板勾选必须点「应用」持久化才生效
        "search_manual_sources": (opts or {}).get("search_manual_sources"),
    }


def _score_to_items(raw_query: str, raw_videos: list[RawVideo], top_n: int,
                    deep_think: bool, platform: str = "douyin") -> list[dict]:
    """粗筛→精打→合成 items（原 _search_multi_direction 内逻辑提取，v11 复用于三平台）。"""
    scored_rules = [(v, score_service.rule_score(v)) for v in raw_videos]
    scored_rules.sort(key=lambda x: x[1]["quality"] + x[1]["fresh"], reverse=True)
    pool = [v for v, _ in scored_rules[:top_n]]
    llm_rows = score_service.llm_score(raw_query, pool, deep_think=deep_think)
    local_map = _local_video_map([v.aweme_id for v in pool])

    items = []
    for v, rule in scored_rules[:top_n]:
        row = score_service.final_score(v, rule, llm_rows.get(v.aweme_id))
        local = local_map.get(v.aweme_id)
        items.append(
            {
                "aweme_id": v.aweme_id,
                "platform": platform,
                "title": v.title,
                "author": v.author_nickname,
                "brief": row["brief"],
                "video_url": v.video_url,
                "is_demo": bool(getattr(v, "is_demo", False)),  # 全量审核 P2：演示徽标字段
                "digg_count": v.digg_count,
                "collect_count": v.collect_count,
                "comment_count": v.comment_count,
                "duration_ms": v.duration_ms,
                "publish_time": v.publish_time.isoformat() if v.publish_time else None,
                "total": row["total"],
                "scores": {
                    "intent": row["intent"],
                    "quality": row["quality"],
                    "fresh": row["fresh"],
                    "completeness": row["completeness"],
                },
                "reason": row["reason"],
                "missing_info": row["missing_info"],
                "degraded": row["degraded"],
                "in_library": local is not None,
                "local_video_id": local,
            }
        )
    items.sort(key=lambda x: x["total"], reverse=True)
    return items


def _truncate_groups(groups: list[dict], video_limit: int) -> list[dict]:
    """全局截断视频条数（按 total 降序收录到上限，再回到各组）。"""
    ranked = sorted(
        ((g_idx, i_idx, it) for g_idx, g in enumerate(groups) for i_idx, it in enumerate(g["items"])),
        key=lambda t: t[2]["total"], reverse=True,
    )
    keep = {(g, i) for g, i, _ in ranked[:video_limit]}
    out = []
    for g_idx, g in enumerate(groups):
        items = [it for i_idx, it in enumerate(g["items"]) if (g_idx, i_idx) in keep]
        if items:
            out.append({**g, "items": items})
    return out


def _bili_client():
    """B站搜索客户端（读设置里的 SESSDATA，可空=匿名尝试）。"""
    from app.adapters.bilibili.client import BilibiliClient

    return BilibiliClient(cookie=settings_service.get("bili_cookie", ""))


def _yt_client():
    from app.adapters.youtube.client import YoutubeClient

    return YoutubeClient()


def _web_enhance(raw_query: str, o: dict, gh_keywords: str = "") -> tuple[list[dict], list[dict], list[str], list[str]]:
    """联网增强：网页（降级链）+ GitHub 项目（独立通道）。

    返回 (pages, repos, notes, engines_used)；网页与 repo 合计受 web_limit 约束
    （网页优先占额，GitHub 至多 5 条）。
    """
    from app.adapters.websearch import registry

    manual = None
    if o["source_mode"] == "manual":
        # 审查#B1：本次请求临时勾选优先，未指定才走设置默认（旧版只读设置）
        raw = o.get("search_manual_sources")
        if raw is None:
            raw = settings_service.get("search_manual_sources", "")
        manual = [x.strip() for x in str(raw).split(",") if x.strip()]

    pages: list = []
    repos: list = []
    notes: list[str] = []
    engines: list[str] = []

    # 深测修正（v11）：网页恒优先占额——技术类 GitHub 只占一半，避免「AI 新闻」
    # 类查询把全部配额挤给 GitHub（网页 0 条，结果荒谬）。
    # v12：GitHub 独立开关（search_github_enabled，默认开）——关=完全不搜省 token；
    # 开=至多 8 条（GitHub Search 按 star 排序天然高分），仍不超过联网总额一半
    gh_on = o.get("github_enabled", True)
    technical = gh_on and raw_query_looks_technical(raw_query)
    # 复审修（🟡）：旧 max(2,...) 在 web_limit∈{1,2,3} 时 repo 配额反超（web=2 网页 0 条
    # 「网页恒优先」被反转；web=1 时 repo>总配额）——repo 严格少于网页且不超总额一半
    repo_quota = (min(8, o["web_limit"] // 2) if o["web_limit"] >= 2 else 0) if technical else 0
    web_quota = o["web_limit"] - repo_quota

    if web_quota > 0:
        results, used, web_notes = registry.search_web(
            raw_query, web_quota, source_mode=o["source_mode"], manual_sources=manual
        )
        pages = [r.to_dict() for r in results]
        notes.extend(web_notes)
        engines.extend(used)
    if repo_quota > 0:
        # GitHub 对中文长句匹配差：优先用 LLM 生成的方向关键词（通常含英文专名）
        gh_query = (gh_keywords or raw_query).strip() or raw_query
        repo_results, gh_notes = registry.search_github(gh_query, repo_quota)
        repos = [r.to_dict() for r in repo_results]
        notes.extend(gh_notes)
        if repos:
            engines.append("github")
    return pages, repos, notes, engines


def raw_query_looks_technical(q: str) -> bool:
    """启发式：需求含技术词时给 GitHub 分配配额（开源项目区）。"""
    tech_words = ("开源", "项目", "工具", "库", "框架", "代码", "github", "agent",
                  "AI", "模型", "部署", "python", "js", "自动化", "脚本")
    ql = (q or "").lower()
    return any(w.lower() in ql for w in tech_words)


def _synthesize(raw_query: str, groups: list[dict], web: dict) -> str:
    """AI 综合答案：本地视频 + 网页 + GitHub 融合，带 [V1]/[W1]/[G1] 角标。

    未配置 LLM 或素材全空时返回空串（前端隐藏答案卡并注明）。
    """
    if not llm_client.is_configured():
        return ""
    videos = [(g, it) for g in groups for it in g["items"]][:8]
    pages = (web.get("pages") or [])[:6]
    repos = (web.get("repos") or [])[:4]
    if not videos and not pages and not repos:
        return ""

    v_lines = [f"[V{i+1}] 《{it['title'][:40]}》（{it.get('platform')}）｜{(it.get('brief') or '')[:80]}"
               for i, (_, it) in enumerate(videos)]
    w_lines = [f"[W{i+1}] {p['title'][:50]}｜{(p.get('summary') or '')[:100]}｜{p['url']}"
               for i, p in enumerate(pages)]
    g_lines = [f"[G{i+1}] {r['title']}（⭐{r.get('stars')}，{(r.get('language') or '')}）｜{(r.get('summary') or '')[:80]}"
               for i, r in enumerate(repos)]
    prompt = prompt_loader.render(
        "search_synthesize", raw_query=raw_query,
        videos=chr(10).join(v_lines) or "（无）",
        web_pages=chr(10).join(w_lines) or "（无）",
        repos=chr(10).join(g_lines) or "（无）",
    )
    try:
        result = llm_client.chat([{"role": "user", "content": prompt}])
        return (result.get("content") or "").strip()
    except Exception as exc:
        logger.warning("综合答案生成失败（不影响结果展示）：%s", exc)
        return ""


def _local_video_map(aweme_ids: list[str]) -> dict[str, int]:
    """批量查本地已入库视频（已入库标注）。"""
    if not aweme_ids:
        return {}
    rows = VideoCard.query.filter(VideoCard.aweme_id.in_(aweme_ids)).with_entities(
        VideoCard.aweme_id, VideoCard.id
    ).all()
    return {aw: vid for aw, vid in rows}


def _top_n() -> int:
    try:
        return min(50, max(5, int(settings_service.get("search_top_n", "25") or 25)))
    except ValueError:
        return 25


def _client():
    """构造抖音客户端（mock/真实）。"""
    from app.config import Config
    from app.adapters.douyin.client import DouyinClient
    from app.models import DouyinAccount
    from app.services import crypto_service

    if Config.MOCK:
        return DouyinClient(mock=True)
    acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
    if acc is None:
        raise RuntimeError("尚未配置抖音登录态，请先在设置中添加（功能2 搜索需要登录态）")
    return DouyinClient(cookie=crypto_service.try_decrypt(acc.cookie_cipher) or "")


def _save_record(raw_query, session_id, clarify_round, keywords, direction, results) -> None:
    """搜索记录落库（search_record 留痕）。"""
    # L5 兜底：方向为空/None 时记录为「多方向」——防方向列偶发空白（F18 回归不彻底）
    direction = (direction or "").strip() or "多方向"
    try:
        record = SearchRecord(
            user_id=current_uid(),
            raw_query=raw_query,
            clarify_round=clarify_round,
            keywords_json=json.dumps(keywords, ensure_ascii=False),
            direction=direction,
            results_json=json.dumps(results, ensure_ascii=False)[:20000],
            session_id=session_id,
        )
        db.session.add(record)
        db.session.commit()
    except Exception:
        logger.exception("搜索记录落库失败")
        db.session.rollback()


def get_session(session_id: str) -> dict | None:
    """读取搜索会话（最新一条记录快照）。"""
    record = (
        SearchRecord.query.filter_by(session_id=session_id)
        .order_by(SearchRecord.id.desc())
        .first()
    )
    if record is None:
        return None
    try:
        groups = json.loads(record.results_json or "[]")
    except json.JSONDecodeError:
        groups = []
    return {
        "session_id": session_id,
        "raw_query": record.raw_query,
        "clarify_round": record.clarify_round,
        "groups": groups,
    }


def list_records() -> list[dict]:
    """搜索记录列表（前端历史）。"""
    records = (
        SearchRecord.query.filter_by(user_id=1).order_by(SearchRecord.id.desc()).limit(50).all()
    )
    return [r.to_dict() for r in records]


def import_video(aweme_id: str, project_id: int | None, folder_id: int | None) -> dict:
    """一键入库（AC-6-5/6-7：已在库不重复建档）。"""
    import asyncio

    from app.models import Project
    from app.services import ai_enrich, video_service

    existing = VideoCard.query.filter_by(platform="douyin", aweme_id=aweme_id).first()
    if existing:
        # 已在库：提示位置，支持补标签/调分类（不重复建档）
        project = db.session.get(Project, existing.project_id) if existing.project_id else None
        return {
            "created": False,
            "video": existing.to_dict(),
            "message": f"已在 {project.name if project else '未归属项目'}/"
                       f"{existing.folder.path if existing.folder else '未分类'}，可补充标签或调整分类",
        }

    # 从搜索快照或 detail 取原始数据
    client = _client()
    import asyncio as _a

    try:
        raw = _a.run(client.get_video_detail(aweme_id))
    except Exception as exc:
        raise RuntimeError(f"入库失败（无法获取视频详情）：{exc}") from exc
    if raw is None:
        raise RuntimeError("视频不存在或已删除")

    project = db.session.get(Project, project_id) if project_id else None
    if project is None:
        project = Project.query.filter_by(user_id=1, mode="search_import", name="搜索入库").first()
        if project is None:
            project = Project(user_id=1, name="搜索入库", mode="search_import")
            db.session.add(project)
            db.session.flush()
            # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用）
            from app.services import folder_service

            folder_service.ensure_project_folder(project.name)

    res = video_service.upsert_from_raw(
        raw, 1, project, collects_name="", collects_id="", ai_level="enriched"
    )
    video = VideoCard.query.filter_by(platform="douyin", aweme_id=aweme_id).first()
    if video and folder_id:
        # 全量审核 P2（20261120）：校验目标分类存在且未删（防悬挂 folder_id 变孤儿）
        from app.models import Folder
        fid = int(folder_id)
        target_folder = db.session.get(Folder, fid)
        if target_folder is not None and not target_folder.is_deleted:
            video.folder_id = fid
            video.folder_status = "confirmed"
            db.session.commit()
    if video:
        try:
            ai_enrich.enrich_video(video.id)
        except Exception:
            pass  # AI 失败不阻断入库
    return {"created": res["created"], "kb_upgraded": res.get("kb_upgraded", False),
            "video": video.to_dict() if video else None, "message": "入库成功"}
