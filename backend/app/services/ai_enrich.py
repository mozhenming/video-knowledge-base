# -*- coding: utf-8 -*-
"""
AI 增强服务（身份证生成的 LLM 环节）

职责：调 LLM 生成关键词/摘要/分类建议（video_enrich 模板输出契约），
     并按 aweme_id 缓存结果（PRD 8 成本：重复内容不重复计费）。
降级：未配置 LLM → LLMNotConfiguredError 由调用方引导；分类建议走规则兜底
     （标题关键词匹配分类名），保证无 LLM 也有建议可用（默认待确认）。
"""
from __future__ import annotations

import hashlib
import json
import logging

from app.extensions import db
from app.models import VideoCard
from app.prompts import prompt_loader
from app.services import folder_service, llm_client

logger = logging.getLogger(__name__)

CACHE_KIND = "enrich"
PROMPT_VERSION = "1"  # 模板版本参与缓存键，改模板自动失效旧缓存


def _refresh_md_mirror(video_id: int) -> None:
    """AI 字段更新后重写 .md 镜像（建议 4B；异步容错，失败不影响增强主流程）。"""
    try:
        from app.services import library_export

        library_export.schedule_export(video_id)
    except Exception:  # 钩子失败绝不影响增强（check_exceptions 可观测）
        logger.warning("Markdown 镜像导出调度失败（不影响增强）：%s", video_id, exc_info=True)


def _cache_key(video: VideoCard) -> str:
    """缓存键：sha1(model + prompt_ver + aweme_id + kind)（PRD：按 aweme_id 缓存）。"""
    model = llm_client._config()[2]
    raw = f"{model}|{PROMPT_VERSION}|{video.aweme_id}|{CACHE_KIND}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _get_cache(video: VideoCard) -> dict | None:
    """读取 ai_extra 中的缓存。"""
    extra = video.extra_dict
    return extra.get("ai_cache", {}).get(_cache_key(video))


def _put_cache(video: VideoCard, result: dict) -> None:
    """写入缓存（保留最近 10 条防膨胀）。"""
    extra = video.extra_dict
    cache = extra.setdefault("ai_cache", {})
    cache[_cache_key(video)] = result
    if len(cache) > 10:
        for k in list(cache.keys())[: len(cache) - 10]:
            cache.pop(k)
    video.ai_extra = json.dumps(extra, ensure_ascii=False)


def enrich_video(video_id: int, force: bool = False) -> dict:
    """对单个视频执行 AI 增强（缓存优先）。

    参数：video_id
          force — 忽略缓存强制重生成
    返回：{"keywords": [...], "summary": str, "folder_path": str, "folder_reason": str, "tags": [...]}
    异常：LLMNotConfiguredError — 未配置且无缓存
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        raise LookupError("视频不存在")

    cached = _get_cache(video)
    if cached and not force:
        _apply(video, cached)
        # 复审修（🟡）：缓存路径补收尾（对齐主路径）——旧版不 commit（批量场景修改滞留
        # session 随后续 commit 顺带落库或末条丢失）且不刷 md 镜像/identity 向量
        db.session.commit()
        _refresh_md_mirror(video_id)
        try:
            from app.services.identity_retriever import index_identity

            index_identity(video)
            db.session.commit()
        except Exception:
            logger.warning("身份证向量索引失败（降级继续）id=%s", video_id, exc_info=True)
        return cached

    # 未配置 LLM：规则兜底（不抛错，保证无 Key 可用——PRD 离线降级）
    if not llm_client.is_configured():
        result = _rule_fallback(video)
        _apply(video, result)
        video.enrich_status = "none"  # 规则结果不算 AI 增强（不计费不装作 AI）
        db.session.commit()
        _refresh_md_mirror(video_id)  # 摘要/关键词更新 → 重写 .md 镜像
        return result

    # v1.8.0 三合一（审计①修复）：transcript=带时间轴的转写全文喂入——此前只喂官方
    # 总结，prompt 里的字幕处理指引是死代码；comments 作辅助信号一并喂入
    def _transcript_var() -> str:
        segs = video.subtitle_segments_list or []
        if segs:
            lines = []
            for s in segs:
                txt = (s.get("text") or "").strip()
                if not txt:
                    continue
                ms = s.get("start_ms") or 0
                lines.append(f"[{ms // 60000:02d}:{(ms % 60000) // 1000:02d}] {txt}")
            text = "\n".join(lines)
        else:
            text = (video.subtitle_text or "").strip()
        return text[:12000]  # 防超长截断（转写 2 万字上限的 60%，保 prompt 可控）

    def _comments_var() -> str:
        try:
            items = video.comments_list or []
        except Exception:
            items = []
        lines = [f"- {str(c.get('content') or '')[:80]}" for c in items[:5]
                 if isinstance(c, dict) and c.get("content")]
        return "\n".join(lines)[:600]

    prompt = prompt_loader.render(
        "video_enrich",
        title=video.title or "",
        desc=video.desc_text or "",
        platform_ai_summary=video.platform_ai_summary or "",
        transcript=_transcript_var(),
        comments=_comments_var(),
        folder_paths="、".join(folder_service.flat_paths()),
    )
    try:
        data = llm_client.chat_json([{"role": "user", "content": prompt}])
        result = {
            "keywords": [str(k) for k in (data.get("keywords") or [])][:15],
            # v3 模板：summary 为"首行概述+分点知识点"结构化形态，长视频可达千字——
            # 原 [:300] 截断会砍掉分点知识点（它们之后直接进知识库被检索），仅留防膨胀上限
            "summary": str(data.get("summary") or "")[:3000],  # v5 结构化总结更长（时间轴章节+金句）
            "folder_path": str(data.get("folder_path") or ""),
            "folder_reason": str(data.get("folder_reason") or ""),
            "tags": [str(t) for t in (data.get("tags") or [])][:5],
        }
        _apply(video, result)
        _put_cache(video, result)
        video.enrich_status = "done"
        db.session.commit()
        _refresh_md_mirror(video_id)  # 摘要/关键词更新 → 重写 .md 镜像
        # N16 身份证物理分库：AI 总结产出后同步重建 identity 向量（干净素材升级）
        try:
            from app.services.identity_retriever import index_identity

            index_identity(video)
            db.session.commit()
        except Exception:
            logger.warning("身份证向量索引失败（降级继续）id=%s", video_id, exc_info=True)
        return result
    except Exception as exc:
        logger.warning("AI 增强失败 video=%s：%s", video.aweme_id, exc)
        video.enrich_status = "failed"
        db.session.commit()
        raise


def _apply(video: VideoCard, result: dict) -> None:
    """把增强结果写入身份证字段（AI 建议默认待确认，AC-5.5-2）。"""
    if result.get("keywords"):
        video.ai_keywords = json.dumps(result["keywords"], ensure_ascii=False)
    if result.get("summary"):
        video.ai_summary = result["summary"]
    # 分类建议（只建议不直接归属，等用户确认）
    if result.get("folder_path"):
        suggest = folder_service.find_by_path(result["folder_path"])
        if suggest:
            video.folder_suggest_id = suggest.id
            video.folder_suggest_reason = result.get("folder_reason", "")
            if not video.folder_id:
                video.folder_status = "pending"
    # tags 落库（不覆盖已有用户标签：追加去重）
    if result.get("tags"):
        from app.models import VideoTag

        existing = {t.tag for t in video.tags}
        for tag in result["tags"]:
            if tag not in existing:
                video.tags.append(VideoTag(tag=tag))


def _rule_fallback(video: VideoCard) -> dict:
    """规则兜底：从标题提取关键词、截取摘要、按分类名匹配建议（无 LLM 场景）。

    R4.2 b2 一级目录保护：规则只做「归属选择」（从既有分类里匹配），
    绝不建议修改一级目录（改名/移动/删除）——与 video_enrich 提示词约束同口径。
    """
    import re

    title = video.title or video.desc_text or ""
    # 关键词：提取英文词与中文 2-6 字片段（简单启发式）
    keywords = list(dict.fromkeys(re.findall(r"[A-Za-z][A-Za-z0-9+.]{1,15}|[一-鿿]{2,6}", title)))[:12]
    summary = (video.desc_text or title)[:180]
    # 分类建议：标题包含分类叶子名则建议该分类
    folder_path, reason = "", ""
    for folder in Folder_all():
        leaf = folder.path.split("/")[-1]
        if leaf and leaf in title:
            folder_path, reason = folder.path, f"标题包含「{leaf}」（规则匹配）"
            break
    return {
        "keywords": keywords,
        "summary": summary,
        "folder_path": folder_path,
        "folder_reason": reason,
        "tags": keywords[:3],
    }


def Folder_all():
    """取当前视图树的全部有效分类（内部辅助；v5 bug1 按 demo/real 分树）。"""
    from app.models import Folder
    from app.services import folder_service

    return Folder.query.filter_by(
        user_id=1, is_deleted=0, view_scope=folder_service.current_scope()
    ).all()


def enrich_pending_batch(limit: int = 20) -> int:
    """批量处理待增强视频（采集完成后由任务线程调用；逐条失败跳过不阻断）。

    20261126：LLM 确定性错误（欠费 402/鉴权 401/权限 403）→ 中止本轮——
    Key 不可用时逐条各耗 ~10s 重试纯浪费（单轮 200 条≈33 分钟），首条即停。
    """
    pending = (
        VideoCard.query.filter_by(enrich_status="pending")
        .order_by(VideoCard.id)
        .limit(limit)
        .all()
    )
    done = 0
    for video in pending:
        try:
            enrich_video(video.id)
            done += 1
        except llm_client._DeterministicLLMError as exc:
            logger.warning(
                "批量增强中止（LLM 确定性错误，Key 不可用本轮跳过）：%s", exc)
            break
        except Exception:
            logger.warning("批量增强跳过 video=%s", video.aweme_id)
            continue
    return done


def chapters_for(video_id: int, force: bool = False) -> dict:
    """2.5 内容深挖：ASR 全文 → 章节大纲 + 金句，存 ai_extra.chapters/quotes。

    独立按需调用（不并入 enrich_video——长文 token 花在刀刃上，详情页按钮触发）。
    返回 {"chapters": [...], "quotes": [...]}；无转写/无 LLM 抛 ValueError（明确提示）。
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        raise LookupError("视频不存在")
    extra = video.extra_dict
    if extra.get("chapters") and not force:
        return {"chapters": extra["chapters"], "quotes": extra.get("quotes", [])}
    text = (video.subtitle_text or "").strip()
    if len(text) < 100:
        raise ValueError("转写文本太短（不足 100 字），无需章节化——可先补齐字幕")
    if not llm_client.is_configured():
        raise ValueError("未配置大模型，无法生成章节大纲")
    prompt = prompt_loader.render(
        "ai_chapters", title=video.title or "", transcript=text[:12000])
    data = llm_client.chat_json([{"role": "user", "content": prompt}])
    chapters = data.get("chapters") or []
    quotes = [str(q) for q in (data.get("quotes") or [])][:3]
    # 校验字段形态（防模型输出漂移）
    clean = []
    for c in chapters[:10]:
        try:
            clean.append({
                "percent": max(0, min(100, int(c.get("percent", 0)))),
                "title": str(c.get("title") or "")[:30],
                "summary": str(c.get("summary") or "")[:80],
            })
        except (TypeError, ValueError):
            continue
    if not clean:
        raise ValueError("模型未产出有效章节，请重试")
    extra["chapters"] = clean
    extra["quotes"] = quotes
    video.ai_extra = json.dumps(extra, ensure_ascii=False)
    db.session.commit()
    _refresh_md_mirror(video_id)  # 章节更新 → 重写 .md 镜像
    return {"chapters": clean, "quotes": quotes}


def analysis_for(video_id: int, force: bool = False) -> str:
    """2.4 结构化解析（手机端「AI 解析」同格式，LLM 生成路径）。

    技术验证结论（2026-11）：移动端 AI 解析接口逆向不可行（独立签名体系、
    无开源先例、维护成本极高）——按计划 fallback 用 LLM 生成同格式解析，
    存 ai_extra.analysis。返回 Markdown 文本。
    """
    video = db.session.get(VideoCard, video_id)
    if video is None:
        raise LookupError("视频不存在")
    extra = video.extra_dict
    if extra.get("analysis") and not force:
        return str(extra["analysis"])
    text = "\n\n".join(filter(None, [
        video.subtitle_text or "", video.desc_text or "",
        f"官方总结：{video.platform_ai_summary}" if video.platform_ai_summary else "",
    ])).strip()
    if len(text) < 50:
        raise ValueError("内容太短（无转写/文案），无法生成结构化解析")
    if not llm_client.is_configured():
        raise ValueError("未配置大模型，无法生成结构化解析")
    prompt = prompt_loader.render(
        "ai_analysis", title=video.title or "", transcript=text[:12000])
    result = llm_client.chat([{"role": "user", "content": prompt}])
    analysis = (result["content"] if isinstance(result, dict) else str(result)).strip()
    if not analysis:
        raise ValueError("模型未产出解析，请重试")
    extra["analysis"] = analysis
    video.ai_extra = json.dumps(extra, ensure_ascii=False)
    db.session.commit()
    return analysis
