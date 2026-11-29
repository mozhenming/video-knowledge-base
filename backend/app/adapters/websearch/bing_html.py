# -*- coding: utf-8 -*-
"""免费网页搜索兜底源：cn.bing.com 直连（bs4 解析），Sogou 备用。

选型（docs/联网搜索选型评估.md）：free-search-mcp 实测依赖 150MB+ 被否决，
免费源采用 httpx+BeautifulSoup4 直连——2026-10-26 无代理实测 bing/sogou 均可解析。
约束（任务书）：控制频率、加超时与缓存，避免高频触发风控。
"""
from __future__ import annotations

import logging
import random
import re
import time

import httpx
from bs4 import BeautifulSoup

from app.adapters.websearch.base import SearchProvider, WebResult
from app.utils.cache import TtlCache

logger = logging.getLogger(__name__)

_TIMEOUT = 8.0
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0")

# 结果缓存（query+engine 维度，TTL 10 分钟）+ 全局最小请求间隔（免费源限频）
# 20261111 审计修复：裸 dict 换 TtlCache——原过期条目永不删除+容量无上限（无界增长）
_CACHE_TTL = 600
_result_cache = TtlCache(ttl=_CACHE_TTL, maxsize=256)
_MIN_INTERVAL = 1.5
_last_request_ts = 0.0


def _throttle() -> None:
    """免费源全局限频：两次请求之间至少间隔 _MIN_INTERVAL 秒（含随机抖动）。"""
    global _last_request_ts
    wait = _last_request_ts + _MIN_INTERVAL + random.uniform(0, 0.5) - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_request_ts = time.time()


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


class BingHtmlProvider(SearchProvider):
    """cn.bing.com 网页版直连（免费、无需注册、国内可直连）。"""

    name = "bing"

    def available(self) -> bool:
        return True

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        cache_key = f"bing:{query}:{limit}"
        cached = _result_cache.get(cache_key)
        if cached is not None:
            return cached
        _throttle()
        try:
            resp = httpx.get(
                "https://cn.bing.com/search",
                params={"q": query, "count": str(max(5, limit))},
                headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"},
                timeout=_TIMEOUT, trust_env=False, follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Bing 请求失败：{exc}") from exc
        if resp.status_code != 200:
            raise RuntimeError(f"Bing 返回 HTTP {resp.status_code}")
        soup = BeautifulSoup(resp.text, "html.parser")
        out: list[WebResult] = []
        seen: set[str] = set()
        for li in soup.select("li.b_algo"):
            a = li.select_one("h2 a")
            if a is None:
                continue
            url = a.get("href") or ""
            if not url.startswith("http") or url in seen:
                continue
            seen.add(url)
            p = li.select_one(".b_caption p, p")
            out.append(WebResult(
                title=_clean(a.get_text())[:100],
                url=url,
                summary=_clean(p.get_text() if p else "")[:300],
                source=self.name, type="web",
            ))
            if len(out) >= limit:
                break
        if not out:
            raise RuntimeError("Bing 解析到 0 条结果（页面结构可能变化或被风控）")
        _result_cache.set(cache_key, out)
        return out


class SogouHtmlProvider(SearchProvider):
    """搜狗网页版直连（Bing 失败时的第二免费兜底）。"""

    name = "sogou"

    def available(self) -> bool:
        return True

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        cache_key = f"sogou:{query}:{limit}"
        cached = _result_cache.get(cache_key)
        if cached is not None:
            return cached
        _throttle()
        try:
            resp = httpx.get(
                "https://www.sogou.com/web",
                params={"query": query},
                headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"},
                timeout=_TIMEOUT, trust_env=False, follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Sogou 请求失败：{exc}") from exc
        if resp.status_code != 200:
            raise RuntimeError(f"Sogou 返回 HTTP {resp.status_code}")
        soup = BeautifulSoup(resp.text, "html.parser")
        out: list[WebResult] = []
        seen: set[str] = set()
        for a in soup.select(".vrwrap .vr-title a, .results .vr-title a"):
            href = a.get("href") or ""
            if not href or href.startswith("javascript"):
                continue
            url = href if href.startswith("http") else f"https://www.sogou.com{href}"
            if url in seen:
                continue
            seen.add(url)
            out.append(WebResult(
                title=_clean(a.get_text())[:100],
                url=url,
                summary="",  # 搜狗摘要节点层级不稳，仅给标题+链接
                source=self.name, type="web",
            ))
            if len(out) >= limit:
                break
        if not out:
            raise RuntimeError("Sogou 解析到 0 条结果")
        _result_cache.set(cache_key, out)
        return out
