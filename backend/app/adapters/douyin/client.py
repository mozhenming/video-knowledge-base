# -*- coding: utf-8 -*-
"""
抖音客户端（f2 薄封装 + Mock 统一入口）

职责：对上层暴露 async 采集接口；真实模式复用 f2 的 DouyinCrawler 与 model
     （M0 已核实方法与端点），Mock 模式转发 mock_data——上层无感切换。
安全：限流/退避唯一入口在此（页间随机延时、失败指数退避、连续失败中止），
     collector 不直接 sleep（PRD：签名/限流集中在适配层）。
为什么薄封装不走 DouyinHandler：Handler 绑定了交互式选夹/落盘下载/通知等
     与本产品无关的逻辑；我们只要数据，不要下载（PRD 不做视频下载）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from contextlib import contextmanager

from app.adapters.base import CollectsFolder, RawVideo
from app.adapters.douyin import mock_data
from app.adapters.douyin.mapper import parse_collect_videos, parse_detail, parse_search_list
from app.utils.result import CookieInvalidError

logger = logging.getLogger(__name__)

MAX_CONSECUTIVE_FAILURES = 3  # 连续失败上限：达到即中止任务（防风控，PRD 5.2.3）
BACKOFF_BASE = 30.0  # 13 指数退避基数（秒）：第 n 次失败等待 30s→60s→120s（封顶 120s）
REQUEST_HARD_TIMEOUT = 120.0  # v1.7.0 终测修复：单次请求硬超时护栏——f2 crawler 在风控
                              # 静默黑洞时会挂起（无响应也不抛错），原 _request_with_backoff
                              # 只兜「失败」不兜「挂起」，实测整夹采集线程挂死 30+ 分钟；
                              # wait_for 超时转失败 → 走既有退避→3 次中止 → 任务可续采

# 兜底 UA：f2 配置读取失败时使用（与 a_bogus 指纹的 Edge 系保持同版本）
_FALLBACK_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)


def _argus_headers(cookie: str = "") -> dict:
    """Argus 网关请求头（2026-08 抖音边缘网关对登录态列表/详情接口前置校验）。

    根因与签名无关（f2 issue #443 / MediaCrawler commit 380b426 实证 403→200）：
    - uifid：取 cookie 的 UIFID/UIFID_TEMP 值——网关校验存在性，值会轮换，随 cookie 保鲜；
    - x-tt-argus：当前网关不校验取值，传 "1" 即可；网关真校验后换
      「页面内 fetch 自签」路线（调研定案，别追逆向）。

    缺头症状：403 +「Blocked by ArgusSecurityPlugin Uifid/Signature Not Found」。
    """
    headers = {
        "User-Agent": douyin_ua(),
        "Referer": "https://www.douyin.com/",
        "x-tt-argus": "1",
    }
    m = re.search(r"(?:^|;\s*)UIFID(?:_TEMP)?=([^;]+)", cookie or "", re.I)
    if m:
        val = m.group(1).strip()
        # 值域校验（安全评审 L1）：被污染的 Cookie 含控制字符会炸 httpx headers——
        # 只带可见 ASCII 且长度合理的值（网关只校验存在性，宁缺勿滥）
        if re.fullmatch(r"[\x21-\x7e]{1,512}", val):
            headers["uifid"] = val
        else:
            logger.warning("UIFID 值含非法字符已跳过（Cookie 可能被污染，建议重存登录态）")
    return headers


def douyin_ua() -> str:
    """请求 UA：优先取 f2 配置的 UA，与 a_bogus 签名指纹（BrowserFpGen Edge）同源——
    签名 UA 与请求头 UA 不一致是 403 风控的常见诱因。"""
    try:
        from f2.apps.douyin.utils import ClientConfManager

        ua = ClientConfManager.user_agent()
        if ua:
            return ua
    except Exception:
        pass
    return _FALLBACK_UA

# SOCKS 形态代理变量：f2 内部 httpx transport trust_env 读到 socks5:// 会因
# 缺 socksio 包直接 ImportError（用户 v2rayN 全局 ALL_PROXY 必现）。
_SOCKS_ENV_KEYS = ("ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy")


@contextmanager
def _no_socks_env():
    """请求窗口内临时屏蔽 SOCKS 形态代理变量，退出即恢复。

    为什么只屏蔽 socks 形态：http(s):// 代理 httpx 原生支持且与用户浏览器
    走代理访问抖音的行为一致，保留；socks5:// 会让 f2 依赖的 httpx 直接崩。
    注意：os.environ 是进程级——清空窗口内其他线程的直连请求不受影响，
    仅依赖 SOCKS 代理的请求会短暂直连（抖音与常用 LLM 端点均为国内可直连）。
    """
    saved: dict[str, str] = {}
    for k in _SOCKS_ENV_KEYS:
        v = os.environ.get(k)
        if v and v.lower().startswith("socks"):
            saved[k] = v
            os.environ.pop(k, None)
    try:
        yield
    finally:
        for k, v in saved.items():
            os.environ[k] = v


class CollectAborted(Exception):
    """连续失败中止（携带中文原因，任务状态置 failed）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class DouyinClient:
    """抖音采集客户端。"""

    def __init__(
        self,
        cookie: str = "",
        delay: tuple[float, float] = (1.5, 3.5),
        mock: bool = False,
    ):
        """初始化。

        参数：cookie — 登录 Cookie（mock 可空）
              delay — 页间随机延时范围（秒）
              mock — True 时用模拟数据（无 Cookie 演示）
        """
        self.cookie = cookie
        self.delay = delay
        self.mock = mock
        self._consecutive_failures = 0

    # ---- 内部：限流与退避（唯一入口）----

    async def _rate_limit(self) -> None:
        """页间随机延时（串行低并发防风控）。"""
        if self.mock:
            await asyncio.sleep(0.01)  # mock 极短延时，测试秒级跑完
            return
        await asyncio.sleep(random.uniform(*self.delay))

    async def _request_with_backoff(self, fn, *args, **kwargs):
        """带指数退避的请求执行器（13：30s→60s→120s 指数退避 + 抖动）。

        连续失败 ≥3 次抛 CollectAborted（任务中止并报告，不暴力重放）。
        """
        attempt = 0
        while True:
            try:
                result = await asyncio.wait_for(fn(*args, **kwargs), timeout=REQUEST_HARD_TIMEOUT)
                self._consecutive_failures = 0  # 成功即清零
                return result
            except asyncio.TimeoutError:
                # 挂起超时视同一次失败（走既有退避/中止链路）
                self._consecutive_failures += 1
                if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    raise CollectAborted(
                        f"连续 {self._consecutive_failures} 次请求挂起（>{int(REQUEST_HARD_TIMEOUT)} 秒无响应），"
                        "已中止以防风控黑洞。可稍后断点续采。") from None
                wait = min(BACKOFF_BASE * (2**attempt), 120) + random.uniform(0, 1)
                logger.warning("请求挂起 %s 秒无响应（第 %s 次），%.1f 秒后重试",
                               int(REQUEST_HARD_TIMEOUT), self._consecutive_failures, wait)
                await asyncio.sleep(wait)
                attempt += 1
            except CookieInvalidError:
                raise
            except Exception as exc:
                self._consecutive_failures += 1
                if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    raise CollectAborted(
                        f"连续 {self._consecutive_failures} 次请求失败，已中止以防触发风控。最后错误：{exc}"
                    ) from exc
                wait = min(BACKOFF_BASE * (2**attempt), 120) + random.uniform(0, 1)
                logger.warning("请求失败（第 %s 次），%.1f 秒后重试：%s", self._consecutive_failures, wait, exc)
                await asyncio.sleep(wait)
                attempt += 1

    def _new_crawler_kwargs(self) -> dict:
        """构造 f2 DouyinCrawler 所需的 kwargs dict。

        f2 0.0.1.7 的 DouyinCrawler.__init__(kwargs: Dict) 要求字典：
        内部执行 kwargs["cookie"]、kwargs.get("headers") 合并 Cookie、
        kwargs.get("proxies")——早期版本传 cookie 字符串导致
        "'str' object has no attribute 'get'"（v5 bug2：单条入库必失败）。
        headers 必须带完整 User-Agent：a_bogus 签名用它参与计算，
        UA 缺失/过简会被风控拒绝。
        """
        return {
            "headers": _argus_headers(self.cookie),  # Argus 网关补头（uifid+x-tt-argus）
            "cookie": self.cookie,
            "proxies": {"http://": None, "https://": None},
        }

    def _crawler_scope(self):
        """一次性 crawler 上下文：进入建实例、退出关连接（内置 SOCKS 代理屏蔽）。

        为什么不复用实例：上层全部走「每次 asyncio.run」模式（每次新事件循环），
        而 f2 内部 httpx.AsyncClient 惰性创建后绑定首次事件循环——
        跨 asyncio.run 复用会报 "Event loop is closed"。
        采集本身低频串行（页间 1.5~3.5s 延时），重建开销可忽略。
        为什么内置 _no_socks_env：aclient 在首次访问时才创建，构造与 aclose
        全程都要防系统 SOCKS 环境变量把 f2 的 transport 初始化炸掉。
        """
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def _ctx():
            with _no_socks_env():
                # import 必须在代理屏蔽内：f2 的 model.py 模块级就会请求 msToken
                # （BaseRequestModel 类属性求值），trust_env 读到 SOCKS 环境变量会炸
                from f2.apps.douyin.crawler import DouyinCrawler

                try:
                    crawler = DouyinCrawler(self._new_crawler_kwargs())
                except Exception as exc:
                    raise CookieInvalidError(f"采集器初始化失败（请检查 Cookie 配置）：{exc}") from exc
                try:
                    yield crawler
                finally:
                    try:
                        await crawler.aclient.aclose()
                    except Exception:
                        pass

        return _ctx()

    # ---- 对上层的统一接口 ----

    @staticmethod
    def _classify_list_error(exc: Exception) -> Exception:
        """条目11：加载收藏夹失败 → 分类明确的中文异常（风控/网络/登录）。

        此前底层杂错直接透传成「获取收藏夹列表失败：<原始异常>」，用户看到的
        是忽而是风控忽而是登录失效的混杂文案；这里按特征归类，措辞兼顾
        utils/errors.classify_error 的分类映射（前端按分类着色）。
        """
        text = str(exc)
        # UIFID 凭证缺失/轮换（评审）：正解是重存登录态刷新凭证——先于泛风控分支特判
        if "argus" in text.lower() and "uifid" in text.lower():
            return RuntimeError(
                f"Cookie 里的 UIFID 凭证缺失或已轮换（抖音网关校验）：{text[:100]}——"
                "请在设置页重新保存一次登录态（扫码或粘贴 Cookie）刷新凭证即可"
            )
        if any(k in text for k in ("403", "412", "风控", "captcha", "验证", "拦截", "Argus", "Gnarly")):
            return RuntimeError(
                f"加载收藏夹被风控拦截（登录态未失效，请勿重复扫码）：{text[:120]}——"
                "请稍后重试，或先在浏览器打开 www.douyin.com 完成一次人工验证"
            )
        if any(k in text for k in ("timeout", "超时", "connection", "连接", "DNS", "refused", "reset",
                                   "502", "503", "504")):
            return RuntimeError(f"网络请求失败：{text[:120]}——检查网络/代理后重试")
        return RuntimeError(f"加载收藏夹失败：{text[:120]}")

    @staticmethod
    def _validate_collects_resp(resp, folders) -> None:
        """业务校验：有错误码且解析不出条目 → 按错误码分类抛错（条目11：防空列表假象）。"""
        if folders:
            return
        status = resp.get("status_code") if isinstance(resp, dict) else None
        if status in (0, None, "0"):
            return
        if status in (8, "8"):
            raise CookieInvalidError(
                "抖音登录失效（服务返回未登录）——请在设置中重新扫码登录"
            )
        raise RuntimeError(f"收藏夹接口返回错误（code={status}）——可能被风控拦截，请稍后重试")

    async def list_collects(self) -> list[CollectsFolder]:
        """列出全部收藏夹。mock 直接返回模拟数据。

        条目11：失败抛**分类明确**的中文异常（见 _classify_list_error），
        业务 status_code 非 0（未登录/风控软拦）绝不返回空列表冒充「没有收藏」。
        交互式加载不走长退避（30s 起步的重试留给采集翻页），失败快速反馈。
        """
        if self.mock:
            await self._rate_limit()
            return mock_data.list_collects()

        async def _fetch():
            # import 必须在代理屏蔽内：f2 model.py 模块级会请求 msToken
            with _no_socks_env():
                from f2.apps.douyin.model import UserCollects

                async with self._crawler_scope() as crawler:
                    params = UserCollects(cursor=0, count=20)
                    resp = await crawler.fetch_user_collects(params)
            folders = parse_collect_videos.list_from_collects_response(resp)
            self._validate_collects_resp(resp, folders)
            return folders

        try:
            return await _fetch()
        except CookieInvalidError:
            raise
        except Exception as exc:
            raise self._classify_list_error(exc) from exc

    async def iter_collect_videos(
        self, collects_id: str, max_cursor: int = 0, count: int = 10
    ) -> tuple[list[RawVideo], dict]:
        """拉取收藏夹一页视频。

        返回：(videos, {"has_more", "max_cursor"})
        """
        if self.mock:
            await self._rate_limit()
            return mock_data.collect_videos_page(collects_id, max_cursor, count)

        async def _fetch():
            with _no_socks_env():
                from f2.apps.douyin.model import UserCollectsVideo

                async with self._crawler_scope() as crawler:
                    params = UserCollectsVideo(cursor=max_cursor, count=count, collects_id=collects_id)
                    resp = await crawler.fetch_user_collects_video(params)
            # 直接解析 raw JSON（不依赖 Filter 列表字段完整性——M0 调研结论）
            return parse_collect_videos.parse_video_page(resp)

        return await self._request_with_backoff(_fetch)

    async def get_video_detail(self, aweme_id: str) -> RawVideo | None:
        """单视频详情（兜底入库）。"""
        if self.mock:
            await self._rate_limit()
            return mock_data.video_detail(aweme_id)

        async def _fetch():
            det = await self._fetch_detail_dict(aweme_id)
            return parse_detail(det) if det else None

        return await self._request_with_backoff(_fetch)

    async def _fetch_detail_dict(self, aweme_id: str) -> dict | None:
        """f2 API 通道取详情原始字典（剥顶层壳）。业务错误抛 RuntimeError（分类文案）。

        供 get_video_detail 与 douyin_collector 单条入库共用（D-R1：
        collector 的 headless 浏览器通道抓不到 detail XHR，API 通道 2s 可达）。
        """
        async def _fetch():
            with _no_socks_env():
                from f2.apps.douyin.model import PostDetail

                async with self._crawler_scope() as crawler:
                    params = PostDetail(aweme_id=aweme_id)
                    resp = await crawler.fetch_post_detail(params)
            if isinstance(resp, dict):
                # f2 crawler 层返回顶层壳 {aweme_detail, status_code, log_pb}——
                # 2026-11 评审实证：此前直接把壳喂 parse_detail 致 aweme_id 取不到
                # 恒 None（抖音单条入库全灭，mock/列表路径掩盖了它）。先剥壳再解析。
                if resp.get("aweme_detail"):
                    return resp["aweme_detail"]
                if resp.get("status_code") not in (0, None):
                    raise RuntimeError(
                        f"抖音详情接口业务错误（status_code={resp.get('status_code')}）——"
                        "视频可能已删除/私密，或登录态权限不足")
                return resp if resp.get("aweme_id") else None
            return None

        return await self._request_with_backoff(_fetch)

    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
        """站内搜索（功能2）。真实模式走 search_client 自实现（f2 无现成方法）。"""
        if self.mock:
            await self._rate_limit()
            return mock_data.search_posts(keyword, offset, count)

        from app.adapters.douyin.search_client import search_posts as real_search

        async def _fetch():
            return await real_search(self.cookie, keyword, offset, count)

        return await self._request_with_backoff(_fetch)

    def validate_cookie(self) -> bool:
        """校验 Cookie 有效性（兼容包装：布尔结果）。"""
        return self.validate_cookie_detail()["ok"]

    def validate_cookie_detail(self) -> dict:
        """校验 Cookie 并给出**分类失败原因**（v4 条1①：「写入失败原因不明」要讲清）。

        v5 bug2 修复：此前用裸 httpx 请求收藏夹接口——无 a_bogus 签名、UA 过简，
        凭证齐全也基本被风控拒绝，用户只能强制保存（status=unknown）。
        现改走 f2 crawler 的 fetch_user_collects：自动携带 a_bogus 签名与完整 UA。

        返回：{"ok": bool, "reason": str, "message": str, "suggestion": str}
        reason ∈ missing_auth_keys / rejected / network / risk_control / ok
        """
        from app.adapters.douyin.cookie_service import validate_cookie_shape

        if self.mock:
            return {"ok": True, "reason": "ok", "message": "模拟模式校验通过", "suggestion": ""}

        # 第一层：结构校验（有没有登录凭证键）——不发网络即可判
        if not validate_cookie_shape(self.cookie):
            return {
                "ok": False,
                "reason": "missing_auth_keys",
                "message": "Cookie 中缺少登录凭证（sessionid 等）",
                "suggestion": "请确认复制的是**已登录状态**下抖音网页版的请求；推荐用「一键脚本」或「智能粘贴」自动提取",
            }

        # 第二层：带签名真实请求（收藏夹列表接口——登录态最敏感的接口之一）。
        # 注意：不复用 self._crawler——f2 内部 httpx.AsyncClient 绑定首次事件循环，
        # asyncio.run 每次新循环会冲突；校验用一次性实例，用完即弃。
        async def _probe() -> dict:
            with _no_socks_env():
                # import 必须在代理屏蔽内：f2 model.py 模块级会请求 msToken
                from f2.apps.douyin.crawler import DouyinCrawler
                from f2.apps.douyin.model import UserCollects

                crawler = DouyinCrawler(
                    {
                        "headers": _argus_headers(self.cookie),  # 同上（校验探针）
                        "cookie": self.cookie,
                        "proxies": {"http://": None, "https://": None},
                    }
                )
                try:
                    resp = await crawler.fetch_user_collects(UserCollects(cursor=0, count=1))
                    return resp if isinstance(resp, dict) else {}
                finally:
                    try:
                        await crawler.aclient.aclose()
                    except Exception:
                        pass

        try:
            import asyncio

            data = asyncio.run(_probe())
        except CookieInvalidError:
            raise
        except Exception as exc:
            logger.warning("Cookie 校验请求失败：%s", exc)
            text = str(exc)
            if any(k in text for k in ("403", "412", "验证", "captcha", "verify", "滑块")):
                return {
                    "ok": False,
                    "reason": "risk_control",
                    "message": "请求被风控拦截",
                    "suggestion": "稍后重试；建议在 www.douyin.com 首页（非直播间）重新登录后抓取新 Cookie",
                }
            return {
                "ok": False,
                "reason": "network",
                "message": f"网络请求失败（{text[:120]}）",
                "suggestion": "检查网络/代理后重试；离线环境可先用演示模式体验",
            }

        # 第三层：业务校验（未登录/过期通常 status_code 非 0 或无数据）
        status = data.get("status_code")
        if status == 0 or "collects_list" in str(data.get("data", "")):
            return {"ok": True, "reason": "ok", "message": "登录态有效", "suggestion": ""}
        if status in (8, "8"):
            return {
                "ok": False,
                "reason": "rejected",
                "message": "登录态已过期（抖音返回未登录）",
                "suggestion": "请在 www.douyin.com 重新登录后抓取新 Cookie（直播间页面的 Cookie 常缺少主站登录态，建议在视频首页 F12 抓取）",
            }
        return {
            "ok": False,
            "reason": "rejected",
            "message": f"登录态无效（服务返回 code={status}）",
            "suggestion": "Cookie 已过期或不是登录账号的——请重新登录抖音网页版后刷新 Cookie（建议在视频首页而非直播间抓取）",
        }
