# -*- coding: utf-8 -*-
"""
B站适配器空壳（PRD R16 Won't）

职责：按 PlatformAdapter 接口预留占位，全部方法抛 NotImplementedError。
为什么保留空壳：证明适配器可插拔架构（PRD 8 可维护性），后续接入只需实现本类。
"""
from __future__ import annotations

from app.adapters.base import CollectsFolder, PlatformAdapter, RawVideo


class BilibiliAdapter(PlatformAdapter):
    """B站适配器（未实现——本期不做，见 PRD 2.2 R16）。"""

    platform = "bilibili"

    async def list_collects(self) -> list[CollectsFolder]:
        raise NotImplementedError("B站适配器本期不实现（PRD R16：仅预留接口）")

    async def iter_collect_videos(self, collects_id: str, max_cursor: int = 0, count: int = 10):
        raise NotImplementedError("B站适配器本期不实现（PRD R16：仅预留接口）")

    async def get_video_detail(self, aweme_id: str) -> RawVideo | None:
        raise NotImplementedError("B站适配器本期不实现（PRD R16：仅预留接口）")

    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15):
        raise NotImplementedError("B站适配器本期不实现（PRD R16：仅预留接口）")

    def validate_cookie(self) -> bool:
        raise NotImplementedError("B站适配器本期不实现（PRD R16：仅预留接口）")
