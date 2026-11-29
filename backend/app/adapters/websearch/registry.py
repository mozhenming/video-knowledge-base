# -*- coding: utf-8 -*-
"""联网搜索源注册表（统一入口 + 降级链 + 容错）。

上层唯一接口：search(query, sources, limit, include_github)
- auto 模式：有 key 官方源（Tavily→AnySearch）→ Bing → Sogou，失败自动切换
- manual 模式：按用户勾选顺序尝试，失败切换下一个
- GitHub 独立通道（技术需求找开源项目），不计入网页降级链
返回：(pages, repos, engines_used, degrade_notes)——绝不让整个搜索失败、不编造结果。

设置键依赖（settings_service）：tavily_api_key / anysearch_api_key /
anysearch_base_url / github_token / search_source_mode / search_manual_sources。
"""
from __future__ import annotations

import logging

from app.adapters.websearch.base import SearchProvider, WebResult
from app.adapters.websearch.bing_html import BingHtmlProvider, SogouHtmlProvider

logger = logging.getLogger(__name__)

# 网页源自动模式顺序（有 key 的官方源在前，运行时按 available() 过滤）
_AUTO_CHAIN = ["tavily", "anysearch", "exa", "bing", "sogou"]  # v1.7.0：Exa 免费额度入链
_SOURCE_LABELS = {
    "tavily": "Tavily", "anysearch": "AnySearch", "exa": "Exa（免费额度）",
    "bing": "Bing（免费）", "sogou": "搜狗（免费）", "github": "GitHub",
}


def _build_providers() -> dict[str, SearchProvider]:
    """按当前设置构造各源实例（惰性读设置，失败按未配置处理）。"""
    from app.services import settings_service
    from app.adapters.websearch.tavily import TavilyProvider
    from app.adapters.websearch.anysearch import AnySearchProvider
    from app.adapters.websearch.exa import ExaProvider
    from app.adapters.websearch.github import GitHubProvider

    def _secret(key: str) -> str:
        try:
            return settings_service.get(key, "")
        except Exception:
            return ""

    def _plain(key: str, default: str = "") -> str:
        try:
            return settings_service.get(key, default)
        except Exception:
            return default

    return {
        "tavily": TavilyProvider(api_key=_secret("tavily_api_key")),
        "anysearch": AnySearchProvider(api_key=_secret("anysearch_api_key"),
                                       base_url=_plain("anysearch_base_url")),
        "exa": ExaProvider(api_key=_secret("exa_api_key")),
        "bing": BingHtmlProvider(),
        "sogou": SogouHtmlProvider(),
        "github": GitHubProvider(token=_secret("github_token")),
    }


def search_web(query: str, limit: int = 10, source_mode: str = "auto",
               manual_sources: list[str] | None = None) -> tuple[list[WebResult], list[str], list[str]]:
    """网页搜索（含降级链）。返回 (results, engines_used, degrade_notes)。"""
    providers = _build_providers()
    if source_mode == "manual" and manual_sources:
        chain = [s for s in manual_sources if s in ("tavily", "anysearch", "bing", "sogou")]
    else:
        chain = [s for s in _AUTO_CHAIN if providers[s].available()]

    notes: list[str] = []
    tried: list[str] = []
    for name in chain:
        tried.append(name)
        try:
            results = providers[name].search(query, limit)
            logger.info("联网搜索[%s] 命中 %s 条（query=%s）", name, len(results), query[:30])
            return results, [name], notes
        except Exception as exc:
            msg = str(exc)
            logger.warning("联网搜索[%s] 失败：%s", name, msg)
            notes.append(f"{_SOURCE_LABELS.get(name, name)}：{msg}——已自动切换下一来源")
            # key 无效类错误补一条更明确的指引
            if "Key 无效" in msg:
                notes.append("可在「设置 → 高级设置 → 联网搜索增强」更正 Key，或留空使用免费源")
    # 全部失败：如实返回空（不编造），notes 已记录原因
    notes.append("所有联网搜索源均失败——请检查网络或稍后重试")
    return [], tried, notes


def search_github(query: str, limit: int = 5) -> tuple[list[WebResult], list[str]]:
    """GitHub 开源项目搜索（独立通道）。返回 (repos, notes)。"""
    providers = _build_providers()
    notes: list[str] = []
    try:
        repos = providers["github"].search(query, limit)
        return repos, notes
    except Exception as exc:
        logger.warning("GitHub 搜索失败：%s", exc)
        return [], [f"GitHub 项目搜索失败：{exc}"]
