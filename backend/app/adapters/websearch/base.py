# -*- coding: utf-8 -*-
"""联网搜索适配层基础契约（v11 任务二）。

统一接口：search(query, limit) -> list[WebResult]——上层（registry/search_pipeline）
不感知各源协议差异；有 key 走官方源，无 key 免费兜底，失败自动切换。
选型结论见 docs/联网搜索选型评估.md（方案 A：后端适配层，非 MCP 客户端）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class WebResult:
    """统一搜索结果（网页 / 开源项目）。"""

    title: str
    url: str
    summary: str = ""
    source: str = ""          # 来源标识：tavily / anysearch / bing / sogou / github
    type: str = "web"         # web=网页 / repo=开源项目
    # 开源项目附加字段（type=repo 时有意义）
    stars: int | None = None
    language: str | None = None
    readme_digest: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "summary": self.summary,
            "source": self.source,
            "type": self.type,
            "stars": self.stars,
            "language": self.language,
            "readme_digest": self.readme_digest,
        }


class SearchProvider:
    """搜索源抽象：实现 available() 与 search()。

    约束（任务书 2.6 容错与降级）：
    - search() 内部自行 try/except，失败抛 RuntimeError（中文原因），绝不返回编造结果
    - 每源必须设超时（httpx timeout），防整链卡死
    """

    name: str = "base"

    def available(self) -> bool:
        """该源当前是否可用（如：已配置 key / 依赖就绪）。"""
        raise NotImplementedError

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        raise NotImplementedError
