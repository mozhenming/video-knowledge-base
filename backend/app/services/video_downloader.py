"""
视频下载服务（yt-dlp 统一通道）

职责：B站/YouTube 单条入库时的视频文件下载（设置开关控制，默认关）。
- yt-dlp 用当前 venv 的 python -m yt_dlp（与 youtube adapter 同一套子进程基建）
- B站（无登录）为 DASH 分离流：合并音视频轨需要 ffmpeg——优先系统 ffmpeg，
  其次 imageio-ffmpeg 自带静态二进制（requirements 已含）；都没有时 B站明确报错、
  YouTube 回退 360P 单文件格式
- B站：传 SESSDATA Cookie 头可下高清；YouTube：继承进程代理环境变量
- 失败抛 ApiError（中文说明），由调用方决定入库降级
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
from pathlib import Path

from app.utils.result import ApiError

logger = logging.getLogger(__name__)

_ILLEGAL = set('\\/:*?"<>|')  # Windows 文件名非法字符

# 0.6 下载画质（仅模式三 keep 生效；模式一/二转写下载固定最低画质）
QUALITY_KEY = "video_quality"
QUALITY_VALUES = ("480p", "720p", "1080p", "max")
QUALITY_DEFAULT = "480p"
_QUALITY_HEIGHT = {"worst": 240, "480p": 480, "720p": 720, "1080p": 1080, "max": 1000000}


def _fmt_args_for(quality: str, ffmpeg: str | None, is_bili: bool) -> list[str]:
    """画质 → yt-dlp -f 表达式（0.6）。

    - worst：转写专用最低画质（音轨完整即可，省流量；无 ffmpeg 时单文件兜底）
    - 480p/720p/1080p/max：高度上限档；max 不限高
    - 无 ffmpeg 时（无法合并分离流）：B站直接报错（既有行为），YouTube 单文件兜底
    """
    if ffmpeg:
        # 对账实锤（20261120）：worst 是转写专用档——转写只需要音轨。
        # 旧表达式 bv*[height<=240] 对「最低画质为 360p 的视频」无匹配视频流，
        # 组合失败后 /b 兜底落到纯视频单流 → 下载产物无声 → ASR 报「文件无音频轨」。
        # 转写档改为音轨优先（ba）/无音轨再任意流；画质档行为不变。
        if quality == "worst":
            return [
                "-f", "ba/b",
                "--merge-output-format", "mp4",
                "--ffmpeg-location", ffmpeg,
            ]
        h = _QUALITY_HEIGHT.get(quality, 480)
        return [
            "-f", f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/b",
            "--merge-output-format", "mp4",
            "--ffmpeg-location", ffmpeg,
        ]
    if is_bili:
        raise ApiError(
            "B站视频是音视频分离流，合并需要 ffmpeg——本机未找到。"
            "请安装 ffmpeg 或在设置中关闭 B站下载开关", code=1002)
    return ["-f", "b[ext=mp4]/b"]


def safe_filename(title: str, max_len: int = 50) -> str:
    """标题 → 安全文件名片段（与 douyin_collector.safe_title_slug 同语义）。"""
    slug = re.sub(r'[\\/:*?"<>|#]+', "", (title or "").strip())
    slug = re.sub(r"\s+", " ", slug).strip()
    return (slug[:max_len] or "untitled")


def _yt_dlp_argv() -> list[str]:
    """yt-dlp 子进程命令（用当前 venv 的 python -m yt_dlp）。

    红线修复（2026-11-08）：缺 --cache-dir 时 yt-dlp 缓存落 %APPDATA%（C 盘）——
    与 adapters/youtube/client.py 同口径改道到统一 cache/ytdlp（可见可清）。
    """
    from app.services.storage_service import cache_dir

    cache = cache_dir() / "ytdlp"
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.info("yt-dlp 缓存目录创建失败（回落默认位置）：%s", exc)
    # B-05 修（20261124）：PyInstaller frozen 形态 sys.executable=vkb.exe 自身，
    # [sys.executable, "-m", "yt_dlp"] 会被 argparse 当未知参数打 usage 挂掉（安装版特有）——
    # frozen 时改走打包进来的官方 yt-dlp.exe（packaging/bin/yt-dlp.exe，vkb.spec binaries）。
    if getattr(sys, "frozen", False):
        exe = Path(getattr(sys, "_MEIPASS", ".")) / "yt-dlp.exe"
        if exe.exists():
            return [str(exe), "--no-warnings", "--cache-dir", str(cache)]
        raise ApiError("yt-dlp.exe 未打包进安装目录（构建缺陷），无法下载视频", code=1002)
    return [sys.executable, "-m", "yt_dlp", "--no-warnings",
            "--cache-dir", str(cache)]


def _locate_ffmpeg() -> str | None:
    """ffmpeg 定位：系统 PATH → imageio-ffmpeg 自带静态二进制 → None。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _proxy_env(platform: str) -> dict:
    """子进程环境变量：YouTube 需继承系统代理；B站（国内直连）必须剥离——
    否则 mcdn CDN 节点走 SOCKS 代理会 503/超时（与 bilibili adapter 的
    trust_env=False 同一策略）。"""
    env = dict(os.environ)
    if platform == "bilibili":
        for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                  "ALL_PROXY", "all_proxy"):
            env.pop(k, None)
    return env


async def download_via_ytdlp(url: str, dest_dir: Path, vid: str, title: str = "",
                             cookie: str = "", timeout: float = 900.0,
                             platform: str = "youtube",
                             quality: str | None = None) -> tuple[Path, bool]:
    """yt-dlp 下载视频到 dest_dir/{platform}_{vid}_{标题}.mp4。

    参数：url — 视频页链接（yt-dlp 自行解析流地址）
          vid — 平台视频 ID（用于稳定的产物文件名）
          cookie — B站 SESSDATA 等登录态（空=游客，B站仅 480P）
          quality — 画质档（0.6）：worst/480p/720p/1080p/max；None=读设置。
            模式三（keep）读用户设置；模式一/二（转写素材）固定 worst 省流量。
    返回：(落盘文件绝对路径, 是否本次真实下载)——0.6c 复用命中存量文件时
          返回 (旧文件, False)，零下载；新下载返回 (新文件, True)。
    异常：ApiError — 下载失败/超时/产物校验失败

    B站 CDN 偶发 503/超时：自动换 CDN 节点重试一次；每次失败清理残留中间
    文件（.f<id> 分离流），防止失败垃圾堆积。
    """
    from app.services.video_store import dedup_dest, find_existing_video

    # argv 注入防御：url 必须是 http(s) 链接
    # （`-` 开头的伪造链接会被 yt-dlp 当选项解析，如 --exec=任意命令）
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        raise ApiError(f"链接格式非法：{u[:60]}", code=1002)

    # 0.6c 复用：视频根下已有同（平台+ID）文件 → 直接返回，零下载
    existing = find_existing_video(platform, vid)
    if existing is not None:
        logger.info("%s 视频 %s 已有本地文件，复用免下载：%s", platform, vid, existing)
        return existing, False

    if quality is None:
        # 0.6：未显式指定时读设置（模式三的调用方传 None）
        from app.services import settings_service

        q = (settings_service.get(QUALITY_KEY, QUALITY_DEFAULT) or "").strip().lower()
        quality = q if q in QUALITY_VALUES else QUALITY_DEFAULT

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    # 文件名规范：平台标识_视频ID_标题（去 Windows 非法字符）；同名去重不覆盖
    final_dest = dedup_dest(dest_dir, f"{platform}_{vid}_{safe_filename(title)}.mp4")
    stem = final_dest.stem

    ffmpeg = _locate_ffmpeg()
    fmt_args = _fmt_args_for(quality, ffmpeg, "bilibili.com" in url)
    if not ffmpeg and "bilibili.com" not in url:
        logger.info("未找到 ffmpeg，YouTube 回退 360P 单文件下载")

    is_bili = "bilibili.com" in url
    # B站 CDN 候选（mcdn P2P 边缘节点不稳定，强制传统 CDN，失败轮换）
    upcdn_tries = ["bda2", "qn"] if is_bili else [None]
    last_err = "未知错误"

    for i, upcdn in enumerate(upcdn_tries):
        argv = [*_yt_dlp_argv(),
            "--no-playlist",       # 单视频页不吃列表
            *fmt_args,
            "--no-part", "--no-continue",  # B站 CDN 对断点续传 Range 返回 416，直接整文件写
            "--socket-timeout", "30",
            "-o", str(dest_dir / f"{stem}.%(ext)s"),
        ]
        if upcdn:
            argv += ["--extractor-args", f"bilibili:upcdn={upcdn}"]
        if cookie.strip():
            # B站高清流需要登录态：直接注入 Cookie 头（yt-dlp 不依赖浏览器 profile）
            argv += ["--add-headers", f"Cookie: {cookie.strip()}"]
        # argv 注入防御：`--` 之后 url 只按位置参数解析——伪造链接若以 `-` 开头
        # 不会被当成 yt-dlp 选项（如 --exec 可执行任意命令）
        argv += ["--", url]

        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=_proxy_env(platform),
            creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError as exc:  # UP041: asyncio.TimeoutError 是其别名
            proc.kill()
            raise ApiError(f"视频下载超时（>{int(timeout)}s），已中止——可在设置中关闭下载开关后重试",
                           code=1002) from exc

        # 产物定位：优先精确的合并产物 {stem}.mp4；对账实锤（20261120）：
        # worst 转写档下载纯音轨产物是 .m4a——只认 .mp4 会把成功下载误判为失败
        # （stderr 又只剩 Deprecated 警告 → 错误信息完全失真）。
        # 审核 P1 修（20261120）：glob(f"{stem}.*") 把 [01] 等字符当 glob 通配类——
        # 改用 iterdir() 字面前缀匹配；审核 P2 修：按场景限制扩展名——
        # keep 模式下游全链只认 _ALLOWED_VIDEO_EXT，worst 转写档额外放行音频
        _stem_prefix = stem + "."
        _VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".ts"}
        _AUDIO_EXTS = {".m4a", ".aac", ".mp3", ".wav", ".opus", ".ogg"}
        _allowed = _VIDEO_EXTS | _AUDIO_EXTS if quality == "worst" else _VIDEO_EXTS
        def _find_product(_stem_prefix=_stem_prefix, _allowed=_allowed):
            # B-01 修（20261124）B023：循环变量改函数默认参绑定（闭包引用循环变量的晚绑定坑）
            for f in dest_dir.iterdir():
                if not f.name.startswith(_stem_prefix) or f.stat().st_size <= 0:
                    continue
                if f.suffix.lower() not in _allowed:
                    continue
                # 排除 .f<id> 中间件（如 xxx.f30016.m4a）——只有合并产物才是成品
                rest = f.name[len(_stem_prefix):]
                first_seg = rest.split(".")[0]
                if first_seg.startswith("f") and first_seg[1:].isdigit():
                    continue
                return f
            return None
        exact = dest_dir / f"{stem}.mp4"
        if proc.returncode == 0 and exact.exists() and exact.stat().st_size > 0:
            return exact, True
        if proc.returncode == 0:
            product = _find_product()
            if product:
                return product, True

        # 错误提取：过滤 yt-dlp 的 Deprecated/警告行——曾把真实错误盖住导致排障失焦（对账实锤）
        lines = [ln for ln in err.decode("utf-8", "replace").strip().splitlines()
                 if ln.strip() and "Deprecated Feature" not in ln and not ln.startswith("WARNING")]
        last_err = (lines[-1] if lines else (err.decode("utf-8", "replace").strip().splitlines() or ["未知错误"])[-1])[:160]
        if proc.returncode == 0 and "bilibili.com" not in url:
            # 非合并平台正常退出但产物缺失：无重试意义
            break

        # 失败：清理残留分离流中间文件（视频/音频半成品），再换 CDN 重试
        for junk in dest_dir.iterdir():
            if not junk.name.startswith(_stem_prefix):
                continue
            try:
                junk.unlink()
            except OSError as exc:
                logger.info("残留中间文件清理失败（忽略）：%s", exc)
        if i < len(upcdn_tries) - 1:
            logger.info("视频下载失败（换 CDN 重试）：%s", last_err)

    # 1.6 O2 直播回放/HLS：指定格式不可用（直播流无普通 mp4 轨）→ 宽松格式兜底重试一次
    # 对账实锤（20261120）：B站是 DASH 音视频分离流，没有单一 best 合成文件——
    # `-f best` 必然再次 not available，兜底形同虚设（转写 failed=1 实证）。
    # B站改用「任意视频流+任意音轨/任意单流」；其余平台维持 best（YouTube 单文件场景）。
    if "Requested format" in last_err or "requested format" in last_err.lower():
        fallback_fmt = "bv*+ba/b" if is_bili else "best"
        logger.info("指定格式不可用（直播回放/HLS/限流场景），改用 %s 格式重试", fallback_fmt)
        argv = [*_yt_dlp_argv(),
            "--no-playlist", "-f", fallback_fmt,
            "--no-part", "--no-continue",
            "--socket-timeout", "30",
            "-o", str(dest_dir / f"{stem}.%(ext)s"),
        ]
        if cookie.strip():
            argv += ["--add-headers", f"Cookie: {cookie.strip()}"]
        argv += ["--", url]  # argv 注入防御（同上：url 只按位置参数解析）
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=_proxy_env(platform),
            creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
        )
        try:
            _, err2 = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError as exc:
            proc.kill()
            raise ApiError(f"视频下载超时（>{int(timeout)}s），已中止——可在设置中关闭下载开关后重试",
                           code=1002) from exc
        exact = dest_dir / f"{stem}.mp4"
        if proc.returncode == 0 and exact.exists() and exact.stat().st_size > 0:
            return exact, True
        # 审核 P2 修：复用 _find_product（字面前缀匹配+扩展名白名单+.f<id> 排除），
        # 替代 glob(f"{stem}.*")——B站标题含 [01] 时 glob 会失配
        if proc.returncode == 0:
            product = _find_product()
            if product:
                return product, True
        # 错误提取同样过滤警告行（与主循环一致）
        lines2 = [ln for ln in err2.decode("utf-8", "replace").strip().splitlines()
                  if ln.strip() and "Deprecated Feature" not in ln and not ln.startswith("WARNING")]
        last_err = (lines2[-1] if lines2 else last_err)[:160]

    if "合并" in last_err or "音轨" in last_err:
        raise ApiError(f"视频下载失败：{last_err}", code=1002)
    # 1.6 O3：403 多为代理出口 IP 被拒——给换节点提示
    hint = "（B站 CDN 偶发不稳定，可重试一次）"
    if "403" in last_err or "Forbidden" in last_err:
        hint = "（403 多为代理出口 IP 被拒——请更换代理节点后重试）"
    raise ApiError(f"视频下载失败：{last_err}{hint}", code=1002)


def download_platform_video(platform: str, page_url: str, vid: str, title: str,
                            dest_dir: Path, cookie: str = "",
                            quality: str | None = None) -> tuple[Path, bool]:
    """同步包装（Flask 视图内 asyncio.run 调用风格一致）。返回 (路径, 是否本次下载)。"""
    return asyncio.run(download_via_ytdlp(page_url, dest_dir, vid, title, cookie,
                                          platform=platform, quality=quality))
