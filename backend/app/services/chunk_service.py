# -*- coding: utf-8 -*-
"""
知识切分服务（BUG-10 口径重构 20261129）

职责：把视频的**干净元数据**切分为知识片段入向量库：
     锚点块（标题+文案+关键词+一句话主旨）+ 分节块（AI 摘要逐要点一子块）。
     字幕/平台总结/评论一律不进索引（只作 LLM 总结与父块回喂原料）——
     拍板口径「数据干净优先，命中精度优先于覆盖面」。
父子块：子块=本函数产物（检索粒度，落 vec_chunks）；
     父块=video.ai_summary 整篇（不落库，qa 组装上下文时回喂 LLM）——零 schema 变更。
兼容：旧摘要（无「要点：」结构）→ 整篇单分节块（≈旧 ai_meta 行为），不丢数据。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MIN_CHUNK = 200  # 最小片段长度（过短合并到邻近）
MAX_CHUNK = 500  # 最大片段长度（单节超长硬切）
OVERLAP_CHARS = 60  # 相邻片段重叠字符数（约 12%）
# 句末标点（优先断点）
_SENTENCE_END = re.compile(r"(?<=[。！？!?；;\n])")
# 要点条目行（1. / 1、/ 1) / - * 列表符）
_POINT_LINE = re.compile(r"^\s*(?:\d+[.、)]|[-*]\s)")
# 收尾字段行（要点段结束的标志）
_TAIL_FIELD = re.compile(r"^(核心结论[:：]|金句[:：]|适用人群[:：])")


@dataclass
class ChunkDraft:
    """片段草稿（待落库）。"""

    content: str
    source_type: str  # ai_meta（锚点块）/ ai_section（分节块）/ note（笔记导入）
    chunk_index: int
    start_ts_ms: int | None = None
    end_ts_ms: int | None = None


def split_clean_meta(
    title: str,
    desc_text: str,
    keywords: list[str],
    ai_summary: str,
) -> list[ChunkDraft]:
    """干净元数据切分：锚点块 + 分节块（BUG-10 唯一入库通道）。

    参数：title — 视频标题；desc_text — 平台文案；keywords — 关键词列表；
          ai_summary — AI 增强摘要（video_enrich v3 模板结构：主旨/要点/结论/金句/人群）。

    兼容：无「要点：」结构的旧摘要/规则兜底摘要 → 整篇单分节块（≈旧 ai_meta 行为）。
    返回空列表 = 无任何素材可索引（调用方标 excluded）。
    """
    drafts: list[ChunkDraft] = []
    idx = 0

    # 锚点块：标题+文案+关键词+主旨句——外语音轨/冷门表述撞不上时的中文检索锚点
    parts: list[str] = []
    clean_title = (title or "").strip()
    if clean_title:
        parts.append(f"标题：{clean_title}")
    clean_desc = (desc_text or "").strip()
    if clean_desc:
        parts.append(f"文案：{clean_desc}")
    clean_kws = [str(k).strip() for k in (keywords or []) if str(k).strip()]
    if clean_kws:
        parts.append(f"关键词：{'、'.join(clean_kws)}")
    summary = (ai_summary or "").strip()
    if summary:
        first_line = summary.split("\n", 1)[0].strip()
        gist = first_line.removeprefix("一句话主旨：").strip()
        if gist:
            parts.append(f"主旨：{gist}")
    anchor = "\n".join(parts).strip()
    if anchor:
        drafts.append(ChunkDraft(content=anchor, source_type="ai_meta", chunk_index=idx))
        idx += 1

    # 分节块：要点逐条一子块；结论/金句/人群并入一个收尾块
    for sec in _extract_sections(summary):
        for piece in _split_by_length(sec, source_type="ai_section"):
            drafts.append(ChunkDraft(content=piece.content, source_type="ai_section",
                                     chunk_index=idx))
            idx += 1
    return drafts


def _extract_sections(summary: str) -> list[str]:
    """按 video_enrich v3 模板结构拆分节。

    返回：[要点一, 要点二, ..., 结论+金句+人群收尾块]；
          无「要点：」结构（旧数据/兜底摘要）→ [整篇]（跳过主旨行——已在锚点块）。
    """
    text = (summary or "").strip()
    if not text:
        return []
    if not re.search(r"^要点[:：]\s*$", text, flags=re.M):
        # 旧格式降级：跳过主旨行后整篇一块
        rest = "\n".join(ln for ln in text.split("\n")
                         if not ln.strip().startswith("一句话主旨")).strip()
        return [rest] if rest else []

    sections: list[str] = []
    tail: list[str] = []  # 结论/金句/人群收尾
    cur_point: list[str] = []
    in_points = False
    for ln in text.split("\n"):
        s = ln.strip()
        if re.match(r"^要点[:：]\s*$", s):
            in_points = True
            continue
        if _TAIL_FIELD.match(s):
            if cur_point:
                sections.append("\n".join(cur_point))
                cur_point = []
            in_points = False
            tail.append(s)
            continue
        if s.startswith("一句话主旨"):
            continue  # 主旨已进锚点块，不重复
        if in_points:
            if _POINT_LINE.match(s):
                if cur_point:
                    sections.append("\n".join(cur_point))
                cur_point = [s]
            elif s and cur_point:
                cur_point.append(s)  # 要点折行续上
        elif s:
            tail.append(s)  # 非要点区说明文字并入收尾
    if cur_point:
        sections.append("\n".join(cur_point))
    if tail:
        sections.append("\n".join(tail))
    return [x for x in sections if x.strip()]


def _split_by_length(text: str, source_type: str) -> list[ChunkDraft]:
    """按句号优先的长度窗口切分（带相邻块重叠）——单节超 MAX_CHUNK 时硬切。"""
    text = (text or "").strip()
    if not text:
        return []
    # 先按句末标点切成句子，再装箱到 MAX_CHUNK 窗口
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    chunks: list[str] = []
    buf = ""
    for sent in sentences:
        # P2-19（20261111）：超长句硬切——单句超 MAX_CHUNK 时按窗口切分
        # （此前直装导致块超限，向量截断/检索切边）
        while len(sent) > MAX_CHUNK:
            if buf:
                chunks.append(buf)
                buf = buf[-OVERLAP_CHARS:]
            chunks.append(sent[:MAX_CHUNK])
            sent = sent[MAX_CHUNK - OVERLAP_CHARS:]
        if buf and len(buf) + len(sent) > MAX_CHUNK:
            chunks.append(buf)
            # 重叠：下一块以本块末尾 OVERLAP_CHARS 字开头（避免跨块语义断裂）
            buf = buf[-OVERLAP_CHARS:] + sent
        else:
            buf += sent
    if buf.strip():
        chunks.append(buf)

    # 过短片段合并到前一段（重叠导致的重复内容不参与长度判断）
    merged: list[str] = []
    for c in chunks:
        if merged and len(c) < MIN_CHUNK:
            merged[-1] += c
        else:
            merged.append(c)

    return [
        ChunkDraft(content=c, source_type=source_type, chunk_index=i)
        for i, c in enumerate(merged)
        if c.strip()
    ]
