# -*- coding: utf-8 -*-
"""知识图谱服务（2.1 LightRAG 嵌入）。

lightrag-hku 1.4.7 进 Flask 进程（V-C 冒烟验证过 API）：
- working_dir = data/kg/（本地文件存储：graphml + nano-vectordb）
- 身份证文档喂入：增量 insert（doc_id = platform:aweme_id，不重建）
- 检索：图谱+向量双通道（hybrid）——qa 层并入上下文，现有 RRF 保留降级
- 删除/标垃圾同步清理图谱实体（adelete_by_doc_id，防幽灵实体）

⚠ LightRAG 是 async API——同步封装走 asyncio.run；LLM 实体抽取耗时
（10-30s/条），入图放后台线程（不阻断入库主流程）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import queue
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

_rag = None
# 可重入锁：串行化全部 lightrag 调用（insert/delete/query/stats 全都要持锁，
# 含 _init_storages 的 asyncio.run）——lightrag 的 limit_async 限流器绑定
# 首个事件循环，Flask 多线程并发 asyncio.run 会触发「PriorityQueue bound to a
# different event loop」竞态（并发问答偶发失败）；锁内单循环串行即消（D10）。
_rag_lock = threading.RLock()

# 查询熔断：连续失败 3 次后 5 分钟内跳过图谱（只走向量+FTS，避免每题都等超时）
_KG_FAIL_COUNT = 0
_KG_FAIL_UNTIL = 0.0
_KG_TIMEOUT_SECONDS = 8.0
_KG_COOLDOWN_SECONDS = 300.0


def kg_root() -> Path:
    from app import config as cfg

    d = Path(cfg.DATA_DIR) / "kg"
    d.mkdir(parents=True, exist_ok=True)
    return d


_tiktoken_ready = False


def _ensure_tiktoken_ready() -> None:
    """BUG-NEW-1（20261127 两遍全量审核实锤）：tiktoken 编码注册 + BPE 词表预置。

    frozen 环境 tiktoken.registry 靠 pkgutil.iter_modules(tiktoken_ext.__path__)
    发现编码插件——PyInstaller 的 PYZ 内 namespace 包遍历不到（装机日志实证
    「Plugins found: []」→ lightrag 计 token 报「Unknown encoding o200k_base」
    → 图谱入图/检索/可视化三大功能全降级，源码侧同链路正常）。修法双管：
    1) 直接 import tiktoken_ext.openai_public 手动注册 ENCODING_CONSTRUCTORS
       （spec 已 collect_submodules 保证模块进 PYZ，发现机制失效也不受影响）；
    2) 随包预置 o200k_base BPE 词表（packaging/tiktoken-cache/，3.6MB）复制到
       项目数据目录并指 TIKTOKEN_CACHE_DIR——离线/被墙环境免联网下载。
    幂等（_tiktoken_ready 短路）；失败只降级不阻断图谱初始化。
    """
    global _tiktoken_ready
    if _tiktoken_ready:
        return
    # 1) 编码构造器手动注册（源码模式插件发现正常时为空操作）
    try:
        import tiktoken.registry

        if not tiktoken.registry.ENCODING_CONSTRUCTORS:
            import tiktoken_ext.openai_public

            tiktoken.registry.ENCODING_CONSTRUCTORS = dict(
                tiktoken_ext.openai_public.ENCODING_CONSTRUCTORS
            )
    except Exception as exc:
        logger.warning("tiktoken 编码注册失败（图谱 token 计数将降级）：%s", exc)
    # 2) BPE 词表预置（用户已设 TIKTOKEN_CACHE_DIR 时尊重用户设置）
    try:
        import os
        import shutil
        import sys

        from app import config as cfg

        if "TIKTOKEN_CACHE_DIR" not in os.environ:
            bundled = (
                Path(getattr(sys, "_MEIPASS", "")) / "tiktoken-cache"
                if getattr(sys, "frozen", False)
                else cfg.PROJECT_ROOT / "packaging" / "tiktoken-cache"
            )
            cache_dir = Path(cfg.DATA_DIR) / "kg" / "tiktoken-cache"
            if bundled.is_dir():
                cache_dir.mkdir(parents=True, exist_ok=True)
                for f in bundled.iterdir():
                    dst = cache_dir / f.name
                    if f.is_file() and not dst.exists():
                        shutil.copy2(f, dst)
                os.environ["TIKTOKEN_CACHE_DIR"] = str(cache_dir)
    except Exception as exc:
        logger.warning("tiktoken 词表预置失败（首用将联网下载）：%s", exc)
    _tiktoken_ready = True


# ---- LightRAG 适配（llm_client → async 接口）----

async def _llm_adapter(prompt: str, system_prompt=None, history_messages=None,
                       keyword_extraction=False, **kwargs) -> str:
    from app.services import llm_client

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    if keyword_extraction:
        # 关键词抽取要 JSON（lightrag 解析 high_level/low_level）
        data = llm_client.chat_json(messages)
        return str(data.get("raw") or __import__("json").dumps(data, ensure_ascii=False))
    result = llm_client.chat(messages)
    return result["content"] if isinstance(result, dict) else str(result)


# 查询侧语义透传（R3-B P3）：LightRAG 的 EmbeddingFunc 文档/查询共用
# _embed_adapter，无法按调用侧传参——用线程局部标志区分（查询入口
# kg_context/kg_query 在 aquery 期间置位）：查询侧 is_query=True 走
# llm_client.embed 查询口径（Harrier 系本地模型加官方指令前缀），文档侧
# （ainsert 入图）不置位、原样入库。asyncio.run 在调用线程内跑事件循环，
# 线程局部标志在 _embed_adapter 内读取即得正确侧别。
_query_side = threading.local()


@contextmanager
def _as_query_side():
    """标记当前块内 embed 调用为查询侧（可重入：退出恢复原值）。"""
    prev = getattr(_query_side, "is_query", False)
    _query_side.is_query = True
    try:
        yield
    finally:
        _query_side.is_query = prev


async def _embed_adapter(texts: list[str]) -> list[list[float]]:
    from app.services import llm_client

    # R3-B：查询侧标志透传 is_query（此前恒 False——图谱查询侧拿不到 Harrier
    # 指令前缀，检索增益略低于向量通道；透传后两侧口径对齐）
    is_query = bool(getattr(_query_side, "is_query", False))
    return llm_client.embed(texts, is_query=is_query)


def ensure_rag():
    """惰性初始化 LightRAG 单例（工作目录 data/kg/）。"""
    global _rag
    with _rag_lock:
        if _rag is None:
            _ensure_tiktoken_ready()  # BUG-NEW-1：编码注册/词表预置（须早于 LightRAG 构造）
            from lightrag import LightRAG
            from lightrag.lightrag import EmbeddingFunc

            from app.services import llm_client

            dims = int(llm_client.embed(["x"])[0].__len__()) if llm_client.is_configured() else 1536
            _rag = LightRAG(
                working_dir=str(kg_root()),
                llm_model_func=_llm_adapter,
                embedding_func=EmbeddingFunc(embedding_dim=dims, max_token_size=8192,
                                             func=_embed_adapter),
            )
        return _rag


def _init_storages(rag) -> None:
    """1.4.7 显式初始化（V-C 坑）。"""
    from lightrag.kg.shared_storage import initialize_pipeline_status

    asyncio.run(rag.initialize_storages())
    asyncio.run(initialize_pipeline_status())


def card_text(video) -> str:
    """身份证 → 图谱文档文本。"""
    parts = [f"标题：{video.title or ''}"]
    if video.desc_text:
        parts.append(f"文案：{video.desc_text[:2000]}")
    if video.ai_summary:
        parts.append(f"摘要：{video.ai_summary[:2000]}")
    if video.subtitle_text:
        parts.append(f"转写：{video.subtitle_text[:12000]}")
    if video.keywords_list:
        parts.append(f"关键词：{'、'.join(video.keywords_list)}")
    return "\n".join(parts)


def doc_id_of(video) -> str:
    return f"{video.platform}:{video.aweme_id}"


# ---- 入图 / 删图 ----

def add_card_sync(video) -> bool:
    """身份证增量入图（同步；由后台线程/手动触发调用）。"""
    from app.services import settings_service

    if settings_service.get("llm_api_key", "") == "" and not __import__(
            "app.services.llm_client", fromlist=["x"]).is_configured():
        return False  # 无 LLM 不入图（实体抽取必须 LLM）
    try:
        with _rag_lock:
            rag = ensure_rag()
            _init_storages(rag)
            text = card_text(video)
            if len(text) < 50:
                return False
            # P2-12（20261111）：LightRAG ainsert 参数是 ids——旧 doc_ids 从未生效
            # （「unexpected keyword argument 'doc_ids'」静默失败致图谱恒空，入图功能全断）
            asyncio.run(rag.ainsert(text, ids=[doc_id_of(video)]))
        logger.info("入图完成：%s", doc_id_of(video))
        return True
    except Exception as exc:
        logger.warning("入图失败 %s：%s", doc_id_of(video), str(exc)[:120])
        return False


_KG_QUEUE: queue.Queue[int] = queue.Queue()
_KG_WORKER_LOCK = threading.Lock()
_KG_WORKER_READY = False


def _ensure_kg_worker() -> None:
    """v1.7.0 终测根治：入图改单一 worker 串行队列——原实现每条 full 视频起一个
    线程（74 条=74 线程），全部排队等 _rag_lock，首个持锁线程的 LLM 抽取挂起
    （MiMo 慢滴流）时全体僵死+线程爆炸；单 worker 串行后图谱落后入库但最终一致。"""
    global _KG_WORKER_READY
    with _KG_WORKER_LOCK:
        if _KG_WORKER_READY:
            return
        _KG_WORKER_READY = True

    def _loop():
        import app as app_pkg

        app_instance = None
        while True:
            video_id = _KG_QUEUE.get()
            try:
                if app_instance is None:
                    app_instance = app_pkg._current_app
                with app_instance.app_context():
                    from app.extensions import db
                    from app.models import VideoCard

                    v = db.session.get(VideoCard, video_id)
                    if v is not None and v.deleted_at is None and v.knowledge_state != "junk":
                        add_card_sync(v)
                    db.session.remove()
            except Exception:
                logger.warning("入图 worker 处理 %s 失败（跳过继续）", video_id, exc_info=True)
            finally:
                _KG_QUEUE.task_done()

    # P1 修（20261118）：_loop 此前从未被任何线程启动——_KG_QUEUE 只进不出，
    # 增量入图整链静默全断（删除链正常=只删不增）。补单 worker 常驻线程。
    import threading

    threading.Thread(target=_loop, daemon=True, name="kg-worker").start()


def add_card_async(video_id: int) -> None:
    """入图投递（单 worker 串行队列；入库主流程不等 LLM）。"""
    _ensure_kg_worker()
    _KG_QUEUE.put(video_id)


def remove_doc(doc_id: str) -> bool:
    """按 doc_id 删图（删除身份证场景：对象已删，不能再依赖 video 实例）。"""
    try:
        with _rag_lock:
            rag = ensure_rag()
            _init_storages(rag)
            asyncio.run(rag.adelete_by_doc_id(doc_id))
        logger.info("删图完成：%s", doc_id)
        return True
    except Exception as exc:
        logger.warning("删图失败 %s：%s", doc_id, str(exc)[:120])
        return False


def remove_card(video) -> bool:
    """删图（删除身份证/标垃圾时联动，防幽灵实体）。"""
    return remove_doc(doc_id_of(video))


# ---- 检索（图谱+向量双通道）----

def _parse_dc_context(ctx: str) -> list[dict]:
    """从 LightRAG 上下文里解析 Document Chunks（DC）段。

    返回 [{"doc_id": platform:aweme_id, "content": 片段原文}]；
    只认 DC（真实文档片段）——实体/关系描述不作为可引用证据。
    """
    if not ctx:
        return []
    idx = ctx.find("Document Chunks(DC)")
    if idx < 0:
        return []
    tail = ctx[idx:]
    m = re.search(r"```json\s*(.*?)\s*```", tail, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except (json.JSONDecodeError, TypeError):
        return []
    out: list[dict] = []
    for item in data if isinstance(data, list) else []:
        doc_id = (item.get("file_path") or "").strip()
        content = (item.get("content") or "").strip()
        if doc_id and content:
            out.append({"doc_id": doc_id, "content": content})
    return out


def kg_context(query: str, chunk_top_k: int = 8) -> list[dict]:
    """图谱检索上下文（only_need_context=True，不生成答案）。

    为什么只取上下文：生成答案会多一次 LLM 调用，且返回文本没有 [n] 引用，
    无法回溯到视频；只取 DC 片段后由 qa 层映射回本地 chunk，引用才成立。
    """
    global _KG_FAIL_COUNT, _KG_FAIL_UNTIL
    now = time.time()
    if now < _KG_FAIL_UNTIL:
        return []  # 熔断中：只走向量+FTS
    from app.services import llm_client

    if not llm_client.is_configured():
        return []  # 无 LLM：LightRAG 关键词抽取不可用，直接降级（省一次超时）
    try:
        from lightrag import QueryParam

        param = QueryParam(
            mode="mix",
            only_need_context=True,
            chunk_top_k=int(chunk_top_k),
            top_k=20,
            max_total_tokens=5000,
        )
        with _rag_lock:
            rag = ensure_rag()
            _init_storages(rag)
            with _as_query_side():  # R3-B：查询侧 is_query=True 透传到 embed
                ctx = asyncio.run(asyncio.wait_for(
                    rag.aquery(query, param=param), timeout=_KG_TIMEOUT_SECONDS
                ))
            ctx = str(ctx or "")
        docs = _parse_dc_context(ctx)
        if docs:
            _KG_FAIL_COUNT = 0
        return docs
    except Exception as exc:
        _KG_FAIL_COUNT += 1
        if _KG_FAIL_COUNT >= 3:
            _KG_FAIL_UNTIL = time.time() + _KG_COOLDOWN_SECONDS
            logger.warning("图谱检索连续失败 %s 次，熔断 %.0f 秒：%s",
                           _KG_FAIL_COUNT, _KG_COOLDOWN_SECONDS, str(exc)[:120])
        else:
            logger.info("图谱检索不可用（RRF 降级继续）：%s", str(exc)[:120])
        return []


def kg_query(query: str, mode: str = "mix") -> str:
    """图谱检索上下文文本（兼容旧调用；空=不可用/无命中）。

    注意：返回的是 DC 片段原文，不是 LLM 生成的答案。
    """
    docs = kg_context(query)
    return "\n\n".join(d["content"] for d in docs)[:4000]


def graph_stats() -> dict:
    """实体图轻展示数据（设置/分类页）：节点/边数量 + top 实体。

    D10：与入图/删图/检索同锁（_rag_lock）——_init_storages 的 asyncio.run
    也要串行，锁外调用会在 Flask 多线程下触发「PriorityQueue bound to a
    different event loop」竞态。
    """
    out = {"nodes": 0, "edges": 0, "top_entities": [], "available": False}
    try:
        with _rag_lock:
            rag = ensure_rag()
            _init_storages(rag)
            g = rag.chunk_entity_relation_graph
            graph = getattr(g, "_graph", None)
            if graph is not None:
                out["available"] = True
                out["nodes"] = graph.number_of_nodes()
                out["edges"] = graph.number_of_edges()
                degrees = sorted(graph.degree, key=lambda x: x[1], reverse=True)[:15]
                out["top_entities"] = [{"name": n, "degree": d} for n, d in degrees]
    except Exception as exc:
        logger.info("图谱统计不可用：%s", str(exc)[:80])
    return out


def _clean_desc(s) -> str:
    """N5：实体/边说明里的 <SEP> 多段拼接分隔符清洗为「；」再上 UI。"""
    return str(s or "").replace("<SEP>", "；").strip()


def graph_view(limit: int = 80) -> dict:
    """知识图谱可视化数据（v1.8.0 建议 2：实体+关联边，供状态页展示）。

    与 graph_stats 同锁（_rag_lock）；节点按度数排序截断，边只保留两端都
    在截断集合内的（前端零依赖渲染成实体关联表）。
    """
    out = {"nodes": [], "edges": [], "available": False}
    try:
        with _rag_lock:
            rag = ensure_rag()
            _init_storages(rag)
            g = rag.chunk_entity_relation_graph
            graph = getattr(g, "_graph", None)
            if graph is None:
                return out
            out["available"] = True
            degrees = sorted(graph.degree, key=lambda x: x[1], reverse=True)[:limit]
            keep = {n for n, _ in degrees}
            out["nodes"] = [{"name": n, "degree": d,
                             "desc": _clean_desc(graph.nodes[n].get("description"))[:120]}
                            for n, d in degrees]
            # N4 修复：graph.edges 默认迭代只产出 (u, v) 二元组——三变量解包 ValueError
            # 被下方 except 吞掉后 nodes 已填充=「实体有、关联 0 条」假象；必须 (data=True)
            # 复审修（🟡）：收集循环不再去重（旧版 seen 在前=先遇到保留，末尾权重 dedup 是死代码
            # 看不到被丢的重边）——全量收集后由末尾 dedup 按权重保留最大
            for u, v, data in graph.edges(data=True):
                if u in keep and v in keep:
                    out["edges"].append({
                        "source": u, "target": v,
                        "weight": round(float(data.get("weight") or 0), 2),
                        "desc": _clean_desc(data.get("description"))[:120],
                    })
            out["edges"].sort(key=lambda e: -e["weight"])
            dedup: dict[tuple[str, str], dict] = {}
            for e in out["edges"]:
                k = tuple(sorted((e["source"], e["target"])))
                if k not in dedup:
                    dedup[k] = e
            out["edges"] = list(dedup.values())[:limit * 3]
    except Exception as exc:
        logger.info("图谱可视化数据不可用：%s", str(exc)[:80])
    return out
