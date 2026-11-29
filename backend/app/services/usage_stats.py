"""卸载/覆盖影响面统计（v1.8.6 安装器生命周期）。

职责：给安装器卸载三选的「全部删除」二次确认提供实数（N 条视频、M 篇知识页）——
     数字必须来自查库统计，不许写死（拓展计划风险口径）。
上下游：launcher.py --stats-json 调用；packaging/vkb_setup.iss 卸载确认弹窗读取。

只读轻量实现：直接 sqlite3 只读查询，不建 Flask 应用（卸载场景要快、零副作用）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

def count_library_items(db_path: Path) -> dict:
    """只读统计库内视频/知识页数量（表不存在/库缺失按 0 计）。

    口径与业务列表一致：视频 = video_card 中 is_note=0 且未软删；
    知识页 = wiki_page 全量（知识页无软删列）。
    """
    counts = {"videos": 0, "pages": 0}
    if not db_path or not Path(db_path).exists():
        return counts
    try:
        # mode=ro：只读打开，绝不触发 WAL 写回（卸载/覆盖场景零副作用）
        uri = f"file:{Path(db_path).as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3)
        try:
            try:
                counts["videos"] = conn.execute(
                    "SELECT COUNT(*) FROM video_card WHERE is_note=0 AND deleted_at IS NULL"
                ).fetchone()[0]
            except sqlite3.OperationalError:  # 表不存在（空库/新库）
                logger.debug("usage_stats videos 计数跳过（表不存在）")
            try:
                counts["pages"] = conn.execute(
                    "SELECT COUNT(*) FROM wiki_page"
                ).fetchone()[0]
            except sqlite3.OperationalError:
                logger.debug("usage_stats pages 计数跳过（表不存在）")
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("usage_stats 库损坏按 0 计（确认弹窗仍可显示）")
    return counts


def write_stats_json(out_path: Path, db_path: Path, data_root: Path | None = None) -> dict:
    """统计并写 JSON 文件（windowed exe 无 stdout，安装器读文件取数）。

    data_root 一并写入：Inno Pascal 解析 vkb.config.json 的中文路径不可靠，
    由 exe 自报解析结果（卸载/覆盖按真实数据根清理，绝不漏删自定义目录）。
    """
    counts = count_library_items(db_path)
    if data_root is not None:
        counts["data_root"] = str(Path(data_root))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # ensure_ascii=True：整文件纯 ASCII（中文路径转 \uXXXX）——
    # Inno Pascal 读文件零编码歧义，再按 \uXXXX 手动解码还原路径
    out_path.write_text(json.dumps(counts, ensure_ascii=True), encoding="ascii")
    return counts
