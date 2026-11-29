# -*- coding: utf-8 -*-
"""
抖音浏览器采集客户端（v7 突破 Argus 签名墙的落地实现）

原理：所有纯 HTTP 方案（httpx/f2/yt-dlp/curl_cffi+a_bogus）均被抖音 Argus
     风控 403 拦截（服务端校验浏览器级签名 X-Gnarly/X-Dynosaur，纯 Python
     重实现成本极高且需持续对抗）。本客户端改用**真实浏览器代理**：
     DrissionPage 启动无头 Edge/Chromium → 导航到目标页 → 浏览器自己完成
     全部签名/风控 → 拦截其发出的 detail/list XHR 响应 → 解析为 RawVideo。

登录态：可注入 rookiepy 从用户浏览器读到的 Cookie（无头实例带登录态，
     收藏夹等私有接口可用）。
代价：每次导航约 5~10 秒（比纯 HTTP 慢），但个人单机批量采集完全可接受。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

from app.adapters.base import CollectsFolder, RawVideo

logger = logging.getLogger(__name__)

# 常见 Chromium 浏览器路径（Windows）
_BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def _find_browser() -> str | None:
    for p in _BROWSER_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def profile_dir() -> Path:
    """抖音持久浏览器 profile（扫码登录与采集共用同一浏览器身份）。

    为什么必须持久：抖音 Argus 需要的 UIFID/s_v_web_id 由真实浏览器页面铸造，
    每次 mkdtemp 新 profile 等于“新访客”，登录态和风控上下文都会丢。
    路径跟随数据根（data_root 可自定义），备份/换机时随 data 一起走。
    """
    from app import config as cfg

    d = Path(cfg.DATA_DIR) / "browser_profiles" / "douyin"
    d.mkdir(parents=True, exist_ok=True)
    return d


class _ProfileLock:
    """跨进程 profile 独占锁（Windows msvcrt；非 Windows 退化为进程内锁）。

    DrissionPage 同一 user-data-dir 不能被两个实例同时打开；锁文件放在
    profile 目录内，进程崩溃时操作系统自动释放。
    """

    def __init__(self, directory: Path):
        self.path = Path(directory) / ".vkb_profile.lock"
        self._fh = None

    def acquire(self) -> None:
        try:
            self._fh = open(self.path, "a+")
            try:
                import msvcrt

                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            except ImportError:
                pass  # 非 Windows：不做跨进程锁
            except OSError as exc:
                raise RuntimeError(
                    "抖音浏览器 profile 正被另一个采集/登录窗口占用，请先关闭后重试"
                ) from exc
        except RuntimeError:
            self.release()
            raise
        except OSError as exc:
            logger.info("profile 锁文件不可用（继续）：%s", exc)

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            import msvcrt

            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        except ImportError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass


class BrowserDouyinClient:
    """抖音浏览器采集客户端（PlatformAdapter 契约子集实现）。"""

    platform = "douyin"
    # B-10 修（20261124）：collector 判 `not client.mock` 时浏览器降级通道缺此属性
    # 抛 AttributeError 致任务失败——与 DouyinClient 同款类属性补齐
    mock = False

    # 进程内实例登记（模块级 dict，非线程锁——只做状态探测，不互斥执行）
    _instances: int = 0

    @classmethod
    def browser_busy(cls) -> bool:
        """是否有浏览器实例正在使用（登录与采集互斥，防 profile 锁撞车）。"""
        return cls._instances > 0

    def __init__(self, cookie: str = "", browser_path: str | None = None,
                 headless: bool = True, persistent: bool = True,
                 user_data_dir: str | None = None):
        self.cookie = (cookie or "").strip()
        self.browser_path = browser_path or _find_browser()
        self.headless = headless
        self.persistent = persistent
        self._page = None
        self._user_data_dir: str | None = user_data_dir
        self._lock: _ProfileLock | None = None
        self._is_temp_profile = False
        self._registered = False

    # ---- 浏览器生命周期 ----

    def _ensure_page(self):
        """惰性启动浏览器（同实例复用，多视频批量时省启动时间）。

        profile 策略（v1.5 1.1）：
        - persistent=True（默认）：固定 data/browser_profiles/douyin，
          登录与采集共用同一浏览器身份（UIFID/s_v_web_id 同源），close 不删；
        - persistent=False：回退 mkdtemp 临时 profile，close 时删除（兼容旧调用/测试）。
        """
        if self._page is not None:
            return self._page
        if not self.browser_path:
            raise RuntimeError(
                "未找到本机 Chrome/Edge 浏览器——浏览器采集通道需要 Chromium 内核浏览器"
            )
        from DrissionPage import ChromiumOptions, ChromiumPage

        co = ChromiumOptions()
        co.set_browser_path(self.browser_path)
        if self.headless:
            co.headless()
        co.set_argument("--no-sandbox")
        co.set_argument("--disable-gpu")
        co.set_argument("--lang=zh-CN")
        co.auto_port()  # 随机调试端口，不与用户正开的浏览器冲突
        if self.persistent:
            d = Path(self._user_data_dir) if self._user_data_dir else profile_dir()
            d.mkdir(parents=True, exist_ok=True)
            self._user_data_dir = str(d)
            self._is_temp_profile = False
            self._lock = _ProfileLock(d)
            self._lock.acquire()
        else:
            # 显式独立临时配置目录（系统 %TEMP% 下）：DrissionPage 传空串会把
            # 临时 profile 落在**进程工作目录**（曾把 130M+ Edge 缓存堆进项目根），
            # close() 时随实例清理
            self._user_data_dir = tempfile.mkdtemp(prefix="vkb_browser_")
            self._is_temp_profile = True
        co.set_user_data_path(self._user_data_dir)
        self._page = ChromiumPage(co)
        BrowserDouyinClient._instances += 1
        self._registered = True
        # 注入登录态（用户浏览器读到的 Cookie；持久 profile 已有登录态时可不注入）
        if self.cookie:
            self._inject_cookies()
        return self._page

    def _inject_cookies(self):
        """把 Cookie 串注入无头浏览器（转成 DrissionPage set.cookies 格式）。"""
        try:
            pairs = []
            for seg in self.cookie.split(";"):
                seg = seg.strip()
                if "=" in seg:
                    name, _, value = seg.partition("=")
                    pairs.append({"name": name.strip(), "value": value.strip(), "domain": ".douyin.com"})
            if pairs:
                self._page.set.cookies(pairs)
        except Exception as exc:
            logger.info("Cookie 注入失败（游客模式继续）：%s", exc)

    def close(self):
        if self._page is not None:
            try:
                # force=True 强杀本实例的无头进程（独立端口实例，不碰用户浏览器）：
                # 普通 quit 是异步的，Windows 上目录句柄迟迟不释放，临时目录删不掉
                self._page.quit(timeout=5, force=True)
            except Exception:
                pass
            self._page = None
        if self._registered:
            BrowserDouyinClient._instances = max(0, BrowserDouyinClient._instances - 1)
            self._registered = False
        if self._lock is not None:
            self._lock.release()
            self._lock = None
        # 持久 profile 绝不删（登录态就住在里面）；只有临时 profile 清理
        if self._is_temp_profile and self._user_data_dir is not None:
            self._cleanup_user_data_dir()

    def _cleanup_user_data_dir(self):
        """删临时 profile；Windows 句柄释放有延迟，短重试，删不掉留给 __del__/系统清理。"""
        import os

        for _ in range(3):
            shutil.rmtree(self._user_data_dir, ignore_errors=True)
            if not os.path.exists(self._user_data_dir):
                self._user_data_dir = None
                return
            time.sleep(0.5)

    def __del__(self):
        # 兜底：调用方漏 close 时——先杀本实例进程（否则目录句柄被锁删不掉）
        # 再删临时 profile；解释器退出阶段依赖可能已卸载，全部吞错尽力而为
        try:
            page = getattr(self, "_page", None)
            if page is not None:
                try:
                    page.quit(timeout=3, force=True)
                except Exception:
                    pass
                self._page = None
            lock = getattr(self, "_lock", None)
            if lock is not None:
                lock.release()
            if getattr(self, "_is_temp_profile", False):
                d = getattr(self, "_user_data_dir", None)
                if d:
                    shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass

    # ---- 核心拦截 ----

    def _reset_page(self) -> None:
        """废弃当前页面对象（浏览器被回收/并发冲突时重建用）。"""
        try:
            if self._page is not None:
                self._page.quit()
        except Exception:
            pass
        self._page = None
        # P1 修复：重建 page 不减计数会永久 +1（browser_busy 恒真 → 扫码登录被拒）
        if self._registered:
            BrowserDouyinClient._instances = max(0, BrowserDouyinClient._instances - 1)
            self._registered = False

    def _navigate_and_capture(self, url: str, api_pattern: str, wait: float = 6.0,
                              timeout: float = 15.0) -> dict | None:
        """导航到页面并拦截第一个匹配 API 的 JSON 响应。

        page 失效（并发多实例/浏览器被回收，典型报错「浏览器未开启或已关闭」/
        NOT_LISTENING）时废弃旧 page 重建一次再试——仍失败才返回 None。
        """
        try:
            return self._nav_once(url, api_pattern, wait, timeout)
        except Exception as exc:
            logger.info("浏览器页面失效，重建后重试：%s", str(exc)[:80])
            self._reset_page()
            return self._nav_once(url, api_pattern, wait, timeout)

    def _nav_once(self, url: str, api_pattern: str, wait: float = 6.0,
                  timeout: float = 15.0) -> dict | None:
        """导航到页面并拦截第一个匹配 API 的 JSON 响应。"""
        page = self._ensure_page()
        page.listen.start(api_pattern)
        try:
            page.get(url)
            page.wait.doc_loaded(timeout=25)
            time.sleep(wait)  # 等 SPA 发出数据请求
            for packet in page.listen.steps(timeout=timeout, count=10):
                try:
                    resp = packet.response
                    if resp and resp.status == 200:
                        body = resp.body
                        if isinstance(body, dict):
                            return body
                except Exception:
                    continue
            return None
        finally:
            try:
                page.listen.stop()
            except Exception:
                pass
    # ---- 单视频详情 ----

    async def get_video_detail(self, aweme_id: str) -> RawVideo | None:
        """浏览器打开视频页，拦截 detail API 响应。"""
        body = self._navigate_and_capture(
            f"https://www.douyin.com/video/{aweme_id}", "aweme/v1/web/aweme/detail"
        )
        detail = (body or {}).get("aweme_detail") or {}
        if not detail:
            logger.info("浏览器拦截未捕获 detail（可能已删除/私密）：%s", aweme_id)
            return None
        return _raw_from_browser_detail(detail, aweme_id)

    # ---- 我的收藏夹（需注入登录 Cookie） ----

    async def list_collects(self) -> list[CollectsFolder]:
        """浏览器打开收藏夹页，拦截 collects/list API。

        注意 showSubTab=favorite_folder 必须带上——缺了页面不进收藏夹 tab，
        collects/list XHR 根本不发出（实测页面改版后必需）。
        条目11：未抓到 XHR 时抛**分类明确**的异常（验证码/改版），绝不返回空
        列表冒充「没有收藏」；只有真抓到响应且列表为空才返回 []。
        """
        body = self._navigate_and_capture(
            "https://www.douyin.com/user/self?showTab=favorite_collection&showSubTab=favorite_folder",
            "aweme/v1/web/collects/list",
            wait=8.0,
        )
        if body is None:
            try:
                title = self._page.title or ""
            except Exception as exc:
                logger.info("读取页面标题失败（按无标题处理）：%s", exc)
                title = ""
            if "验证" in title:
                raise RuntimeError(
                    "加载收藏夹触发抖音验证码（风控拦截，登录态未失效）——请稍后重试，"
                    "或先在浏览器打开 www.douyin.com 完成一次人工验证"
                )
            raise RuntimeError(
                "未抓到收藏夹列表接口请求——抖音接口可能已改版需适配，请反馈以更新采集器"
            )
        data = _unwrap_data(body)
        out = []
        for f in data.get("collects_list") or []:
            out.append(CollectsFolder(
                collects_id=str(f.get("collects_id") or ""),
                name=f.get("collects_name") or "未命名",
                total_number=int(f.get("total_number") or 0),
            ))
        return out

    async def iter_collect_videos(
        self, collects_id: str, max_cursor: int = 0, count: int = 10
    ) -> tuple[list[RawVideo], dict]:
        """读取收藏夹视频清单（1.7：滚动加载翻页抓全量，不止首屏）。

        页面交互事实（2026 实测）：收藏夹 tab 的 URL 不支持 collection_id 直达；
        点开某个收藏夹卡片后，前端会**预取全部收藏夹**的 collects/video/list，
        后续滚动触发带 cursor 的翻页 XHR。
        本实现：打开收藏夹 tab → 从 collects/list 拿名称 → 点击目标卡片 →
        XHR 流累积（按 aweme_id 去重）→ 每收一页滚动到底触发下一页，
        直到无新包/量够/滚动上限（8 次）。

        返回：(videos, {"has_more", "max_cursor", "notice"})
        """
        page = self._ensure_page()
        page.listen.start("collects/")
        page.get(
            "https://www.douyin.com/user/self?showTab=favorite_collection&showSubTab=favorite_folder"
        )
        page.wait.doc_loaded(timeout=25)
        time.sleep(8)

        target = str(collects_id)
        clicked = False
        videos: list[RawVideo] = []
        seen_ids: set[str] = set()
        got_list_xhr = False       # O6 改版探测：全程没见到 video/list XHR → 提示改版
        scrolls_done = 0
        silent_rounds = 0
        want = max(count, 20)
        try:
            for packet in page.listen.steps(timeout=30, count=80):
                try:
                    resp = packet.response
                    if not resp or resp.status != 200 or not isinstance(resp.body, dict):
                        continue
                    url = str(packet.request.url)
                    body = resp.body
                    if "collects/video/list" in url:
                        if f"collects_id={target}" not in url:
                            continue
                        got_list_xhr = True
                        data = _unwrap_data(body)
                        # 旧接口键 collects_video_list；2026 实测改为 aweme_list
                        items = data.get("collects_video_list") or data.get("aweme_list") or []
                        new_count = 0
                        for item in items:
                            aweme = item.get("aweme_info") or item
                            aid = str(aweme.get("aweme_id") or "")
                            if aid and aid not in seen_ids:
                                seen_ids.add(aid)
                                videos.append(_raw_from_browser_detail(aweme, aid))
                                new_count += 1
                        # 1.7 翻页：收完一页滚动到底触发带 cursor 的下一页 XHR
                        if new_count == 0:
                            silent_rounds += 1
                        if len(videos) >= want or scrolls_done >= 8 or silent_rounds >= 2:
                            break
                        scrolls_done += 1
                        try:
                            page.scroll.to_bottom()
                            time.sleep(2)  # 等滚动触发 XHR
                        except Exception:
                            silent_rounds += 1
                    elif "collects/list" in url and not clicked:
                        names = {
                            str(f.get("collects_id") or ""): (f.get("collects_name") or "")
                            for f in (_unwrap_data(body).get("collects_list") or [])
                        }
                        name = names.get(target)
                        if name:
                            try:
                                card = page.ele(name, timeout=6)
                                if card:
                                    card.click()
                            except Exception:
                                pass
                            clicked = True
                except Exception:
                    continue
        finally:
            try:
                page.listen.stop()
            except Exception:
                pass
        # O6 改版探测：全程没抓到视频列表 XHR → 明确提示（而非通用空结果）
        notice = ""
        if not got_list_xhr and not videos:
            notice = ("未抓到收藏夹视频接口请求——抖音接口可能已改版需适配，"
                      "请反馈以更新采集器（其余功能不受影响）")
        has_more = len(videos) >= want and scrolls_done >= 8
        return videos, {"has_more": has_more, "max_cursor": max_cursor + len(videos),
                        "notice": notice}

    # ---- 契约占位 ----

    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
        """站内搜索：浏览器打开搜索页拦截 general/search。

        搜索页风控比收藏夹严：无头直开可能弹「验证码中间页」拦下 XHR——
        此时显式报中文错误引导重试/人工验证，而不是静默返回 0 条。
        """
        from urllib.parse import quote

        body = self._navigate_and_capture(
            f"https://www.douyin.com/search/{quote(keyword)}",
            "aweme/v1/web/general/search", wait=8.0,
        )
        if body is None:
            try:
                title = self._page.title or ""
            except Exception:
                title = ""
            if "验证" in title:
                raise RuntimeError(
                    "抖音搜索触发验证码（搜索页风控较严）——请稍后重试，"
                    "或先在浏览器打开 www.douyin.com 完成一次人工验证"
                )
        data = (body or {}).get("data") or []
        out = []
        for block in data if isinstance(data, list) else []:
            for entry in (block.get("aweme_list") or []) if isinstance(block, dict) else []:
                aid = str(entry.get("aweme_id") or "")
                if aid:
                    out.append(_raw_from_browser_detail(entry, aid))
        return out[offset:offset + count]

    def read_cookies(self) -> str:
        """从当前浏览器实例读取 Cookie 串（登录成功后落库用）。

        返回 `k1=v1; k2=v2` 形式；无页面/读不到返回空串。
        """
        try:
            page = self._page or self._ensure_page()
            items = page.cookies()
        except Exception as exc:
            logger.info("读取浏览器 Cookie 失败：%s", exc)
            return ""
        if isinstance(items, dict):  # dict 形式（name->value 或 name->Cookie）
            return "; ".join(f"{k}={v}" for k, v in items.items())
        pairs = []
        for it in items or []:
            try:
                name, value = it.get("name"), it.get("value")
            except AttributeError:
                continue
            if name and value is not None:
                pairs.append(f"{name}={value}")
        return "; ".join(pairs)

    def is_logged_in(self) -> bool:
        """探测持久 profile 是否已登录（sessionid 存在即可，不发业务请求）。"""
        cookie = self.read_cookies()
        return bool(re.search(r"(?:^|;\s*)sessionid=[^;]+", cookie))

    def validate_cookie(self) -> bool:
        return bool(self.cookie)  # 有 Cookie 即认为已配（真实有效性在请求时验证）


# ---- 解析 ----


def _unwrap_data(body) -> dict:
    """抖音 XHR 响应兼容解包：旧结构 {code, data:{...}}，新结构字段直接在顶层。

    实测 collects/list 2026 版返回顶层即 {'collects_list': [...]}，无 data 层。
    """
    if not isinstance(body, dict):
        return {}
    d = body.get("data")
    return d if isinstance(d, dict) else body


def _raw_from_browser_detail(detail: dict, aweme_id: str) -> RawVideo:
    """拦截到的 aweme_detail JSON → RawVideo。

    修复6：复用 mapper.parse_detail 的全字段解析（含平台 AI 总结/字幕多候选键
    与 content_chain 状态）——此前浏览器通道自解析**丢弃** AI 总结与字幕字段，
    是「官方总结恒空」的根因之一。仅在 mapper 解析失败时回退最小字段集。
    """
    from app.adapters.douyin.mapper import parse_detail

    raw = parse_detail(detail)
    if raw is None:
        author = detail.get("author") or {}
        raw = RawVideo(
            aweme_id=str(aweme_id),
            title=(detail.get("desc") or "")[:500],
            desc_text=(detail.get("desc") or "")[:2000],
            author_nickname=author.get("nickname") or "",
            sec_uid=str(author.get("sec_uid") or author.get("secUid")
                        or author.get("uid") or author.get("short_id") or ""),
            video_url=f"https://www.douyin.com/video/{aweme_id}",
        )
    else:
        # uid 兜底（mapper 只取 sec_uid）
        if not raw.sec_uid:
            author = detail.get("author") or {}
            raw.sec_uid = str(author.get("uid") or author.get("short_id") or "")
        if not raw.duration_ms:
            raw.duration_ms = _int((detail.get("video") or {}).get("duration")
                                   or detail.get("duration")) or None
    extra = dict(raw.extra or {})
    extra["via"] = "browser"
    raw.extra = extra
    return raw


def _int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None
