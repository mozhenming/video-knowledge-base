# -*- coding: utf-8 -*-
"""
Cookie 获取服务（auto-cookie 一键读取 + 手动粘贴校验）

职责：从本机浏览器读取抖音 Cookie（f2 auto-cookie 能力），或校验手动粘贴的 Cookie。
PRD 5.1：auto-cookie 失败必须有手动粘贴兜底（图文引导在前端）。
安全：读到的 Cookie 立即加密入库；本模块不打印、不落日志明文。
"""
from __future__ import annotations

import logging

from app.utils.result import ApiError

logger = logging.getLogger(__name__)

# 支持的浏览器（f2/browser-cookie3 常用枚举）
SUPPORTED_BROWSERS = ("chrome", "edge", "firefox", "opera", "brave", "vivaldi")

# 手动粘贴 Cookie 必须包含的关键键（否则视为无效粘贴，提前拦截）
_REQUIRED_KEYS = ("sessionid", "sid_tt", "passport_csrf_token", "uid_tt")


def obtain_cookie_auto(browser: str = "chrome") -> str:
    """auto-cookie：从本机浏览器读取 douyin.com 域 Cookie。

    v6 重写：优先 rookiepy（Rust 核心直读 + 解密 Chrome/Edge 数据库，
    实测可突破 Chrome 127+ App-Bound Encryption——browser-cookie3/f2 老
    通道在 Edge/Chrome 新版上已全部读不到）；rookiepy 不可用时回退 f2。

    参数：browser — chrome/edge/firefox/brave/opera/vivaldi；"auto" 逐个尝试
    返回：Cookie 字符串
    异常：ApiError — 读取失败（未装浏览器/未登录/无数据），前端引导智能粘贴
    """
    browser = (browser or "auto").lower()
    if browser == "auto":
        attempts = ("edge", "chrome", "brave", "opera", "vivaldi", "firefox")
    elif browser in SUPPORTED_BROWSERS:
        attempts = (browser,)
    else:
        raise ApiError(f"不支持的浏览器：{browser}，可选 {', '.join(SUPPORTED_BROWSERS)}")

    # ---- 首选通道：rookiepy（能读新版加密的 Chrome/Edge）----
    try:
        import rookiepy
    except ImportError:
        rookiepy = None

    if rookiepy is not None:
        errors: list[str] = []
        for b in attempts:
            fn = getattr(rookiepy, b, None)
            if fn is None:
                continue
            try:
                cookies = fn(domains=[".douyin.com"])
                cookie = "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))
                if cookie and validate_cookie_shape(cookie):
                    return cookie
                errors.append(f"{b}：读到 {len(cookies)} 条但没有登录凭证（该浏览器未登录抖音？）")
            except Exception as exc:
                errors.append(f"{b}：{str(exc)[:80]}")
        if errors:
            raise ApiError(
                f"自动读取失败（rookiepy）：{'；'.join(errors[:3])}。"
                f"请确认所用浏览器已登录 www.douyin.com 后重试，"
                f"或改用下方「智能粘贴」"
            )

    # ---- 回退通道：f2 browser-cookie3（老浏览器/老版本可能仍可用）----
    errors = []
    for b in attempts:
        try:
            from f2.utils.utils import get_cookie_from_browser

            cookie = get_cookie_from_browser(b, "douyin.com")
            if cookie and validate_cookie_shape(cookie):
                return cookie
            errors.append(f"{b}：{'读到但缺登录凭证' if cookie else '未找到 douyin.com Cookie'}")
        except Exception as exc:
            errors.append(f"{b}：{str(exc)[:80]}")
            continue

    raise ApiError(
        f"自动读取失败（{'; '.join(errors[:4])}）。常见原因：① 浏览器未登录抖音网页版 "
        f"② 新版 Chrome/Edge 加密无法读取。请改用下方「智能粘贴」："
        f"F12 复制任意一段请求头粘进来即可"
    )


# 登录凭证关键键（Cookie 中与登录态相关的键名，提取器高亮用）
_AUTH_KEYS = ("sessionid", "sid_tt", "uid_tt", "passport_csrf_token", "sid_guard", "ttwid")


def parse_cookie_from_any_text(text: str) -> dict:
    """Cookie 智能提取（v2 bug6）：从任意抓包文本中自动找出 Cookie 键值。

    支持输入：①完整 Cookie 串 ②整段 Request Headers 文本 ③任意包含 cookie=xxx 的片段。
    解析逻辑：先找「cookie:」/「cookie=」行提取，再直接扫 k=v; 形式——
    用户不用自己在几百行抓包里找 Cookie 行，粘贴整段我们来定位。

    返回：{"ok": bool, "cookie": str, "keys": [{"name","value","is_auth"}], "message": str}
    """
    import re

    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "cookie": "", "keys": [], "message": "内容为空"}

    # 1) 找 cookie: 后面的值（不区分大小写，兼容「cookie：」「Cookie:"）；取最长匹配的那行
    candidates = re.findall(r"(?i)\bcookie\s*[:：]\s*([^\r\n]+)", raw)
    cookie_str = max(candidates, key=len) if candidates else ""

    # 2) 没有显式 cookie: 行 → 整段当作 cookie 串扫（形如 k1=v1; k2=v2）
    if not cookie_str or ("=" not in cookie_str):
        pairs = re.findall(r"([A-Za-z0-9_%\-.]+)=([^;\r\n]+)", raw)
        if len(pairs) >= 3:  # ≥3 个键值对才认作 Cookie 串
            cookie_str = "; ".join(f"{k}={v.strip()}" for k, v in pairs)

    if not cookie_str or "=" not in cookie_str:
        return {
            "ok": False,
            "cookie": "",
            "keys": [],
            "message": "未识别到 Cookie。请粘贴 F12 → Network → 任意请求的 Request Headers 整段（或 Cookie: 那一行）",
        }

    # 3) 解析键值清单，登录凭证键高亮
    keys = []
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            name, _, value = part.partition("=")
            name = name.strip()
            is_auth = any(a in name.lower() for a in _AUTH_KEYS)
            keys.append({"name": name, "value": value[:12] + "…" if len(value) > 12 else value, "is_auth": is_auth})

    # 4) 结构校验（复用现有规则）
    cookie_str = cookie_str.strip()
    ok_shape = validate_cookie_shape(cookie_str)
    auth_hit = sum(1 for k in keys if k["is_auth"])
    message = (
        f"已提取到 Cookie（共 {len(keys)} 个键，其中 {auth_hit} 个登录凭证键）"
        if ok_shape
        else f"提取到 {len(keys)} 个键，但缺少 sessionid 等登录凭证——请确认复制的是已登录状态下的请求"
    )
    return {"ok": ok_shape, "cookie": cookie_str, "keys": keys, "message": message}


def obtain_cookie_via_cdp() -> str:
    """一键读取（推荐·v4 条1②）：DrissionPage 走 CDP 让浏览器自己交出 Cookie。

    为什么这条路通：Chrome 127+ 的 App-Bound Encryption 把 Cookie 加密绑定到
    浏览器进程——第三方解密（browser-cookie3）被彻底堵死，但**浏览器自己**
    通过 DevTools 协议读自己的 cookie 不受影响。这就是 auto-cookie 失效后的可靠替代。

    流程：用默认浏览器 profile 启动/接管 Chromium 内核浏览器（登录态就在 profile 里）
         → 打开抖音网页版 → 读 document.cookie 与 CDP cookie → 拼装返回。
    返回：Cookie 字符串
    异常：ApiError — 流程失败（浏览器未装/未登录抖音等），前端引导一键脚本/智能粘贴
    """
    try:
        from DrissionPage import ChromiumOptions, ChromiumPage
    except ImportError as exc:
        # 20261125：带上真实缺失模块——此前一律报「组件未安装」，实际多为二级依赖
        # （lxml.etree pyd 等）没打进 exe 的加载失败，误导用户去 pip install（图二现场）
        raise ApiError(
            f"浏览器组件加载失败（{type(exc).__name__}: {str(exc)[:100]}）——"
            "安装版属打包缺依赖请反馈；源码环境可 pip install DrissionPage。"
            "当前请改用「一键脚本」或「智能粘贴」"
        ) from exc

    try:
        # 默认配置：接管/启动本机 Chrome 或 Edge（不指定 user_data_dir=用默认 profile，
        # 抖音登录态就在里面；headless=False——要浏览器可见，用户能看到在干什么）
        co = ChromiumOptions()
        co.set_argument("--lang=zh-CN")
        page = ChromiumPage(co)
        page.get("https://www.douyin.com/")
        # 等页面就绪（SPA 初始化）
        page.wait.doc_loaded()
        try:
            page.wait.time(2)  # 给 cookie 写入一点时间（站点首次跳转）
        except Exception:
            pass

        # 取 CDP 层 cookie（含 httpOnly——比 document.cookie 全）
        cdp_cookies = page.cookies().as_dict() if hasattr(page.cookies(), "as_dict") else {}
        if not cdp_cookies:
            # 退化：document.cookie（非 httpOnly 部分）+ CDP list 形式
            raw_list = page.cookies()
            try:
                cdp_cookies = {c.get("name"): c.get("value") for c in raw_list if isinstance(c, dict)}
            except Exception:
                cdp_cookies = {}
        cookie = "; ".join(f"{k}={v}" for k, v in cdp_cookies.items() if k and v is not None)
        # 尽量收尾关掉新开的浏览器（接管已开浏览器时不关——检测 CDP 端口来源复杂，
        # 统一不关更安全：用户能看到浏览器窗口里确实登录着抖音，有信任感）
        if not cookie:
            raise ApiError("读取到的 Cookie 为空——请确认该浏览器已登录抖音网页版后重试")
        if not validate_cookie_shape(cookie):
            raise ApiError("读取到的 Cookie 缺少登录凭证——请在弹出的浏览器中登录抖音后重试")
        return cookie
    except ApiError:
        raise
    except Exception as exc:
        logger.warning("CDP 读取 Cookie 失败：%s", exc)
        raise ApiError(
            f"接管浏览器读取失败（{exc}）。请改用「一键脚本」（最简单）或「智能粘贴」"
        ) from exc


def validate_cookie_shape(cookie: str) -> bool:
    """校验 Cookie 结构完整性（是否含登录凭证关键键）。

    注意：这是结构校验不是有效性校验——有效性需真实请求（DouyinClient.validate_cookie）。
    """
    lower = cookie.lower()
    return any(key in lower for key in _REQUIRED_KEYS)


def obtain_cookie_manual(raw: str) -> str:
    """手动粘贴入口：清洗空白 + 结构校验。

    参数：raw — 用户粘贴的 Cookie 串
    返回：清洗后的 Cookie
    异常：ApiError — 缺少关键键
    """
    cookie = (raw or "").strip().replace("\n", "").replace("\r", "")
    if len(cookie) < 20:
        raise ApiError("Cookie 内容过短，请完整粘贴请求头中的 Cookie 值")
    if not validate_cookie_shape(cookie):
        raise ApiError(
            "Cookie 中未找到 sessionid 等登录凭证字段。请确认粘贴的是「请求头」中的完整 Cookie 值"
        )
    return cookie
