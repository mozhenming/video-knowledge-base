# -*- coding: utf-8 -*-
"""Tavily 官方搜索源（REST，需 key）。

文档口径（2026-10）：POST https://api.tavily.com/search
Header: Authorization: Bearer <key>；Body: {query, max_results, search_depth}。
有 key 时优先使用（任务书 2.2）。
"""
from __future__ import annotations

import logging

import httpx

from app.adapters.websearch.base import SearchProvider, WebResult

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0")


class TavilyProvider(SearchProvider):
    name = "tavily"

    def __init__(self, api_key: str = ""):
        self.api_key = (api_key or "").strip()

    def available(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        if not self.api_key:
            raise RuntimeError("Tavily 未配置 API Key")
        try:
            resp = httpx.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {self.api_key}",
                         "Content-Type": "application/json"},
                json={"query": query, "max_results": min(max(1, limit), 10),
                      "search_depth": "basic"},
                timeout=_TIMEOUT,
                trust_env=False,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Tavily 请求失败：{exc}") from exc
        if resp.status_code in (401, 403):
            raise RuntimeError("Tavily API Key 无效或无权限")
        if resp.status_code == 429:
            raise RuntimeError("Tavily 限流（429），稍后重试")
        if resp.status_code != 200:
            raise RuntimeError(f"Tavily 返回 HTTP {resp.status_code}")
        data = resp.json()
        out = []
        for it in (data.get("results") or [])[:limit]:
            url = it.get("url") or ""
            title = it.get("title") or url[:60]
            if url:
                out.append(WebResult(
                    title=title, url=url,
                    summary=(it.get("content") or "")[:300],
                    source=self.name, type="web",
                ))
        if not out:
            raise RuntimeError("Tavily 返回 0 条结果")
        return out
