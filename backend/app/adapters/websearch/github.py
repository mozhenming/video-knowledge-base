# -*- coding: utf-8 -*-
"""GitHub 开源项目专项源（Search API，免 key 可用，可选 Token 提额）。

用法（任务书 2.2）：按自然语言需求匹配开源项目——GET /search/repositories
sort=stars；top 3-5 项再取 README 前 500 字作摘要；结果 type=repo 独立分区展示。
api.github.com 国内一般可直连（trust_env=False 不走代理，避免代理出口被 GitHub 风控）。
"""
from __future__ import annotations

import logging

import httpx

from app.adapters.websearch.base import SearchProvider, WebResult
from app.utils.cache import TtlCache

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0
_API = "https://api.github.com"
_UA = "video-knowledge-base/1.0 (local app)"

# README 摘要内存缓存（repo_full_name -> digest）；同一会话内不重复拉
# 20261111 审计修复：裸 dict 换 TtlCache——原过期条目永不删除+容量无上限（无界增长）
_CACHE_TTL = 3600
_readme_cache = TtlCache(ttl=_CACHE_TTL, maxsize=256)


class GitHubProvider(SearchProvider):
    name = "github"

    def __init__(self, token: str = ""):
        self.token = (token or "").strip()

    def available(self) -> bool:
        return True  # 免 key 可用

    def _headers(self) -> dict:
        h = {"Accept": "application/vnd.github+json", "User-Agent": _UA}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def search(self, query: str, limit: int = 5) -> list[WebResult]:
        # GitHub 对中文词命中极差：先取查询中的 ASCII 词（英文专名/工具名），
        # 0 条再用原句重试（都 0 则如实报无结果）
        import re as _re

        def _try(q: str) -> list:
            try:
                resp = httpx.get(
                    f"{_API}/search/repositories",
                    params={"q": q, "sort": "stars", "order": "desc",
                            "per_page": min(max(1, limit), 5)},
                    headers=self._headers(), timeout=_TIMEOUT, trust_env=False,
                )
            except httpx.HTTPError as exc:
                raise RuntimeError(f"GitHub 请求失败（可能网络不通）：{exc}") from exc
            if resp.status_code in (401, 403):
                raise RuntimeError("GitHub Token 无效或触发限流（匿名 10 次/分钟）")
            if resp.status_code != 200:
                raise RuntimeError(f"GitHub 返回 HTTP {resp.status_code}")
            return (resp.json().get("items")) or []

        ascii_terms = " ".join(_re.findall(r"[A-Za-z0-9+#._-]{2,}", query)[:6])
        items = _try(ascii_terms) if ascii_terms and ascii_terms != query else []
        if not items and query.strip():
            items = _try(query.strip())
        out = []
        for idx, it in enumerate(items[:limit]):
            full_name = it.get("full_name") or ""
            if not full_name:
                continue
            out.append(WebResult(
                title=full_name,
                url=it.get("html_url") or f"https://github.com/{full_name}",
                summary=(it.get("description") or "")[:300],
                source=self.name, type="repo",
                stars=it.get("stargazers_count"),
                language=it.get("language"),
                readme_digest=self._readme_digest(full_name, rank=idx),
                extra={"topics": it.get("topics") or []},
            ))
        if not out:
            raise RuntimeError("GitHub 返回 0 条结果")
        return out

    def _readme_digest(self, full_name: str, rank: int = 0, max_chars: int = 500) -> str:
        """仅对前 3 个项目拉 README 摘要（限速保护）；失败静默返回空。"""
        cached = _readme_cache.get(full_name)
        if cached is not None:
            return cached
        if rank >= 3:
            return ""
        try:
            r = httpx.get(f"{_API}/repos/{full_name}/readme",
                          headers={**self._headers(),
                                   "Accept": "application/vnd.github.raw+json"},
                          timeout=_TIMEOUT, trust_env=False)
            if r.status_code == 200:
                text = r.text[:max_chars].strip()
            else:
                text = ""
        except httpx.HTTPError:
            text = ""
        _readme_cache.set(full_name, text)
        return text
