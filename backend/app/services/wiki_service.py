# -*- coding: utf-8 -*-
"""
分类知识页服务（借鉴增强 A/B：对标有道云笔记 LLM Wiki）

职责：知识页编译（该分类视频综述，带来源引用）、过期检测（视频集 hash 变化才重编译，
     省 token）、问答结论归档追加（Archive）、问答链路的背景供给。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime

from flask import session

from app.extensions import db
from app.models import Folder, VideoCard, WikiPage
from app.prompts import prompt_loader
from app.services import llm_client

logger = logging.getLogger(__name__)


def _source_hash(video_ids: list[int]) -> str:
    """视频集 hash：集合变化才触发重编译（缓存优先省 token）。"""
    return hashlib.sha1(",".join(str(i) for i in sorted(video_ids)).encode()).hexdigest()


def get_or_compile(folder_id: int, force: bool = False) -> WikiPage:
    """获取知识页：无或过期（视频集变化）或 force 时重新编译。

    参数：folder_id
          force — 忽略缓存强制重编译
    返回：WikiPage
    """
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise LookupError("分类不存在")

    videos = (
        VideoCard.query.filter(
            VideoCard.folder_id == folder_id,
            VideoCard.deleted_at.is_(None),
            VideoCard.folder_status == "confirmed",
        ).all()
    )
    video_ids = [v.id for v in videos]
    new_hash = _source_hash(video_ids)

    wiki = WikiPage.query.filter_by(folder_id=folder_id).first()
    if wiki and not force and wiki.source_hash == new_hash and wiki.content_md:
        return wiki  # 缓存命中

    if not videos:
        raise ValueError("该分类下暂无已确认视频，无法编译知识页")

    if not llm_client.is_configured():
        # 无 LLM：生成目录式页面（视频清单+摘要拼接），保证功能可用
        content = _fallback_content(folder, videos)
    else:
        # v3 模板：wiki_compile 新增「内容目录」且以摘要分点为主要提炼对象——
        # 原 [:120] 会把结构化摘要的分点全部切掉，放宽到 800（40 条×800 字仍在主流模型上下文内）
        summaries = "\n".join(
            f"- 《{(v.title or '')[:50]}》：{(v.ai_summary or v.desc_text or '')[:800]}"
            for v in videos[:40]
        )
        prompt = prompt_loader.render(
            "wiki_compile", folder_path=folder.path, video_summaries=summaries
        )
        try:
            result = llm_client.chat([{"role": "user", "content": prompt}])
            content = result["content"]
        except Exception as exc:
            logger.warning("知识页编译失败降级目录式：%s", exc)
            content = _fallback_content(folder, videos)

    if wiki is None:
        wiki = WikiPage(user_id=1, folder_id=folder_id)
        db.session.add(wiki)
    wiki.title = f"{folder.path} · 知识页"
    wiki.content_md = content
    wiki.source_video_ids = json.dumps(video_ids)
    wiki.source_hash = new_hash
    wiki.version = (wiki.version or 1) + (1 if wiki.content_md else 0)
    wiki.compiled_at = datetime.now()
    db.session.commit()
    return wiki


def _fallback_content(folder: Folder, videos: list[VideoCard]) -> str:
    """无 LLM 降级：视频清单式目录页（仍有引用价值）。"""
    lines = [f"# {folder.path} · 知识页（目录模式，配置大模型后可编译综述版）\n"]
    lines.append("## 视频清单\n")
    for i, v in enumerate(videos[:50], start=1):
        summary = (v.ai_summary or v.desc_text or "")[:150]
        lines.append(f"{i}. 《{v.title[:40]}》 — {summary} [来源：视频#{v.id}]")
    return "\n".join(lines)


def append_archive(folder_id: int, question: str, answer: str) -> WikiPage:
    """问答结论归档（借鉴增强 B）：追加到归档区（archived_md）。

    归档区与编译正文分离：重编译正文不丢归档内容。
    """
    wiki = WikiPage.query.filter_by(folder_id=folder_id).first()
    if wiki is None:
        # 无正文页也可先建归档骨架
        folder = db.session.get(Folder, folder_id)
        wiki = WikiPage(
            user_id=1,
            folder_id=folder_id,
            title=f"{folder.path if folder else ''} · 知识页",
            version=1,
        )
        db.session.add(wiki)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = f"\n\n---\n\n### 📌 归档问答（{stamp}）\n\n**问**：{question}\n\n{answer}\n"
    wiki.archived_md = (wiki.archived_md or "") + entry
    db.session.commit()
    return wiki


def get(folder_id: int) -> WikiPage | None:
    """读取已有知识页（不触发编译）。"""
    return WikiPage.query.filter_by(folder_id=folder_id).first()
