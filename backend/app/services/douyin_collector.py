"""
抖音采集服务层（v9：下载策略三模式）

链路：分享文本 → 提取链接（纯口令拦截）→ 浏览器通道解析 detail
     → 按 video_download_policy 落盘 → faster-whisper 语音转文字
     → upsert 入库（文案进 subtitle_text，供一键复制与知识库）

三模式（video_store.POLICY_VALUES，全局设置驱动）：
- keep（模式三，默认）：下载到 video/{douyin}/{分类}/ 长期保留
- temp（模式二）：同样下载，调用方在「字幕+身份证均成功落库」后删除 video_path
- extract_only（模式一）：下载到系统临时目录仅喂 ASR，finally 立即清理；
  孤儿残留由启动时 cleanup_orphan_asr_temps 兜底

轻资产约束落实：
- 解析：浏览器代理（客户电脑自带 Edge/Chrome，零安装）——纯 HTTP 库
  已全灭（Argus 风控），本服务不依赖 f2 签名
- 转写：faster-whisper base int8（模型约 75MB 首次自动下载，CPU 可跑），
  模块级单例避免重复加载；av 解码音频，无需 ffmpeg
- 文件校验：MP4 文件头（ftyp）判断，无需 ffprobe
"""
from __future__ import annotations

import logging
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import httpx

from app.adapters.base import RawVideo
from app.adapters.douyin.browser_client import BrowserDouyinClient
from app.services.video_store import dedup_dest
from app.utils.result import ApiError

logger = logging.getLogger(__name__)


def _fetch_detail_api(aweme_id: str, cookie: str) -> dict:
    """f2 API 通道取详情原始字典（D-R1 主通道；失败抛异常由 _resolve_detail 兜底）。"""
    import asyncio as _aio

    from app.adapters.douyin.client import DouyinClient

    return _aio.run(DouyinClient(cookie)._fetch_detail_dict(aweme_id)) or {}


def _resolve_detail(aweme_id: str, cookie: str) -> dict:
    """详情获取：f2 API 通道优先 + headless 浏览器通道兜底（D-R1，2026-11-09）。

    实证：headless 浏览器 6s 内抓不到 detail XHR（body 空）——此前只走浏览器通道
    致抖音新单条入库全灭（已库快进分支掩盖了它）；API 通道同链接 2s 可达。
    API 的分类业务错误（已删除/私密）视为真相直接抛，不再走浏览器兜底。
    全部失败返回 {}（调用方给统一可行动文案）。
    """
    try:
        detail = _fetch_detail_api(aweme_id, cookie) or {}
        if detail:
            return detail
    except Exception as exc:
        text = str(exc)
        if "已删除" in text or "私密" in text:
            raise  # 业务错误=真相（API 通道分类文案），不再兜底
        logger.info("f2 API 详情失败，转浏览器通道：%s", text[:100])
    client = BrowserDouyinClient(cookie=cookie, headless=True)
    try:
        body = client._navigate_and_capture(
            f"https://www.douyin.com/video/{aweme_id}", "aweme/v1/web/aweme/detail", wait=6.0)
    finally:
        client.close()
    return (body or {}).get("aweme_detail") or {}

# 分享文本中的抖音链接（短链/长链/iesdouyin 落地链/图文 article/合集 modal_id 全覆盖）
URL_PATTERN = re.compile(
    r"https?://v\.douyin\.com/[A-Za-z0-9_\-]+/?"
    r"|https?://(?:www\.)?(?:ies)?douyin\.com/"
    r"(?:share/)?(?:video|note|article)/\d+[A-Za-z0-9?=&_/.%-]*"
    r"|(?:www\.douyin\.com/user/self\?[^;\s]*modal_id=\d+[^\s]*)",
    re.IGNORECASE,
)
# 纯口令（##码##[抖音口令]）且无链接
PASSCODE_PATTERN = re.compile(r"##\s*([0-9A-Za-z]+)\s*##")
# ŠŠ 口令（App 专属分享格式：…ŠŠ3vlSXHkwlCnb9ŠŠ…）——网页端无解，检测后给人话引导
SS_PASSCODE_MARK = "ŠŠ"
# 视频文件名非法字符（Windows）
_ILLEGAL = set('\\/:*?"<>|')


def is_ss_passcode(text: str) -> bool:
    """ŠŠ 口令判定：文本带 ŠŠ 标记且没有任何可解析链接（App 专属分享格式）。

    用户实测形态：「【标题】长按复制打开抖音，即可阅读文章 ŠŠ3vlSXHkwlCnb9ŠŠ」——
    网页端无法解析，必须引导用户在 App 内复制链接（v1.6.3 图文一期）。
    """
    return SS_PASSCODE_MARK in (text or "") and not extract_url(text)


def extract_url(text: str) -> str | None:
    """从整段分享文本提取抖音链接。"""
    m = URL_PATTERN.search(text or "")
    return m.group(0) if m else None


def is_pure_passcode(text: str) -> bool:
    """纯口令判定：含 ##码## 且文本中没有任何链接。"""
    return bool(PASSCODE_PATTERN.search(text or "")) and not extract_url(text)


def extract_aweme_id(text_or_url: str) -> str | None:
    """从链接/文本提取 aweme_id（video/note/article 路径或 modal_id 参数）。"""
    s = text_or_url or ""
    m = re.search(r"/(?:video|note|article)/(\d+)", s) or re.search(r"modal_id=(\d+)", s)
    return m.group(1) if m else None


def safe_title_slug(title: str, max_len: int = 40) -> str:
    """标题 → 安全文件名片段（复用分类名的字符黑名单语义）。"""
    slug = re.sub(r'[\\/:*?"<>|#]+', "", (title or "").strip())
    slug = re.sub(r"\s+", " ", slug).strip()
    return (slug[:max_len] or "untitled")


def download_video(video_url: str, dest: Path) -> Path:
    """下载无水印视频（浏览器 UA + Referer；地址有时效，必须解析后立即下载）。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
        "Referer": "https://www.douyin.com/",
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 安全修（20261118）：流式累计上限——解析响应指向异常超长内容时不再无限写盘
    _MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2GB：抖音视频远小于此，纯防异常
    downloaded = 0
    try:
        with httpx.stream("GET", video_url, headers=headers, timeout=60,
                          follow_redirects=True, trust_env=False) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(262144):
                    downloaded += len(chunk)
                    if downloaded > _MAX_DOWNLOAD_BYTES:
                        f.close()
                        dest.unlink(missing_ok=True)
                        raise ApiError("视频下载超过大小上限（2GB）——响应异常已中止并清理半成品")
                    f.write(chunk)
    except httpx.HTTPError as exc:
        raise ApiError(f"视频下载失败（{exc}）——地址有时效，请重新解析后再试") from exc
    # 真伪校验：MP4 文件头（无需 ffprobe）
    with open(dest, "rb") as f:
        head = f.read(12)
    if b"ftyp" not in head:
        dest.unlink(missing_ok=True)
        raise ApiError("下载的文件不是有效 MP4（可能被风控拦截），请稍后重试")
    return dest


# ---- 语音转文字（薄封装：模型与转写在 services/asr.py，三平台共用）----


def transcribe_audio(video_path: Path, punctuate: bool = True) -> str:
    """抖音语音转文字（固定中文提示；无音轨/失败返回空串）。

    v1.7.0 I5：单条入库链路默认 LLM 标点提纯（asr_llm_punctuate 开关）——
    sherpa-onnx 裸推理无标点，提纯后进知识库可读性/检索质量显著提升；
    整夹批量转写传 punctuate=False 跳过（逐条 LLM 调用成本不可控）。
    B站/YouTube 的保底转写直接用 asr.transcribe(path, language=None)。
    """
    from app.services.asr import transcribe

    text = transcribe(video_path, language="zh")
    if punctuate and text:
        from app.services.asr import punctuate_text

        return punctuate_text(text)  # 保留 Transcript 时间轴（str() 降型会丢 segments）
    return text


def copy_ready_text(title: str, desc: str, transcript: str, author: str = "") -> str:
    """组装「一键复制文案」（对标爱媒工具的输出形态）。"""
    parts = []
    if title:
        parts.append(f"【标题】{title}")
    if author:
        parts.append(f"【作者】{author}")
    if desc and desc != title:
        parts.append(f"【文案】{desc}")
    if transcript:
        parts.append(f"【语音转文字】\n{transcript}")
    return "\n\n".join(parts) if parts else ""


def transcribe_by_aweme_id(aweme_id: str, cookie: str = "") -> tuple[str, str]:
    """整夹采集的逐条本地转写（v1.6.3 I2/AS-0）：detail → 最差画质临时下载 → 转写 → 清理。

    与单条入库的 collect_full 不同：收藏夹列表接口不带 play_addr，
    需先走 f2 API/浏览器兜底拿 detail；素材下 video/_temp/ 用完即删。
    返回：(文案, 失败说明)；成功时说明为空串。失败不抛异常（调用方记明细继续）。
    """
    from app.services.video_store import make_asr_temp_dir

    try:
        detail = _resolve_detail(str(aweme_id), cookie)
    except Exception as exc:
        return "", f"详情获取失败（{str(exc)[:60]}）"
    if not detail:
        return "", "详情获取失败（可能已删除/私密或风控拦截）"
    if detail.get("images"):
        return "", "图文作品无语音，跳过转写"
    play_urls = ((detail.get("video") or {}).get("play_addr") or {}).get("url_list") or []
    if not play_urls:
        return "", "无播放地址，无法转写"
    tmp = make_asr_temp_dir()
    try:
        dest = tmp / f"douyin_{aweme_id}.mp4"
        last_err = ""
        for candidate in play_urls[:3]:  # 备用 CDN 轮换（与单条同口径）
            try:
                download_video(candidate, dest)
                break
            except ApiError as exc:
                last_err = str(exc)
        else:
            return "", f"转写素材下载失败（{last_err[:80]}）"
        text = transcribe_audio(dest, punctuate=False)  # 整夹批量：跳过 LLM 提纯控成本
        if not text:
            return "", "本地转写未产出文案"
        return text, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def analyze_gallery_images(image_urls: list[str], title: str = "", desc: str = "",
                           max_images: int = 6) -> tuple[str, str, list[str]]:
    """图文作品的图片下载 + vision LLM 分析（v1.6.3 图文一期）。

    链路：下载前 N 张图（≤6 张控成本）→ 全模态 LLM 逐图解读 → 生成图文总结。
    返回：(总结文本, 失败说明, 本地图片路径列表)；LLM 未配置/失败给降级说明。
    审计修复（X1）：图片是**一次性分析素材**——分析完成（成功/失败）立即清理临时
    目录，绝不残留（原实现成功路径泄漏 vkb_gallery_* 目录且无人清理）；前端画廊
    用远程 URL（extra.images），本地路径无消费者故不再返回。
    """
    from app.services import llm_client

    urls = [u for u in (image_urls or []) if u][:max_images]
    if not urls:
        return "", "无图片可分析", []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
        "Referer": "https://www.douyin.com/",
    }
    local_paths: list[str] = []
    tmp_root = Path(tempfile.mkdtemp(prefix="vkb_gallery_"))
    for i, u in enumerate(urls, start=1):
        try:
            with httpx.stream("GET", u, headers=headers, timeout=20,
                              follow_redirects=True, trust_env=False) as r:
                r.raise_for_status()
                p = tmp_root / f"img_{i}.jpg"
                with open(p, "wb") as f:
                    for chunk in r.iter_bytes(65536):
                        f.write(chunk)
                # 审计加固（X11）：魔数校验——HTML 风控页/坏图不喂 vision
                # （JPEG=FFD8FF / PNG=89504E47 / WebP=RIFF）
                with open(p, "rb") as f:
                    head = f.read(12)
                is_img = head[:3] == b"\xff\xd8\xff" or head[:4] == b"\x89PNG" or \
                    (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
                if not is_img or p.stat().st_size < 1024:
                    p.unlink(missing_ok=True)
                    continue
                local_paths.append(str(p))
        except Exception as exc:
            logger.info("图文图片 %s 下载失败（跳过）：%s", i, str(exc)[:80])
    if not local_paths:
        shutil.rmtree(tmp_root, ignore_errors=True)
        return "", "图片下载全部失败（可能被风控拦截）", []
    if not llm_client.is_configured():
        shutil.rmtree(tmp_root, ignore_errors=True)
        return "", "未配置 LLM——图文总结需要先在设置配置模型", []
    prompt = (
        "以下是同一条抖音图文作品的配图。请通读图片内容（文字/截图/步骤图等），"
        f"结合标题「{title[:60]}」与文案「{desc[:120]}」，输出这篇图文的内容总结："
        "主题、关键信息点、可复用的干货；300 字以内，分点表述。"
        "若图片与标题/文案无关或全是广告，请如实说明。"
    )
    try:
        summary = llm_client.chat_vision(prompt, local_paths)
    except Exception as exc:
        # B-13 修（20261124）：模型不支持识图（如 GLM text-only 报 code 1210
        # 「messages.content.type 参数非法」）时降级纯文本总结（标题+desc），
        # 总结能力不丢；提示如实说明降级原因。
        logger.info("vision 分析失败，降级纯文本总结：%s", exc)
        try:
            fb_prompt = (
                f"以下是一篇抖音图文作品的标题与文案（图片暂无法识读）："
                f"标题「{title[:60]}」，文案「{desc[:120]}」。"
                "请据此输出内容总结：主题、关键信息点、可复用的干货；"
                "300 字以内分点表述；若信息不足请如实说明。"
            )
            fb = llm_client.chat([{"role": "user", "content": fb_prompt}])
            summary = (fb.get("content") or "").strip()
            if summary:
                shutil.rmtree(tmp_root, ignore_errors=True)
                return summary, "（当前模型不识图，已用标题+文案纯文本总结）", []
        except Exception:
            pass
        shutil.rmtree(tmp_root, ignore_errors=True)
        return "", f"vision 分析失败：{str(exc)[:80]}", []
    if not (summary or "").strip():
        shutil.rmtree(tmp_root, ignore_errors=True)
        return "", "vision 未产出总结", []
    # 审计修复（X1）：分析完成立即清理一次性素材（成功路径同样不残留）
    shutil.rmtree(tmp_root, ignore_errors=True)
    return summary.strip(), "", []


# ---- 主流程 ----


def collect_single(share_text: str, save_dir: Path, ai_level: str = "basic",
                   fetch_transcript: bool = True, mode: str = "extract_only") -> dict:
    """单条采集全流程：解析 → 下载 → 转写 → RawVideo（含文案）。

    参数：share_text — 用户粘贴的整段分享文本（自动提取链接/拦截纯口令）
          save_dir — 落盘目录（video/{douyin}/{分类}/；模式一下不使用）
          fetch_transcript — 是否本地转写（faster-whisper）
          mode — 视频下载策略（video_store.POLICY_VALUES，全局设置驱动）：
            keep         模式三：下载到 save_dir 长期保留
            temp         模式二：同样下载到 save_dir，但**不在此删**——调用方
                         在「字幕+身份证均成功落库」后删除；失败保留并提示
            extract_only 模式一：下载到系统临时目录仅喂 ASR，finally 立即清理
                         （抖音无平台字幕接口，ASR 必须有完整素材）；进程被杀
                         的残留由启动时 cleanup_orphan_asr_temps 兜底
    返回：{"raw": RawVideo, "video_path": str, "transcript": str, "copy_text": str,
           "video_cleaned": bool, "temp_video": bool, "seconds": 耗时}
    异常：ApiError（口令/解析失败/下载失败，均已中文说明）
    """
    from app.models import DouyinAccount

    t0 = time.time()
    text = (share_text or "").strip()

    # 1) 纯口令拦截（无链接的 ##码## 文本——App 专属格式，网页端无法解析）
    if is_pure_passcode(text):
        code = (PASSCODE_PATTERN.search(text) or [None, ""])[1]
        raise ApiError(
            f"检测到纯口令码（##{code}##），无法识别。请在抖音点【分享 → 复制链接】"
            f"获取带 https://v.douyin.com/ 的文本后再粘贴",
            code=1002,
        )

    url = extract_url(text)
    aweme_id = extract_aweme_id(url or text)
    if not url and not aweme_id:
        raise ApiError("未在文本中找到抖音链接——请粘贴包含 v.douyin.com 或 douyin.com/video 的分享文本", code=1002)
    if not aweme_id:
        # 短链：跟随 302 拿落地页（iesdouyin 分享域）
        try:
            r = httpx.get(url, timeout=10, follow_redirects=True, trust_env=False,
                          headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"})
            aweme_id = extract_aweme_id(str(r.url)) or extract_aweme_id(r.text[:5000])
        except httpx.HTTPError as exc:
            raise ApiError(f"短链展开失败：{exc}") from exc
        if not aweme_id:
            raise ApiError("短链展开后未找到视频 ID——请确认链接是视频/图文分享而非收藏夹页面", code=1002)

    # 2) 详情获取（D-R1 修复）：f2 API 通道优先 + 浏览器通道兜底（见 _resolve_detail）
    cookie = ""
    try:
        acc = DouyinAccount.query.filter_by(user_id=1, is_active=1).first()
        cookie = __import__("app.services.crypto_service", fromlist=["x"]).try_decrypt(
            acc.cookie_cipher) or "" if acc else ""
    except Exception:
        pass
    detail = _resolve_detail(aweme_id, cookie)
    if not detail:
        raise ApiError(f"视频 {aweme_id} 解析失败——可能已删除/私密，或风控拦截", code=1002)

    author = (detail.get("author") or {}).get("nickname") or ""
    title = (detail.get("desc") or "").split("#")[0].strip() or (detail.get("desc") or "")[:60]
    v = detail.get("video") or {}
    play_urls = (v.get("play_addr") or {}).get("url_list") or []

    # 图文笔记（图集形态）：有 images 数组——不下载、无语音，
    # 正文即 desc（subtitle_text 留空不造转写文案，duration_ms 留 None 不造时长）；
    # 图片 URL 进 extra.images（≤9 张）供前端画廊展示
    images: list[str] = []
    for it in (detail.get("images") or [])[:9]:
        if isinstance(it, dict):
            urls = it.get("url_list") or []
            if urls and urls[0]:
                images.append(str(urls[0]))
        elif isinstance(it, str) and it:
            images.append(it)  # 兼容 URL 直出形态
    # 图集判定（2026-11-10 T51.2 实测修复 bug③）：**有图即图集**——
    # 真实图文作品的 video.play_addr 常带动效/配乐占位 URL，此前「有图无视频」
    # 判定（not play_urls）被占位 URL 骗过 → 图文误走下载报「不是有效 MP4」
    is_gallery = bool(images)

    # 3) 下载落盘（文件名：平台标识_视频ID_标题.mp4；同名去重不覆盖）
    #    0.6c 复用：视频根下已有同 ID 文件 → 直接用旧文件转写，零下载；
    #    模式一下不落 video 目录：系统临时目录专用 ASR 现场，finally 清理
    #    （下载失败也在清理范围内——历史上下载抛异常会跳过 finally 留下空目录残留）
    from app.services.video_store import find_existing_video

    temp_dir = None
    dest = None
    transcript = ""
    downloaded = False      # 本次是否真实下载（temp 删除只删本次下载的，防误删 keep 存量）
    video_reused = False
    existing = find_existing_video("douyin", aweme_id)
    if existing is not None:
        # 0.6c 复用：extract_only 也用旧文件转写——不下载、不删旧文件
        dest = existing
        video_reused = True
        logger.info("视频 %s 已有本地文件，复用免下载：%s", aweme_id, existing)
    elif mode == "extract_only":
        from app.services.video_store import make_asr_temp_dir

        temp_dir = make_asr_temp_dir()  # 0.1：video/_temp/ 下（替代系统 %TEMP%）
        dest = temp_dir / f"douyin_{aweme_id}_{safe_title_slug(title)}.mp4"
    else:
        dest = dedup_dest(save_dir, f"douyin_{aweme_id}_{safe_title_slug(title)}.mp4")

    # v1.6.3 图文一期：/article/ 形态（网页版图文文章）——视频取不到时降级仅正文入库
    is_article = "/article/" in (text or "")
    download_degrade = ""  # 降级说明（article 下载失败/无有效视频时非空）
    try:
        # T51.2 修复：图集（有图）绝不下载——占位 play_urls 也会走到这里，
        # 守卫与 is_gallery 判定配套（否则图文误走下载报「不是有效 MP4」）
        if is_gallery:
            dest = None
            logger.info("图文作品 %s（图集形态），跳过下载与转写", aweme_id)
        elif not video_reused and play_urls:
            # 备用地址轮换：play_addr.url_list 通常含 2~3 个 CDN，逐个尝试；
            # 全部失败后延时重试首选地址一次（CDN 瞬时风控常在数秒后放行）
            for candidate in play_urls[:3]:
                try:
                    download_video(candidate, dest)
                    downloaded = True
                    break
                except ApiError as exc:
                    logger.info("下载地址失败，尝试备用地址：%s", str(exc)[:80])
                    continue
            else:
                try:
                    time.sleep(3)
                    download_video(play_urls[0], dest)
                    downloaded = True
                except ApiError as exc:
                    # 降级判定：/article/ 形态，或 detail 无时长（手机图文短链展开成
                    # /video/ 形态的占位 play_addr）——desc 就是内容主体，降级入库
                    # 明示原因，不再报「不是有效 MP4」死路；真视频（有时长）仍报错可重试
                    if is_article or not (v.get("duration") or 0):
                        dest = None
                        download_degrade = f"图文作品视频不可取（{str(exc)[:60]}），已按正文降级入库"
                        logger.info("article/图文 %s 视频下载失败，降级仅正文入库：%s", aweme_id, exc)
                    else:
                        raise
        elif not video_reused:
            dest = None
            if is_article:
                download_degrade = "图文文章无可下载视频，已按正文降级入库"
            logger.info("视频 %s 无播放地址（图集/失效），跳过下载", aweme_id)

        # 4) 语音转文字（有视频才转；抖音无平台字幕接口，ASR 是唯一文案来源）
        if fetch_transcript and dest:
            try:
                transcript = transcribe_audio(dest)
            except Exception as exc:
                # ASR 崩溃降级：文案空、流程继续（模式一的临时文件由 finally 保证清理）
                logger.info("语音转文字异常（降级空文案）：%s", exc)
    finally:
        # 模式一：无论下载/转写成功或失败，临时现场立即清理（需求五：不留残留）；
        # 复用旧文件不在此删（temp_dir 为 None），存量由 0.6d 播放/用户管理
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
            dest = None  # 临时文件已清，video_path 一律不外泄

    # 模式一仅在「本次下载且临时文件已清」时置位；复用存量文件不算 cleaned
    video_cleaned = mode == "extract_only" and temp_dir is not None and downloaded

    # v1.6.3 图文一期：图文作品（有图无语音）→ 图片下载 + vision LLM 分析拿总结。
    # 总结写进 subtitle_text（进知识库/问答检索链路），失败明示降级原因不静默。
    gallery_note = ""
    extra_gallery: dict = {}
    if is_gallery and fetch_transcript and not transcript:
        summary, v_err, _local_imgs = analyze_gallery_images(images, title=title,
                                                             desc=detail.get("desc") or "")
        if summary:
            transcript = summary
            gallery_note = "（图文已用 vision 模型分析配图生成总结）"
            extra_gallery = {"content_chain": {"vision": "ok"}}
        else:
            gallery_note = f"（图文总结未生成：{v_err}——正文 desc 已入库）"
            extra_gallery = {"content_chain": {"vision": "failed",
                                               "vision_reason": v_err}}

    # 5) 组装 RawVideo（文案进 subtitle_text）
    # 官方 AI 总结（用户想法链 2026-11-09）：detail API 无此字段（7 候选全空）——
    # 先取 mapper 候选路径，空则抓「章节要点」面板（官方 AI 生成，约 25s）；
    # 开关 ai_summary_on_import（默认开）；批量场景建议用批量补全 API 慢速跑
    ai_sum = ""
    try:
        from app.adapters.douyin.mapper import _extract_ai_summary

        ai_sum = _extract_ai_summary(detail)[0]
    except Exception as exc:
        logger.debug("mapper AI 总结候选未命中：%s", exc)
    if not ai_sum:
        try:
            from app.services import settings_service as _ss

            if _ss.get("ai_summary_on_import", "1") == "1":
                from app.services import douyin_ai_summary as _das

                ai_sum = _das.fetch_ai_summary(str(aweme_id), cookie=cookie)
                if ai_sum:
                    logger.info("官方 AI 总结已抓取（章节要点面板）aweme=%s", aweme_id)
        except Exception as exc:
            logger.info("官方 AI 总结抓取失败（不阻塞入库）：%s", str(exc)[:80])
    stats = detail.get("statistics") or {}
    create_time = detail.get("create_time")
    publish = None
    try:
        publish = datetime.fromtimestamp(int(create_time)) if create_time else None
    except (TypeError, ValueError, OSError):
        pass
    v_url_list = (v.get("cover") or v.get("origin_cover") or {}).get("url_list") or []
    # 图集封面：video.cover 缺失时取第一张图（图文笔记封面即首图）
    cover_url = v_url_list[0] if v_url_list else (images[0] if images else "")
    extra = {"download_path": str(dest) if dest else None, "via": "browser_collect"}
    if images:
        extra["images"] = images
    extra.update(extra_gallery)  # 图文 vision 链路状态（ok/failed+原因）
    raw = RawVideo(
        aweme_id=str(aweme_id),
        title=title or (detail.get("desc") or "")[:80],
        desc_text=detail.get("desc") or "",
        author_nickname=author,
        sec_uid=str((detail.get("author") or {}).get("sec_uid") or (detail.get("author") or {}).get("uid") or ""),
        # 图文笔记页面是 /note/ 形态（/video/ 链接对图集会 404）
        video_url=(f"https://www.douyin.com/note/{aweme_id}" if is_gallery
                   else f"https://www.douyin.com/video/{aweme_id}"),
        cover_remote_url=cover_url,
        digg_count=_to_int(stats.get("digg_count")),
        collect_count=_to_int(stats.get("collect_count")),
        comment_count=_to_int(stats.get("comment_count")),
        share_count=_to_int(stats.get("share_count")),
        play_count=_to_int(stats.get("play_count")),
        duration_ms=_to_int(v.get("duration")) or None,
        publish_time=publish,
        subtitle_text=transcript or None,
        subtitle_segments=list(getattr(transcript, "segments", []) or []),
        platform_ai_summary=ai_sum or None,
        extra=extra,
    )
    copy_text = copy_ready_text(raw.title, raw.desc_text, transcript, author)
    # 降级说明合并（图文 vision 结果 / article 下载降级——给调用方 msg 拼接）
    gallery_note = "；".join(x for x in (gallery_note, download_degrade) if x)
    return {
        "raw": raw,
        "video_path": str(dest) if dest else None,
        "video_size": dest.stat().st_size if dest else 0,
        "video_cleaned": video_cleaned,  # 模式一：临时文件已即时清理（复用存量时为 False）
        "temp_video": mode == "temp",    # 模式二：调用方在身份证+字幕落库后删除 video_path
        "video_reused": video_reused,    # 0.6c：本次命中存量文件、未下载
        "downloaded": downloaded,        # 0.6c：本次真实下载（temp 删除只删本次的）
        "transcript": transcript,
        "gallery_note": gallery_note,    # 图文 vision 链路人话说明（调用方拼进 msg）
        "copy_text": copy_text,
        "seconds": int(time.time() - t0),
    }


def _to_int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None
