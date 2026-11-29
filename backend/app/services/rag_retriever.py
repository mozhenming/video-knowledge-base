# -*- coding: utf-8 -*-
"""
混合检索服务（找视频/问知识的检索核心）

职责：向量 KNN + FTS5 关键词双通道检索，RRF（倒数排名融合）合并，
     支持分类过滤（PRD 5.7.2：能确定分类则限定，否则全局）。
为什么 RRF：两通道分数量纲不同（L2 距离 vs BM25），排名融合免归一化，
     业内检索融合常用做法；权重 w_vec/w_kw 可调。
性能目标：P95≤3s（不含 LLM）、单分类≤500ms——同库查询 + k 限制达成。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from app.extensions import db
from app.models import KnowledgeChunk, VideoCard
from app.services import llm_client, vector_store

logger = logging.getLogger(__name__)

W_VEC = 1.0  # 向量通道权重
W_KW = 0.8  # 关键词通道权重
W_KG = 0.6  # 图谱通道权重（图谱命中的本地 chunk 参与融合）
RRF_K = 60  # RRF 平滑常数（业内经验值）
DEFAULT_TOP_K = 5


def _vec_threshold() -> float:
    """向量相似度截断阈值（N15：距离大于阈值的候选不进生成）。

    设置键 recall_vec_threshold：0=不过滤（默认，兼容旧数据）；
    >0 时按「L2 距离 ≤ 阈值」过滤（距离越小越相关，量纲随模型——
    最佳值由评测轮扫描后写入）。
    """
    try:
        from app.services import settings_service

        return float(settings_service.get("recall_vec_threshold", "0") or 0)
    except Exception:
        return 0.0


@dataclass
class Hit:
    """检索命中。"""

    chunk: KnowledgeChunk
    score: float
    video: VideoCard | None = None
    stale: bool = False  # 1.3：命中来源是古早内容（qa 层据此标注口径）
    vec_dist: float | None = None  # N15：向量通道 L2 距离（评测/阈值透明化）


# P0-① 指纹校验缓存（热路径开销防线）：按 embedding 配置串失效 + 30s 兜底过期
_fp_cache: dict = {"key": None, "at": 0.0, "stale": False}


def _semantic_stale() -> bool:
    """向量库与当前 Embedding 配置是否不一致（换模型未重建=语义空间错乱）。

    缓存：配置串（emb_model_path/emb_model/emb_dims/local_embed_enabled）变化即失效；
    配置不动时 30s 内复用结果（need_rebuild_info 查库+指纹计算有开销）。
    """
    import time

    from app.services import settings_service

    key = "|".join((settings_service.get("emb_model_path", "") or "",
                    settings_service.get("emb_model", "") or "",
                    settings_service.get("emb_dims", "") or "",
                    settings_service.get("local_embed_enabled", "") or ""))
    now = time.time()
    if _fp_cache["key"] == key and now - _fp_cache["at"] < 30:
        return bool(_fp_cache["stale"])
    stale = False
    try:
        from app.services import model_scan

        stale = bool(model_scan.need_rebuild_info().get("need_rebuild"))
    except Exception as exc:
        logger.debug("向量库指纹校验失败（按一致处理，不影响检索）：%s", exc)
    _fp_cache.update(key=key, at=now, stale=stale)
    return stale


def hybrid_search(
    query: str, folder_id: int | None = None, top_k: int = DEFAULT_TOP_K,
    channels: str = "both", max_per_video: int | None = None,
) -> list[Hit]:
    """混合检索。

    参数：query — 查询文本
          folder_id — 限定分类（None=全局）
          top_k — 返回片段数
          channels — 通道选择：both=双通道融合（默认）/ vec=纯向量 / kw=纯关键词
                     （评测轮三通道对比用，图 2 要求；生产调用保持 both）
          max_per_video — 每视频最多保留的片段数（None=不限；问答传 2 防单视频
                     分节块刷屏挤占 top-k——BUG-10 父子块后同视频多节可同时命中）
    返回：Hit 列表（score 降序，已带 video 关系）
    """
    # 1) 向量通道：KNN 取 top_k×3 再按 folder 过滤（vec0 不支持过滤列，M0 结论）
    #    降级哈希占位向量时距离无语义意义 → 不使用向量通道，避免冷门问题误命中（未收录必须诚实）
    k_pool = max(top_k * 3, 15)
    degraded = False
    # P0-①（20261117 换模型静默错乱防线）：向量库指纹/维度/建档模型与当前配置
    # 不一致（换模型未重建）→ 向量空间已错乱，主动停用语义通道走关键词，
    # 提示重建——比检出错乱结果诚实
    if channels != "kw" and _semantic_stale():
        logger.info("向量库与当前模型不一致——本轮检索停用语义通道（仅关键词）；"
                    "请到设置页「一键重建全库向量」恢复语义检索")
        degraded = True
    try:
        # 查询侧向量化（is_query=True：Harrier 系本地模型加查询指令前缀，检索口径对齐）
        q_vec = llm_client.embed([query], is_query=True)[0]
    except Exception as exc:
        logger.info("查询向量化降级哈希占位向量（keyword 档，仅关键词通道）：%s", exc)
        q_vec = None
        degraded = True
    if degraded or channels == "kw":  # 评测三通道：kw=跳过向量通道
        vec_rank: dict[int, int] = {}
        vec_dist_map: dict[int, float] = {}
    else:
        try:
            vec_pairs = vector_store.knn(q_vec, k=k_pool)  # [(chunk_id, distance)]
        except Exception as exc:
            # 向量库异常（常见：查询维度与向量表建表维度不一致，换找料模型后未重建）
            # → 降级仅关键词通道，绝不 500（全量测试第一遍抓出的集成缺陷）
            logger.warning("向量检索失败，降级仅关键词通道（若为维度不一致请到设置页"
                           "「一键重建全库向量」）：%s", exc)
            vec_pairs = []
        # N15：相似度截断阈值——距离大于阈值的候选直接剔除（不进排名不进生成）
        threshold = _vec_threshold()
        if threshold > 0:
            vec_pairs = [(cid, dist) for cid, dist in vec_pairs if dist <= threshold]
        # 距离 → 排名（越小越近，排名 1 最近）；距离另存供 Hit 透明化
        vec_rank = {cid: rank for rank, (cid, dist) in enumerate(vec_pairs, start=1)}
        vec_dist_map = dict(vec_pairs)

    # 2) 关键词通道：jieba 分词 + 命中词数阈值过滤（防单个泛词误命中）
    kw_rank = {} if channels == "vec" else _fts_search(query, k_pool)  # 评测三通道：vec=跳过关键词

    # 3) RRF 融合
    all_chunk_ids = set(vec_rank) | set(kw_rank)
    scores: dict[int, float] = {}
    for cid in all_chunk_ids:
        s = 0.0
        if cid in vec_rank:
            s += W_VEC / (RRF_K + vec_rank[cid])
        if cid in kw_rank:
            s += W_KW / (RRF_K + kw_rank[cid])
        scores[cid] = s
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[: k_pool]

    # 4) 回表 + folder 过滤
    hits: list[Hit] = []
    if not ranked:
        return []
    chunk_ids = [cid for cid, _ in ranked]
    chunks = KnowledgeChunk.query.filter(KnowledgeChunk.id.in_(chunk_ids)).all()
    by_id = {c.id: c for c in chunks}
    for cid, score in ranked:
        chunk = by_id.get(cid)
        if chunk is None:
            continue
        if folder_id and chunk.folder_id != folder_id:
            continue  # 分类过滤（先 KNN 再过滤策略）
        video = db.session.get(VideoCard, chunk.video_id) if chunk.video_id else None
        if video is None or video.deleted_at is not None:
            continue
        # 1.3 知识生命周期：垃圾内容检索直接跳过；古早降权但保留（诚实原则，
        # qa 层据 stale 分布区分「仅古早命中」与「真未收录」）
        state = getattr(video, "knowledge_state", "normal") or "normal"
        if state == "junk":
            continue
        # N18 结论修订（回归权衡）：kb_status 不在检索层过滤——口径=「建了 chunk 即可
        # 检索」（index_video 侧写 included）；泄漏由源头三闸门保证（upsert 分流/
        # 重转写只管文案/set_kb_status 清向量，v1.8.0 已钉）
        is_stale = state == "stale"
        if is_stale:
            score *= 0.5
        # R4.2 b1：⭐收藏视频加权（RRF 融合后按 video.starred 调整，仿 stale 位置）
        if getattr(video, "starred", False):
            score *= 1.3
        # R4.2 b3：评论块降权已随 BUG-10 移除——评论素材退出索引，source_type 恒为
        # ai_meta/ai_section/note，无 comment 块可降权
        hits.append(Hit(chunk=chunk, score=score, video=video, stale=is_stale,
                        vec_dist=vec_dist_map.get(cid)))
    # R4.4 P2-8：截断挪到加权重排之后——先收集全集（不中途 break）再按调整后
    # 分数排序取 top_k，防「降权项先占满 top_k 挤掉加权后更高的项」
    # （旧逻辑 len(hits)>=top_k 就 break，starred×1.3 等加权只对已入池项生效）
    hits.sort(key=lambda h: h.score, reverse=True)
    # BUG-10：每视频片段数限流（在 top_k 截断前——防限流后 undershoot）
    if max_per_video and max_per_video > 0:
        kept: list[Hit] = []
        seen_v: dict[int, int] = {}
        for h in hits:
            vid = h.video.id if h.video is not None else None
            if vid is None:
                kept.append(h)
                continue
            n = seen_v.get(vid, 0)
            if n >= max_per_video:
                continue
            seen_v[vid] = n + 1
            kept.append(h)
        hits = kept
    return hits[:top_k]


# 查询框架词/泛词停用表：这些词不参与「命中词数」统计（否则「收藏过X吗」的
# 「收藏」与「教程」类泛词会让无关内容凑够命中数——未收录必须诚实）
_FTS_STOPWORDS = frozenset(
    {"收藏", "视频", "教程", "学习", "入门", "看看", "那个", "以前", "之前", "如何",
     "怎么", "什么", "有没有", "一下", "推荐", "分享", "找找", "找到", "项目",
     "知识", "内容", "方面", "东西", "问题", "回答", "咨询", "了解", "讲解"}
)


def _fts_quote(word: str) -> str:
    """FTS5 字符串字面量转义：双引号包裹，内部双引号翻倍。"""
    return '"' + (word or "").replace('"', '""') + '"'


def _fts_search(query: str, k: int) -> dict[int, int]:
    """FTS5 关键词检索：jieba 分词 → 去停用框架词 → 按命中词数阈值过滤。

    阈值策略：有效词 ≥3 要求命中 ≥2 词；仅 2 词要求命中 ≥1。
    返回：{chunk_id: rank}（rank 从 1 起，命中词多的排名靠前）
    """
    import jieba

    from collections import Counter

    from app.services import vector_store
    from app.services.storage_service import jieba_cache_file

    jieba.dt.cache_file = str(jieba_cache_file())  # 缓存归统一 cache/ 目录（可一键清理）

    words = list(
        dict.fromkeys(
            w for w in jieba.cut(query)
            if len(w.strip()) >= 2 and w.strip() not in _FTS_STOPWORDS
        )
    )
    if not words:
        # 全是框架词（如纯闲聊）：退回原始有效词（长度≥2）不设停用
        words = list(dict.fromkeys(w for w in jieba.cut(query) if len(w.strip()) >= 2))
    if not words:
        return {}
    hit_counts: Counter[int] = Counter()
    try:
        for w in words:
            # 0.6：每个词包成 FTS5 字符串字面量——避免 AND/OR/NOT/NEAR/* 等
            # 操作符被当成语法（用户问题里出现 "not"、"A*" 时不再 500/误解析）
            for cid in vector_store.fts_match(_fts_quote(w), 60):
                hit_counts[cid] += 1
    except Exception as exc:
        logger.warning("FTS 检索失败（不影响向量通道）：%s", exc)
        return {}
    threshold = 2 if len(words) >= 3 else 1
    qualified = [(cid, c) for cid, c in hit_counts.items() if c >= threshold]
    # 命中词多的排前面（rank 1 最佳）
    qualified.sort(key=lambda x: -x[1])
    return {cid: rank for rank, (cid, _) in enumerate(qualified[:k], start=1)}
