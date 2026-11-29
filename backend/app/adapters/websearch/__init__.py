# -*- coding: utf-8 -*-
"""联网搜索适配层（v11 任务二）：统一 WebResult/SearchProvider 契约。

入口见 registry.search_web / registry.search_github；选型见 docs/联网搜索选型评估.md。
"""
from app.adapters.websearch.base import SearchProvider, WebResult

__all__ = ["SearchProvider", "WebResult"]
