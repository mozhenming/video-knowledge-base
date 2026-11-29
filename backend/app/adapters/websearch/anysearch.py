# -*- coding: utf-8 -*-
"""AnySearch 官方搜索源（REST；key 选填，留空走匿名）。

按官方接入文档（2026-10-26，用户提供）实现：
- POST {baseUrl}/v1/search  Body: {query, max_results(1-10), zone:"cn"|"intl", language}
- 认证：Authorization: Bearer <key>；key 为空时匿名（不发该头，按 IP 限流）
- 成功 code==0 取 data.results[]（title/url/snippet/content）
- 带 key 返回 401/403 → 明确报 key 无效（不静默降级匿名）；429 退避重试；502 有限重试
- request_id 记日志便于排查；402 匿名额度自动注册的凭据绝不落日志
"""
from __future__ import annotations

import logging
import time

import httpx

from app.adapters.websearch.base import SearchProvider, WebResult

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0
_DEFAULT_BASE = "https://api.anysearch.com"


class AnySearchProvider(SearchProvider):
    name = "anysearch"

    def __init__(self, api_key: str = "", base_url: str = ""):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/") or _DEFAULT_BASE

    def available(self) -> bool:
        return True  # 匿名也可用（按 IP 限流），恒可用

    def _post(self, payload: dict) -> httpx.Response:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return httpx.post(f"{self.base_url}/v1/search", headers=headers,
                          json=payload, timeout=_TIMEOUT, trust_env=False)

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        payload = {"query": query, "max_results": min(max(1, limit), 10), "zone": "cn"}
        last_err = ""
        # 429 指数退避 ×2、502 有限重试 ×1（文档口径）
        for attempt in range(3):
            try:
                resp = self._post(payload)
            except httpx.HTTPError as exc:
                raise RuntimeError(f"AnySearch 请求失败：{exc}") from exc
            if resp.status_code == 200:
                break
            if resp.status_code == 429 and attempt < 2:
                last_err = "AnySearch 限流（429）"
                time.sleep(1.5 * (2 ** attempt))
                continue
            if resp.status_code == 502 and attempt < 1:
                last_err = "AnySearch 上游不可用（502）"
                time.sleep(1.0)
                continue
            if resp.status_code in (401, 403):
                raise RuntimeError("AnySearch API Key 无效或无权限——请在设置中更正或留空走匿名")
            if resp.status_code == 402:
                raise RuntimeError("AnySearch 额度耗尽（402）——可配置 Key 后重试")
            raise RuntimeError(f"AnySearch 返回 HTTP {resp.status_code}")
        else:
            raise RuntimeError(last_err or "AnySearch 重试次数用尽")

        body = resp.json()
        rid = body.get("request_id") or resp.headers.get("X-Request-ID") or ""
        if body.get("code") != 0:
            raise RuntimeError(f"AnySearch 业务失败：{str(body.get('message'))[:80]}")
        if rid:
            logger.info("AnySearch request_id=%s", rid)
        results = ((body.get("data") or {}).get("results")) or []
        out = []
        for it in results[:limit]:
            url = it.get("url") or ""
            title = it.get("title") or url[:60]
            summary = (it.get("snippet") or it.get("content") or "")[:300]
            if url:
                out.append(WebResult(title=title, url=url, summary=summary,
                                     source=self.name, type="web"))
        if not out:
            raise RuntimeError("AnySearch 返回 0 条结果")
        return out
