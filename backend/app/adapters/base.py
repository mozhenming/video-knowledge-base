# -*- coding: utf-8 -*-
"""
平台适配器抽象接口

职责：定义跨平台统一的采集接口契约（PRD 8 可维护性：适配器可插拔）。
     B站等平台后续按此接口新增实现即可接入（本期仅空壳 stub）。
上下游：api/tasks 与 services 只依赖本抽象，不直接 import 具体平台实现。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class CollectsFolder:
    """收藏夹分组（统一 DTO）。"""

    collects_id: str
    name: str
    total_number: int = 0
    cover_url: str = ""


@dataclass
class RawVideo:
    """原始视频条目（统一 DTO，mapper 再转视频身份证）。"""

    aweme_id: str
    title: str = ""
    desc_text: str = ""
    author_nickname: str = ""
    sec_uid: str = ""
    video_url: str = ""
    cover_remote_url: str = ""
    platform_ai_summary: str = ""
    subtitle_text: str = ""
    # 字幕/ASR 时间轴：[{"text": str, "start_ms": int, "end_ms": int}]
    # 空列表=平台/引擎不提供时间轴（如 SenseVoice 单段输出）
    subtitle_segments: list[dict] = field(default_factory=list)
    digg_count: int | None = None
    collect_count: int | None = None
    comment_count: int | None = None
    play_count: int | None = None
    share_count: int | None = None
    duration_ms: int | None = None
    publish_time: object = None  # datetime | None
    extra: dict = field(default_factory=dict)


class PlatformAdapter(ABC):
    """平台适配器抽象基类。"""

    platform: str = "unknown"

    @abstractmethod
    async def list_collects(self) -> list[CollectsFolder]:
        """列出全部收藏夹（登录态）。"""

    @abstractmethod
    async def iter_collect_videos(
        self, collects_id: str, max_cursor: int = 0, count: int = 10
    ) -> tuple[list[RawVideo], dict]:
        """翻页拉取收藏夹视频。

        返回：(本页视频列表, {"has_more": bool, "max_cursor": int})
        """

    @abstractmethod
    async def get_video_detail(self, aweme_id: str) -> RawVideo | None:
        """单视频详情（兜底入库）。"""

    @abstractmethod
    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
        """站内搜索（功能2）。"""

    @abstractmethod
    def validate_cookie(self) -> bool:
        """校验登录态有效性。"""
