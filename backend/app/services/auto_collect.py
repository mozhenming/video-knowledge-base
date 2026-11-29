# -*- coding: utf-8 -*-
"""收藏夹定时增量采集（2.7；v1.5 1.7 per-target 语义）。

每小时被 scheduler tick 一次 → 对 collect_auto_targets 里每个收藏夹独立判断
到点（距上次成功 ≥ collect_auto_hours）→ 拉第一页并 upsert（幂等）。
per-target：一个目标失败不影响其余；失败目标不更新自己的 last，下个 tick 自动重试；
只有成功才更新。状态存 collect_auto_last（逗号分隔 media_id=ISO；兼容旧单值 ISO）。
"""
from __future__ import annotations

import logging
from datetime import datetime

logger = logging.getLogger(__name__)


def _parse_last_map(raw: str) -> dict:
    """解析 per-target last：'a=2026-01-01T00:00:00,b=...' → {a: datetime}。"""
    out: dict = {}
    for seg in (raw or "").split(","):
        if "=" not in seg:
            continue
        mid, _, iso = seg.partition("=")
        try:
            out[mid.strip()] = datetime.fromisoformat(iso.strip())
        except ValueError:
            continue
    return out


def _dump_last_map(m: dict) -> str:
    return ",".join(f"{k}={v.isoformat(timespec='seconds')}" for k, v in m.items())


def tick() -> None:
    """到点检查 + 执行增量（无配置/未到点直接返回）。"""
    from app.services import settings_service

    if settings_service.get("collect_auto_enabled", "0") != "1":
        return
    try:
        interval_h = max(1, int(settings_service.get("collect_auto_hours", "24") or 24))
    except (TypeError, ValueError):
        interval_h = 24
    targets = [t.strip() for t in (settings_service.get("collect_auto_targets", "") or "").split(",")
               if t.strip()]
    if not targets:
        return
    last_map = _parse_last_map(settings_service.get("collect_auto_last", "") or "")

    now = datetime.now()
    logger.info("定时增量采集 tick：%d 个收藏夹", len(targets))
    ok_count = 0
    for media_id in targets:
        last = last_map.get(media_id)
        if last and (now - last).total_seconds() < interval_h * 3600:
            continue  # 该目标未到点（per-target 判定）
        try:
            _incremental_one(media_id)
            ok_count += 1
            last_map[media_id] = now  # 只有成功才更新该目标的 last
        except Exception as exc:
            logger.warning("收藏夹 %s 增量失败（继续其余，下个 tick 重试）：%s",
                           media_id, str(exc)[:120])
    if ok_count:
        settings_service.save({"collect_auto_last": _dump_last_map(last_map)})
    logger.info("定时增量采集完成：%d/%d 成功", ok_count, len(targets))


def _incremental_one(media_id: str) -> None:
    """单个收藏夹增量：拉第一页 15 条走批量导入（upsert 幂等）。"""
    from app.api.imports import _import_bili_fav

    source = {"type": "bili_fav", "media_id": media_id, "name": f"增量_{media_id}"}
    result = _import_bili_fav(source, ai_level="basic", fetch_ts=True,
                              limit=15, offset=0, payload={"project_name": "定时增量采集"})
    logger.info("收藏夹 %s 增量结果：%s", media_id, {k: result.get(k)
                                                for k in ("imported", "updated", "failed")
                                                if isinstance(result, dict)})
