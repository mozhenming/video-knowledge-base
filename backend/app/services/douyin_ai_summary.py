# -*- coding: utf-8 -*-
"""抖音官方 AI 总结抓取（「章节要点」面板通道，2026-11-09 实测收网）。

抖音网页版视频页右侧面板带「章节要点」：AI 生成的总述 + 分章摘要 + 时间轴，
尾注「内容由AI生成」——官方 AI 内容，抓取后存视频身份证 platform_ai_summary
（照抄官方 + 可问答）。detail API 无此字段（实测 7 候选路径全空），只能走页面。

通道：BrowserDouyinClient（登录态 profile）→ 打开 jingxuan?modal_id= → CDP 宽视口
→ DOM 抓「章节要点」容器文本（含「内容由AI生成」尾注的祖先块）。

用户想法链（2026-11-09 确认）：抖音链接/收藏夹链接进来 → 逐条打开视频抓 AI 总结
→ 复制进本地视频身份证。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# 抓取章节面板的 JS：从「章节要点」标题元素向上爬到含「内容由AI生成」的容器
_CHAPTERS_JS = (
    "const els = [...document.querySelectorAll('*')]"
    ".filter(e => (e.textContent || '').trim() === '章节要点');"
    "if (!els.length) return '';"
    "let p = els[0];"
    "for (let i = 0; i < 8; i++) {"
    "  if (p.parentElement) p = p.parentElement;"
    "  if ((p.innerText || '').includes('内容由AI生成')) break;"
    "}"
    "return (p.innerText || '').slice(0, 4000);"
)


def _client(cookie: str = "", headless: bool = True):
    from app.adapters.douyin.browser_client import BrowserDouyinClient

    return BrowserDouyinClient(cookie=cookie, headless=headless)


def _fetch_with_page(page, aweme_id: str, timeout_budget: int = 60) -> str:
    """在给定浏览器 page 上抓一条视频的章节要点（复用会话，批量路径核心）。"""
    import time

    page.get(f"https://www.douyin.com/jingxuan?modal_id={aweme_id}")
    page.wait.doc_loaded(timeout=30)
    time.sleep(5)
    # 验证码中间页：等一会（headless 下无人过验证码则放弃本条）
    deadline = time.time() + min(timeout_budget, 60)
    while time.time() < deadline:
        if "验证" not in (page.title or ""):
            break
        time.sleep(3)
    if "验证" in (page.title or ""):
        logger.info("AI 总结抓取被验证码拦截 aweme=%s", aweme_id)
        return ""
    # 宽视口（窄布局下右侧面板不渲染）
    try:
        page.run_cdp("Emulation.setDeviceMetricsOverride",
                     width=1890, height=1000, deviceScaleFactor=1, mobile=False)
        time.sleep(2)
    except Exception as exc:
        logger.debug("CDP 视口设置失败（继续）：%s", exc)
    # 章节面板可能要点「章节要点」按钮才展开——先试直接抓，空则点按钮
    text = page.run_js(_CHAPTERS_JS) or ""
    if "内容由AI生成" not in text:
        try:
            page.run_js(
                "const els = [...document.querySelectorAll('*')]"
                ".filter(e => e.children.length === 0 && (e.textContent || '').trim() === '章节要点');"
                "if (els.length) { const r = els[0].getBoundingClientRect();"
                " els[0].dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true,"
                " view: window, clientX: r.x + r.width/2, clientY: r.y + r.height/2})); }")
            time.sleep(4)
            text = page.run_js(_CHAPTERS_JS) or ""
        except Exception as exc:
            logger.debug("章节按钮点击失败（用已有文本）：%s", exc)
    if "内容由AI生成" in text:
        return _clean(text)
    logger.info("AI 总结未抓到（无章节面板）aweme=%s", aweme_id)
    return ""


def fetch_ai_summary(aweme_id: str, cookie: str = "", headless: bool = True,
                     timeout_budget: int = 120) -> str:
    """抓取视频的官方 AI 总结（章节要点面板）。返回总结文本（失败空串）。

    - 不抛异常（失败返回 ""，调用方按「无官方总结」处理）
    - headless 被风控（验证码中间页）时返回 ""（可 headless=False 重试）
    """
    bc = _client(cookie=cookie, headless=headless)
    try:
        page = bc._ensure_page()
        return _fetch_with_page(page, aweme_id, timeout_budget)
    except Exception as exc:
        logger.warning("AI 总结抓取失败 aweme=%s：%s", aweme_id, str(exc)[:120])
        return ""
    finally:
        try:
            bc.close()
        except Exception as exc:
            logger.debug("浏览器关闭失败（忽略）：%s", exc)


def fetch_ai_summaries_batch(aweme_ids, cookie: str = "", pause: float = 2.0,
                             on_each=None) -> dict:
    """批量抓官方 AI 总结——单浏览器会话逐条（P1 优化：冷启动 20s/条 → 约 5s/条）。

    on_each(aweme_id, summary)：每条完成即回调（调用方逐条落库保进度）；
    返回 {aweme_id: summary}（无总结的不进结果）。
    """
    import time

    results: dict[str, str] = {}
    ids = [str(a) for a in aweme_ids]
    if not ids:
        return results
    bc = _client(cookie=cookie, headless=True)
    try:
        page = bc._ensure_page()
        for aweme_id in ids:
            summary = ""
            try:
                summary = _fetch_with_page(page, aweme_id, timeout_budget=30)
            except Exception as exc:
                logger.info("批量抓总结跳过 aweme=%s：%s", aweme_id, str(exc)[:60])
            if summary:
                results[aweme_id] = summary
            if on_each is not None:
                try:
                    on_each(aweme_id, summary)
                except Exception as exc:
                    logger.warning("批量总结回调失败 aweme=%s：%s", aweme_id, str(exc)[:60])
            time.sleep(pause)
    finally:
        try:
            bc.close()
        except Exception as exc:
            logger.debug("浏览器关闭失败（忽略）：%s", exc)
    logger.info("批量抓官方 AI 总结完成：%s/%s", len(results), len(ids))
    return results


def _clean(text: str) -> str:
    """清洗章节面板文本 → 可入库的官方总结。"""
    lines = [ln.strip() for ln in text.splitlines()]
    out: list[str] = []
    for ln in lines:
        if not ln or ln == "章节要点":
            continue
        if ln == "内容由AI生成":
            break
        out.append(ln)
    body = "\n".join(out).strip()
    return f"【抖音官方 AI 总结（章节要点·内容由AI生成）】\n{body}" if body else ""


