"""Exa 官方搜索源（v1.7.0 借鉴三件：免费额度入降级链）。

文档口径（2026-11）：POST https://api.exa.ai/search
Header: x-api-key: <key>；Body: {query, numResults, type:"auto"}。
返回 results[{title,url,text,...}]——text 即摘要。
免费额度注册即送（约 $10），按次计费；有 key 时排 Tavily/AnySearch 之后兜底。
"""
from __future__ import annotations

import logging

import httpx

from app.adapters.websearch.base import SearchProvider, WebResult

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0


class ExaProvider(SearchProvider):
    name = "exa"

    def __init__(self, api_key: str = ""):
        self.api_key = (api_key or "").strip()

    def available(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, limit: int = 10) -> list[WebResult]:
        if not self.api_key:
            raise RuntimeError("Exa 未配置 API Key")
        try:
            resp = httpx.post(
                "https://api.exa.ai/search",
                headers={"x-api-key": self.api_key, "Content-Type": "application/json"},
                json={"query": query, "numResults": min(max(1, limit), 10),
                      "type": "auto", "contents": {"text": {"maxCharacters": 300}}},
                timeout=_TIMEOUT, trust_env=False)
            if resp.status_code in (401, 402, 403):
                raise RuntimeError(f"Exa Key 无效或额度不足（HTTP {resp.status_code}）")
            if resp.status_code != 200:
                raise RuntimeError(f"Exa HTTP {resp.status_code}：{resp.text[:100]}")
            out: list[WebResult] = []
            for it in (resp.json() or {}).get("results") or []:
                url = it.get("url") or ""
                if not url:
                    continue
                out.append(WebResult(
                    title=(it.get("title") or url)[:100],
                    url=url,
                    summary=((it.get("text") or it.get("summary") or "")[:300]),
                    source="exa",
                    type="web",
                ))
            if not out:
                raise RuntimeError("Exa 未解析出有效结果")
            return out
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Exa 请求失败：{str(exc)[:80]}") from exc
