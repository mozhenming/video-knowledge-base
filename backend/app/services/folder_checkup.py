# -*- coding: utf-8 -*-
"""
分类体检服务（v4 条2：用户主动触发的 AI 分类合理性分析）

职责：组装知识库现状（分类树+视频归类+知识页摘要）→ LLM 结构化建议 →
     采纳建议（改分类/合并）。耗 token，所以只做手动触发+预警。
为什么独立成 service：体检是完整业务流（输入组装/预算估算/结果落地），
     不塞进 folder_service 保持职责单一。
"""
from __future__ import annotations

import json
import logging

from app.models import Folder, VideoCard, WikiPage
from app.prompts import prompt_loader
from app.services import llm_client
from app.utils.result import LLMNotConfiguredError

logger = logging.getLogger(__name__)


def build_input(max_videos: int = 200) -> dict:
    """组装体检输入（分类树/视频归类行/知识页摘要）。"""
    from app.services import folder_service

    # 体检输入限定当前视图树（v5 bug1：demo/real 两棵树互不可见）
    folders = Folder.query.filter_by(
        user_id=1, is_deleted=0, view_scope=folder_service.current_scope()
    ).all()
    tree = "\n".join(f.path for f in folders)

    videos = (
        VideoCard.query.filter_by(user_id=1, deleted_at=None)
        .filter(VideoCard.is_demo.isnot(True))  # P3 修（20261119）：演示不进体检输入
        .order_by(VideoCard.id)
        .limit(max_videos)
        .all()
    )
    folder_map = {f.id: f.path for f in folders}
    lines = []
    for v in videos:
        path = folder_map.get(v.folder_id, "未分类")
        lines.append(f"{v.id} | {(v.title or '')[:40]} | {path}")
    video_lines = "\n".join(lines) or "（暂无视频）"

    digests = []
    for wiki in WikiPage.query.filter_by(user_id=1).limit(20).all():
        digests.append(f"- {folder_map.get(wiki.folder_id, '?')}：{(wiki.content_md or '')[:150]}")
    wiki_digest = "\n".join(digests) or "（暂无知识页）"

    return {"tree": tree, "video_lines": video_lines, "wiki_digest": wiki_digest}


def estimate_tokens(inputs: dict) -> int:
    """粗估体检消耗 token（中文近似 len//2；宁可高估——只做预警不承诺精确）。"""
    total_chars = sum(len(v or "") for v in inputs.values())
    return max(200, total_chars // 2)


def run_checkup() -> dict:
    """执行分类体检，返回结构化建议。

    异常：LLMNotConfiguredError — 未配置模型（前端置灰引导）
    """
    if not llm_client.is_configured():
        raise LLMNotConfiguredError("分类体检需要大模型，请先在设置中配置")
    inputs = build_input()
    prompt = prompt_loader.render(
        "folder_checkup",
        tree=inputs["tree"],
        video_lines=inputs["video_lines"],
        wiki_digest=inputs["wiki_digest"],
    )
    result = llm_client.chat(
        [{"role": "user", "content": prompt}],
        json_mode=True,
        max_tokens=8192,  # 评测轮：体检 JSON 输出可达 4K token，4096 默认偶发截断致解析失败
    )
    try:
        data = llm_client._loads_loose(result["content"])
    except ValueError as exc:
        raise RuntimeError(f"体检结果解析失败（模型输出不符合契约）：{exc}") from exc

    # v6 BUG-1 保险之一：结构性过滤合并建议——目标=源自身或源的后代一律剔除。
    # 实测 AI 曾建议「把祖先合并到其后代」，执行时磁盘 move into itself 直接炸库。
    valid_merges, rejected = [], []
    for item in data.get("merge_suggestions") or []:
        src_path = str(item.get("from") or "")
        dst_path = str(item.get("to") or "")
        if (
            not src_path
            or not dst_path
            or dst_path == src_path
            or dst_path.startswith(src_path + "/")
        ):
            rejected.append(item)
            continue
        valid_merges.append(item)
    if rejected:
        logger.warning("体检剔除 %s 条非法合并建议（目标是源自身/后代）：%s",
                       len(rejected), [f"{i.get('from')}→{i.get('to')}" for i in rejected])

    # 结构容错：缺失字段补空数组
    return {
        "misclassified": data.get("misclassified") or [],
        "merge_suggestions": valid_merges,
        "rejected_merges": rejected,  # 透传给前端展示（为什么不采纳）
        "empty_folders": data.get("empty_folders") or [],
        "summary": data.get("summary") or "",
        "estimate_tokens": estimate_tokens(inputs),
    }


def apply_checkup(result: dict, apply_ids: list | None = None, apply_merges: bool = False) -> dict:
    """采纳体检建议。

    参数：result — run_checkup 返回的建议
          apply_ids — 要采纳的 video_id 列表（None=全部 misclassified）
          apply_merges — 是否执行合并建议
    返回：{"applied": n, "merged": m}
    """
    from app.services import embedding_service, folder_service, video_service

    applied = 0
    for item in result.get("misclassified") or []:
        vid = int(item.get("video_id") or 0)
        if apply_ids is not None and vid not in apply_ids:
            continue
        suggest_path = item.get("suggest_path") or ""
        target = folder_service.find_by_path(suggest_path)
        if target is None:
            continue
        video, _ = video_service.update_video(vid, {"folder_id": target.id})
        if video and video.kb_status == "included":
            embedding_service.update_folder_for_chunks(video.id, target.id)
        applied += 1

    merged = 0
    if apply_merges:
        for item in result.get("merge_suggestions") or []:
            src = folder_service.find_by_path(item.get("from") or "")
            dst = folder_service.find_by_path(item.get("to") or "")
            if src is None or dst is None:
                continue
            try:
                folder_service.merge_folder(src.id, dst.id)
                merged += 1
            except (ValueError, OSError) as exc:
                logger.warning("合并建议执行失败 %s→%s：%s", src.path, dst.path, exc)
    return {"applied": applied, "merged": merged}
