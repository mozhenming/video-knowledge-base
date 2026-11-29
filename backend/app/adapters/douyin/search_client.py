# -*- coding: utf-8 -*-
"""
抖音站内搜索客户端（自实现）

职责：调用 /aweme/v1/web/general/search/single/ 实现功能2 关键词搜索。
为什么自实现：M0 核实 f2 0.0.1.7 抖音 handler 无现成 search 方法（仅 TikTok 有），
     但端点常量 POST_SEARCH、model PostSearch 与 ABogusManager 签名器均存在——
     本模块自行「签名 + 底层 GET」完成请求。
v5 bug2 修复：DouyinCrawler 必须传 dict（旧代码传 cookie 字符串直接抛
     'str' object has no attribute 'get'）；请求前必须经 ABogusManager 签名
     （裸端点会被风控拒绝）；crawler 改为一次性实例（f2 内部 AsyncClient
     绑定首次事件循环，上层每次 asyncio.run 不能复用）。
真实响应结构待 V5 用户 Cookie 实测收敛（字段候选键见 mapper.parse_search_list）。
"""
from __future__ import annotations

import logging

from app.adapters.base import RawVideo
from app.adapters.douyin.client import douyin_ua
from app.adapters.douyin.mapper import parse_search_list

logger = logging.getLogger(__name__)


async def search_posts(cookie: str, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
    """站内搜索一页（带 a_bogus 签名）。

    参数：cookie — 登录 Cookie
          keyword — 搜索关键词（短词组效果佳）
          offset — 分页偏移
          count — 每页条数
    返回：RawVideo 列表
    异常：CookieInvalidError — crawler 初始化失败
          RuntimeError — 签名/请求失败
    """
    from app.adapters.douyin.client import _argus_headers, _no_socks_env

    kwargs = {
        "headers": _argus_headers(cookie),  # Argus 网关补头（评审：搜索通道此前漏补）
        "cookie": cookie,
        "proxies": {"http://": None, "https://": None},
    }
    with _no_socks_env():
        # import 必须在代理屏蔽内：f2 model.py 模块级会请求 msToken（trust_env 读 SOCKS 会炸）
        from f2.apps.douyin.api import DouyinAPIEndpoints as dyendpoint
        from f2.apps.douyin.crawler import DouyinCrawler
        from f2.apps.douyin.model import PostSearch
        from f2.apps.douyin.utils import ABogusManager

        try:
            crawler = DouyinCrawler(kwargs)
        except Exception as exc:
            from app.utils.result import CookieInvalidError

            raise CookieInvalidError(f"采集器初始化失败（请检查 Cookie 配置）：{exc}") from exc

        try:
            params = PostSearch(keyword=keyword, offset=offset, count=count, filter_selected="")
            # PostSearch 全字段 dump 会带 BaseRequestModel 的公共默认参数（aid/设备参数等），
            # 与浏览器请求一致；签名必须覆盖全部 query 参数
            endpoint = ABogusManager.model_2_endpoint(douyin_ua(), dyendpoint.POST_SEARCH, params.model_dump())
            logger.debug("搜索请求端点：%s", endpoint[:120])
            # get_fetch_data 返回原始 Response，须经 parse_json 解析为 dict
            # （v5 全量测试发现：直接把 Response 传给 parse_search_list 会报
            #   'Response' object has no attribute 'get'）
            response = await crawler.get_fetch_data(endpoint)
            resp = crawler.parse_json(response)
            return parse_search_list(resp)
        finally:
            try:
                await crawler.aclient.aclose()
            except Exception:
                pass
