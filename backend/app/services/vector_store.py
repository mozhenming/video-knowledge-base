# -*- coding: utf-8 -*-
"""
向量库服务（sqlite-vec，与业务数据同库文件）

职责：封装 vec_chunks 虚拟表的建表、upsert/delete/KNN 查询、FTS 索引维护。
为什么同库：PRD 技术选型要求向量与业务数据同一 SQLite 文件——单机零运维、
     备份只需拷一个文件；sqlite-vec 以扩展形式加载，无需独立服务。

关键策略（M0 已验证 vec0.1.9）：
- vec0 **不支持**查询时直接按额外列过滤 → 采用「先 KNN 取 k×3，再 SQL 按 folder_id 过滤」
- FTS5 关键词通道与向量通道并行，由 rag_retriever 做 RRF 融合
- 哈希占位向量（keyword 档，无真实 Embedding API 时）：hash→归一化向量，保证演示数据可检索
- 连接管理：上下文管理器从 SQLAlchemy 池取裸连接，退出时归还（绝不直接 close 底层连接，
  否则连接池持有已关闭连接导致后续「closed database」错误）
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import struct
from contextlib import contextmanager

from app.extensions import db

logger = logging.getLogger(__name__)

# 全局维度：默认 1536（text-embedding-3-small 兼容），设置页 emb_dims 可改（改后需重建）
DEFAULT_DIMS = 1536


@contextmanager
def vec_conn():
    """获取加载了 sqlite-vec 的裸 sqlite3 连接（上下文结束自动归还连接池）。

    为什么用 contextmanager：保证异常路径也归还连接，避免池污染。
    """
    import sqlite_vec

    raw = db.engine.raw_connection()
    try:
        # SQLAlchemy 2.0：driver_connection 是 DBAPI 原始连接（pysqlite 下为 sqlite3.Connection）
        conn = getattr(raw, "driver_connection", None) or raw.connection
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        # busy_timeout：ORM 事务与本裸连接并发写同一文件时排队等待而非直接
        # OperationalError: database is locked（v4 图6 500 的一类根因）
        try:
            conn.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass
        yield conn
    finally:
        try:
            # 归还前清残留事务（R7，2026-11-09 实测）：写失败路径若不回滚，
            # 打开的事务会随连接归还池滞留写锁 → 后续 SQLAlchemy 写连锁
            # 「database is locked」（单条重建 3 连败的根因）
            conn.rollback()
        except Exception as exc:
            logger.debug("连接归还前回滚失败（忽略）：%s", exc)
        raw.close()  # 归还池（不是关闭底层文件）


def init_vector_tables(dims: int = DEFAULT_DIMS) -> bool:
    """建向量表与 FTS5 表（幂等）。启动自检 vec_version()，失败抛异常阻止启动。

    参数：dims — 向量维度
    返回：True 成功
    异常：RuntimeError — sqlite-vec 加载失败（PRD：启动自检，中文报错）
    """
    try:
        with vec_conn() as conn:
            # WAL 模式：读写并发更稳（强杀进程时也更不易损坏文件）
            conn.execute("PRAGMA journal_mode=WAL")
            ver = conn.execute("SELECT vec_version()").fetchone()[0]
            logger.info("sqlite-vec 加载成功，版本 %s，向量维度 %s", ver, dims)
            # 向量表：chunk_id 关联 knowledge_chunk.id
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0("
                f"embedding float[{int(dims)}], chunk_id INTEGER PRIMARY KEY)"
            )
            # FTS5 关键词表：采用独立内容表（不用外部内容模式）。
            # 为什么：外部内容模式要求 content 表修改经 FTS 同步，与 ORM 自增 rowid
            # 混用时会触发「database disk image is malformed」；单机片段量小，冗余存储更稳。
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunk_fts USING fts5(content)"
            )
            # N16 身份证物理分库：与知识库完全隔离的独立向量表+FTS 表
            # （素材=标题/文案/关键词/AI 总结，不含字幕与评论——数据干净优先）
            # 维度必须与 vec_chunks 现有维度一致（本地模型 512/云 1536 并存场景，
            # 用默认值建会维度错配写入必败）——动态读现有表维度
            identity_dims = dims
            try:
                row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='vec_chunks'"
                ).fetchone()
                import re as _re

                m = _re.search(r"float\[(\d+)\]", row[0]) if row else None
                if m:
                    identity_dims = int(m.group(1))
            except Exception:
                pass
            # 审核修（🔴）：已存在的 identity_vec 维度与目标不符→DROP 重建
            # （换模型迁移漏掉时的第二道防线——否则写入 Dimension mismatch 死循环）
            try:
                row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='identity_vec'"
                ).fetchone()
                import re as _re

                m = _re.search(r"float\[(\d+)\]", row[0]) if row else None
                if m and int(m.group(1)) != identity_dims:
                    logger.info("identity_vec 维度迁移：%s → %s（重建）", m.group(1), identity_dims)
                    conn.execute("DROP TABLE IF EXISTS identity_vec")
            except Exception:
                pass
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS identity_vec USING vec0("
                f"embedding float[{identity_dims}], chunk_id INTEGER PRIMARY KEY)"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS identity_fts USING fts5(content)"
            )
            conn.commit()
        return True
    except Exception as exc:
        raise RuntimeError(
            f"sqlite-vec 扩展加载失败，请重装依赖（pip install sqlite-vec==0.1.9）：{exc}"
        ) from exc


def fake_embedding(text: str, dims: int | None = None) -> list[float]:
    """确定性哈希占位向量：文本 hash 展开为 dims 维向量并归一化。

    用途：无真实 Embedding API（未配置/演示数据）时保证检索链路可跑通且结果稳定。
    为什么归一化：让余弦/L2 排序有意义（自查最近邻≈自身文本）。
    dims 缺省跟随向量表实际维度（R7 配套：固定 1536 降级写 640 表必维度错→连锁锁死）。
    """
    if dims is None:
        try:
            from app.services.model_scan import vector_table_dims

            dims = vector_table_dims() or DEFAULT_DIMS
        except Exception as exc:
            logger.debug("读取向量表维度失败，回退默认 %s：%s", DEFAULT_DIMS, exc)
            dims = DEFAULT_DIMS
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    floats = []
    for i in range(dims):
        b = digest[i % len(digest)]
        floats.append((b / 255.0) * 2 - 1)
    norm = sum(x * x for x in floats) ** 0.5 or 1.0
    return [x / norm for x in floats]


def _pack(vec: list[float]) -> bytes:
    """list[float] → float32 小端字节（sqlite-vec 二进制格式）。"""
    return struct.pack(f"<{len(vec)}f", *vec)


def upsert(chunk_id: int, embedding: list[float]) -> bool:
    """写入/更新一条向量（重复 chunk_id 覆盖——编辑重建向量场景）。

    返回：是否成功。失败不抛异常（v4 图6：锁冲突等 OperationalError 若冒泡会
    变 500 且业务保存被连累——改为返回 False 由调用方标 failed 可重试）。
    """
    try:
        with vec_conn() as conn:
            conn.execute("DELETE FROM vec_chunks WHERE chunk_id = ?", (chunk_id,))
            conn.execute(
                "INSERT INTO vec_chunks(embedding, chunk_id) VALUES (?, ?)",
                (_pack(embedding), chunk_id),
            )
            conn.commit()
        return True
    except sqlite3.Error as exc:
        if "Dimension mismatch" in str(exc):
            logger.warning("向量写入维度不一致 chunk=%s（换找料模型后未重建——请到设置页"
                           "「一键重建全库向量」）：%s", chunk_id, exc)
        else:
            logger.warning("向量写入失败 chunk=%s：%s", chunk_id, exc)
        return False


def delete_by_chunk(chunk_id: int) -> bool:
    """删除单条向量。返回是否成功（失败不抛异常）。"""
    try:
        with vec_conn() as conn:
            conn.execute("DELETE FROM vec_chunks WHERE chunk_id = ?", (chunk_id,))
            conn.commit()
        return True
    except sqlite3.Error as exc:
        logger.warning("向量删除失败 chunk=%s：%s", chunk_id, exc)
        return False


def delete_by_video(video_id: int) -> None:
    """删除某视频的全部向量（视频删除/移出知识库联动，PRD 5.6）。"""
    from app.models import KnowledgeChunk

    chunk_ids = [
        row[0] for row in db.session.query(KnowledgeChunk.id).filter_by(video_id=video_id).all()
    ]
    if not chunk_ids:
        return
    with vec_conn() as conn:
        conn.executemany("DELETE FROM vec_chunks WHERE chunk_id = ?", [(c,) for c in chunk_ids])
        conn.commit()


def knn(embedding: list[float], k: int = 15) -> list[tuple[int, float]]:
    """KNN 近邻查询。

    参数：embedding — 查询向量
          k — 返回条数（调用方传 k×3 再按 folder 过滤）
    返回：[(chunk_id, distance), ...] 距离升序（vec0 返回 L2 距离）
    """
    try:
        with vec_conn() as conn:
            rows = conn.execute(
                "SELECT chunk_id, distance FROM vec_chunks WHERE embedding MATCH ? AND k = ?",
                (_pack(embedding), int(k)),
            ).fetchall()
            return [(int(r[0]), float(r[1])) for r in rows]
    except sqlite3.OperationalError as exc:
        if "Dimension mismatch" in str(exc):
            raise RuntimeError(
                "向量维度不一致：查询向量与向量表建表维度不同——多为换过找料模型，"
                "请到设置页「一键重建全库向量」后重试") from exc
        raise


def _fts_tokenize(text: str) -> str:
    """FTS 中文预分词：jieba 切词后空格拼接。

    为什么：FTS5 默认 unicode61 分词器把连续中文拆成单字，「工具」会被拆成
    「工」「具」导致词级 MATCH 失效；写入与查询统一先 jieba 分词即可正确索引。
    """
    import jieba

    from app.services.storage_service import jieba_cache_file

    jieba.dt.cache_file = str(jieba_cache_file())  # 缓存归统一 cache/ 目录（可一键清理）
    return " ".join(w.strip() for w in jieba.cut(text) if w.strip())


def add_fts(chunk_id: int, content: str) -> bool:
    """FTS 索引更新（与向量 upsert 配套调用；写入前 jieba 预分词）。返回是否成功。"""
    try:
        with vec_conn() as conn:
            try:
                conn.execute("DELETE FROM knowledge_chunk_fts WHERE rowid = ?", (chunk_id,))
            except sqlite3.OperationalError:
                pass  # 独立表模式无 rowid 删除差异
            conn.execute(
                "INSERT INTO knowledge_chunk_fts(rowid, content) VALUES (?, ?)",
                (chunk_id, _fts_tokenize(content)),
            )
            conn.commit()
        return True
    except sqlite3.Error as exc:
        logger.warning("FTS 写入失败 chunk=%s：%s", chunk_id, exc)
        return False


def delete_fts(chunk_id: int) -> bool:
    """FTS 索引删除。返回是否成功（失败不抛异常）。"""
    try:
        with vec_conn() as conn:
            try:
                conn.execute("DELETE FROM knowledge_chunk_fts WHERE rowid = ?", (chunk_id,))
                conn.commit()
            except sqlite3.OperationalError:
                pass
        return True
    except sqlite3.Error as exc:
        logger.warning("FTS 删除失败 chunk=%s：%s", chunk_id, exc)
        return False


def fts_match(match: str, k: int) -> list[int]:
    """FTS MATCH 查询，返回 chunk_id 列表（rag_retriever 使用）。"""
    with vec_conn() as conn:
        rows = conn.execute(
            "SELECT rowid FROM knowledge_chunk_fts WHERE knowledge_chunk_fts MATCH ? LIMIT ?",
            (match, k),
        ).fetchall()
        return [int(r[0]) for r in rows]


# ---- N16 身份证物理分库 API（identity_vec / identity_fts，与知识库完全隔离）----


def identity_upsert(chunk_id: int, embedding: list[float]) -> bool:
    """写入/更新一条身份证向量（chunk_id=identity_chunk.id）。失败不抛异常。"""
    try:
        with vec_conn() as conn:
            conn.execute("DELETE FROM identity_vec WHERE chunk_id = ?", (chunk_id,))
            conn.execute(
                "INSERT INTO identity_vec(embedding, chunk_id) VALUES (?, ?)",
                (_pack(embedding), chunk_id),
            )
            conn.commit()
        return True
    except sqlite3.Error as exc:
        logger.warning("身份证向量写入失败 chunk=%s：%s", chunk_id, exc)
        return False


def identity_delete(chunk_id: int) -> bool:
    """删除一条身份证向量与 FTS 索引。失败不抛异常。"""
    try:
        with vec_conn() as conn:
            conn.execute("DELETE FROM identity_vec WHERE chunk_id = ?", (chunk_id,))
            conn.commit()
        return identity_delete_fts(chunk_id)
    except sqlite3.Error as exc:
        logger.warning("身份证向量删除失败 chunk=%s：%s", chunk_id, exc)
        return False


def identity_knn(embedding: list[float], k: int = 10) -> list[tuple[int, float]]:
    """身份证向量 KNN。返回 [(chunk_id, distance)] 距离升序。"""
    try:
        with vec_conn() as conn:
            rows = conn.execute(
                "SELECT chunk_id, distance FROM identity_vec WHERE embedding MATCH ? AND k = ?",
                (_pack(embedding), int(k)),
            ).fetchall()
            return [(int(r[0]), float(r[1])) for r in rows]
    except sqlite3.OperationalError as exc:
        if "Dimension mismatch" in str(exc):
            raise RuntimeError(
                "身份证向量维度不一致：查询向量与 identity_vec 建表维度不同——"
                "请到设置页「一键重建全库向量」后重试") from exc
        raise


def identity_add_fts(chunk_id: int, content: str) -> bool:
    """身份证 FTS 索引更新（jieba 预分词，与 add_fts 同口径）。"""
    try:
        with vec_conn() as conn:
            try:
                conn.execute("DELETE FROM identity_fts WHERE rowid = ?", (chunk_id,))
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO identity_fts(rowid, content) VALUES (?, ?)",
                (chunk_id, _fts_tokenize(content)),
            )
            conn.commit()
        return True
    except sqlite3.Error as exc:
        logger.warning("身份证 FTS 写入失败 chunk=%s：%s", chunk_id, exc)
        return False


def identity_delete_fts(chunk_id: int) -> bool:
    """身份证 FTS 索引删除。失败不抛异常。"""
    try:
        with vec_conn() as conn:
            try:
                conn.execute("DELETE FROM identity_fts WHERE rowid = ?", (chunk_id,))
                conn.commit()
            except sqlite3.OperationalError:
                pass
        return True
    except sqlite3.Error as exc:
        logger.warning("身份证 FTS 删除失败 chunk=%s：%s", chunk_id, exc)
        return False


def identity_fts_match(match: str, k: int) -> list[int]:
    """身份证 FTS MATCH 查询，返回 identity_chunk.id 列表。"""
    with vec_conn() as conn:
        rows = conn.execute(
            "SELECT rowid FROM identity_fts WHERE identity_fts MATCH ? LIMIT ?",
            (match, k),
        ).fetchall()
        return [int(r[0]) for r in rows]
