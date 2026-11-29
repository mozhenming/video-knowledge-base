# -*- coding: utf-8 -*-
"""
两段式打分服务（功能2 核心）

职责：第一段规则粗筛（全部候选，零 LLM 成本）+ 第二段 LLM 精打（仅 Top N）。
四维权重（PRD 6.3，设置页可改、总和校验 100）：
  意图契合 40%（LLM）/ 内容质量 25%（统计）/ 时效 20%（发布时间）/ 完整度 15%
字段缺失降级：统计缺失的维度在打分理由中说明（AC-6-3）。
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime

from app.adapters.base import RawVideo
from app.prompts import prompt_loader
from app.services import llm_client, settings_service

logger = logging.getLogger(__name__)

FRESH_HALF_LIFE_DAYS = 180  # 时效半衰期：180 天前的内容时效分减半（技术类越新越可信）


def _weights() -> dict[str, float]:
    """读取四维权重（小数）。"""
    return {
        "intent": _num("score_weight_intent", 40) / 100,
        "quality": _num("score_weight_quality", 25) / 100,
        "fresh": _num("score_weight_fresh", 20) / 100,
        "completeness": _num("score_weight_completeness", 15) / 100,
    }


def _num(key: str, default: float) -> float:
    try:
        return float(settings_service.get(key, str(default)) or default)
    except ValueError:
        return default


def rule_score(video: RawVideo) -> dict:
    """第一段：规则粗筛分（不调 LLM）。

    返回：{"quality": 0-1, "fresh": 0-1, "completeness": 0-1, "missing": [...]}
    """
    missing = []
    # 质量：log1p 压缩的互动量加权 + 收藏点赞比（被收藏价值）
    digg = video.digg_count or 0
    collect = video.collect_count or 0
    comment = video.comment_count or 0
    if video.digg_count is None:
        missing.append("点赞数")
    if video.collect_count is None:
        missing.append("收藏数")
    quality_raw = math.log1p(digg) * 0.4 + math.log1p(collect) * 0.4 + math.log1p(comment) * 0.2
    # 收藏点赞比加分（>5% 说明被收藏价值高）
    if digg > 0:
        ratio = collect / digg
        quality_raw += min(ratio * 2, 0.5)
    quality = min(quality_raw / 12, 1.0)  # 归一到 0-1

    # 时效：指数衰减
    if video.publish_time:
        age = (datetime.now() - video.publish_time).days
        # P3 修（20261118）：半衰期数学对齐注释——180 天应恰为 0.5（曾 exp(-1)≈0.37）
        fresh = math.exp(-math.log(2) * age / FRESH_HALF_LIFE_DAYS)
    else:
        fresh = 0.5
        missing.append("发布时间")

    # 完整度：字段齐备度
    checks = [video.desc_text, video.cover_remote_url, video.duration_ms,
              video.digg_count is not None, video.author_nickname]
    completeness = sum(1 for c in checks if c) / len(checks)

    return {"quality": quality, "fresh": fresh, "completeness": completeness, "missing": missing}


def llm_score(raw_query: str, candidates: list[RawVideo], deep_think: bool = False) -> dict[str, dict]:
    """第二段：LLM 对 Top N 批量精打（意图契合 + 完整度复核 + 精简内容 + 理由）。

    参数：deep_think — 深度思考开关（用户建议5：搜索也可开深度思考）
    返回：{aweme_id: {"brief", "intent_score", "completeness_score", "reason", "missing_info"}}
    降级：无 LLM/失败 → 返回空 dict（调用方用规则分兜底，标注「精打降级」）。
    """
    if not llm_client.is_configured():
        return {}
    items = []
    for i, v in enumerate(candidates):
        items.append(
            {
                "id": v.aweme_id,
                "title": (v.title or "")[:80],
                "desc": (v.desc_text or "")[:200],
                "digg": v.digg_count,
                "collect": v.collect_count,
                "comment": v.comment_count,
                "duration_ms": v.duration_ms,
                "publish_time": v.publish_time.isoformat() if v.publish_time else None,
            }
        )
    prompt = prompt_loader.render(
        "search_score", raw_query=raw_query, candidates=json.dumps(items, ensure_ascii=False)
    )
    try:
        result = llm_client.chat(
            [
                {
                    "role": "system",
                    "content": "你是搜索结果评审员，只输出严格 JSON，不要输出任何多余文字。",
                },
                {"role": "user", "content": prompt},
            ],
            json_mode=True,
            thinking=deep_think,
        )
        data = llm_client._loads_loose(result["content"])
        rows = data if isinstance(data, list) else data.get("result") or []
        return {str(r.get("id")): r for r in rows if isinstance(r, dict) and r.get("id")}
    except Exception as exc:
        logger.warning("LLM 精打失败（降级规则分）：%s", exc)
        return {}


def final_score(video: RawVideo, rule: dict, llm_row: dict | None) -> dict:
    """合成最终分与理由（可解释）。

    返回：{"total": 0-100, "intent": int, "quality": int, "fresh": int, "completeness": int,
            "reason": str, "missing_info": str, "degraded": bool}
    """
    w = _weights()
    missing = list(rule.get("missing", []))
    if llm_row:
        intent = int(llm_row.get("intent_score") or 0)
        completeness_llm = int(llm_row.get("completeness_score") or rule["completeness"] * 100)
        reason = str(llm_row.get("reason") or "")
        brief = str(llm_row.get("brief") or "")
        missing_info = str(llm_row.get("missing_info") or "")
        degraded = False
    else:
        # 无 LLM 精打：意图契合用 50 中性分（明确降级标注）
        intent = 50
        completeness_llm = int(rule["completeness"] * 100)
        # P1-10（20261111）：降级原因分级显示（此前笼统「未配置模型或精打失败」误导排障——
        # LLM 已配却说未配置）
        from app.services import settings_service as _ss
        _llm_set = bool((_ss.get("llm_api_key", "") or "").strip())
        reason = ("精打评估失败（模型已配置，可能超时/限流），仅按统计与时效粗略排序"
                  if _llm_set else
                  "未配置大模型，仅按统计与时效粗略排序（设置→模型配置可开启精打）")
        brief = (video.desc_text or video.title or "")[:60]
        missing_info = "缺少大模型意图契合评估（精打降级）"
        degraded = True

    quality = int(rule["quality"] * 100)
    fresh = int(rule["fresh"] * 100)
    # B-30 修（20261125）：LLM 返回分值钳制 0-100——此前 intent/completeness_llm 无约束
    # 直进 total，LLM 返回异常值（>100/负）会致分数爆炸（逃逸分析静态审新发现）。
    intent = max(0, min(100, intent))
    completeness_llm = max(0, min(100, completeness_llm))
    total = (
        intent * w["intent"]
        + quality * w["quality"]
        + fresh * w["fresh"]
        + completeness_llm * w["completeness"]
    )
    if missing:
        missing_info = (missing_info + "；" if missing_info else "") + "缺少" + "、".join(missing)
    return {
        "total": round(total, 1),
        "intent": intent,
        "quality": quality,
        "fresh": fresh,
        "completeness": completeness_llm,
        "reason": reason,
        "missing_info": missing_info,
        "brief": brief,
        "degraded": degraded,
    }
