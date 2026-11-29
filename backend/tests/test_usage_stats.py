# -*- coding: utf-8 -*-
"""v1.8.6 安装器生命周期：卸载/覆盖影响面统计测试。

覆盖：
- count_library_items 口径：视频（is_note=0 且未软删）/知识页（wiki_page 全量）
- 软删/笔记不计入视频数；表缺失/库缺失按 0 计不抛
- write_stats_json 写文件内容可被 JSON 解析（Inno 卸载器消费契约）
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.services.usage_stats import count_library_items, write_stats_json


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE video_card (
            id INTEGER PRIMARY KEY, is_note INTEGER DEFAULT 0, deleted_at TEXT
        );
        CREATE TABLE wiki_page (id INTEGER PRIMARY KEY);
        INSERT INTO video_card (id, is_note, deleted_at) VALUES (1, 0, NULL);
        INSERT INTO video_card (id, is_note, deleted_at) VALUES (2, 0, NULL);
        INSERT INTO video_card (id, is_note, deleted_at) VALUES (3, 1, NULL);  -- 笔记不算视频
        INSERT INTO video_card (id, is_note, deleted_at) VALUES (4, 0, '2026-01-01');  -- 软删不算
        INSERT INTO wiki_page (id) VALUES (10);
        INSERT INTO wiki_page (id) VALUES (11);
        INSERT INTO wiki_page (id) VALUES (12);
        """
    )
    conn.commit()
    conn.close()


def test_count_library_items_scope(tmp_path):
    """视频=2（软删/笔记剔除）；知识页=3。"""
    db = tmp_path / "vkb.db"
    _make_db(db)
    counts = count_library_items(db)
    assert counts == {"videos": 2, "pages": 3}


def test_count_missing_db_and_tables(tmp_path):
    """库缺失/表缺失按 0 计不抛（卸载确认弹窗不因统计失败缺失）。"""
    assert count_library_items(tmp_path / "nope.db") == {"videos": 0, "pages": 0}

    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert count_library_items(empty) == {"videos": 0, "pages": 0}


def test_write_stats_json_contract(tmp_path):
    """写 JSON 文件：UTF-8 可解析、含 videos/pages 两键（Inno 读文件取数契约）。

    data_root 一并自报（v1.8.6）：Inno Pascal 解析中文路径不可靠，
    exe 自报解析后的数据根供卸载/覆盖按真实位置清理。
    """
    db = tmp_path / "vkb.db"
    _make_db(db)
    out = tmp_path / "sub" / "stats.json"
    result = write_stats_json(out, db, data_root=tmp_path)
    assert result["videos"] == 2 and result["pages"] == 3
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["videos"] == 2 and loaded["pages"] == 3
    assert loaded["data_root"] == str(tmp_path)
