# -*- coding: utf-8 -*-
"""
YouTube 客户端（PlatformAdapter 契约子集实现）

职责：视频元数据（yt-dlp 子进程）、播放列表批量（--flat-playlist）、
     字幕文案（youtube-transcript-api 主力 + yt-dlp 字幕降级）。
网络策略（与抖音/B站相反）：YouTube 国内必须走代理——子进程与 transcript
     请求**保留系统代理**（v2rayN 的 SOCKS/HTTP 环境变量），socksio 已装。
免登录：公开视频/播放列表/自动字幕全部无需账号。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from app.adapters.base import CollectsFolder, RawVideo

logger = logging.getLogger(__name__)

_YT_URL = "https://www.youtube.com/watch?v="


def _yt_dlp_argv(player_client: str | None = None) -> list[str]:
    """yt-dlp 子进程命令（用当前 venv 的 python -m yt_dlp）。

    --cache-dir 显式指到项目 cache/ytdlp——yt-dlp 默认缓存在
    %APPDATA%/yt-dlp（C 盘用户目录，不可见不可控）；改道后随「清理缓存」按钮统一管理。
    player_client（2026-11 第一轮收口实测）：默认不指定（web 客户端）——T39.6 当年强制
    tv,mweb 规避 SABR/PO Token 403，如今该组合反而触发「The page needs to be reloaded」
    bot 检测（实测 web 客户端可正常拿元数据与字幕）。改为 web 优先，403 类失败再降级
    tv,mweb 重试一次（见 _dump_json），字幕侧不降级（youtube-transcript-api 主力）。
    """
    from app.services.storage_service import cache_dir

    cache = cache_dir() / "ytdlp"  # 动态解析（跟随用户自定义缓存路径设置）
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # 建失败则 yt-dlp 回落默认位置，不阻断采集
    # B-05 修（20261124，与 video_downloader 同款）：frozen 形态 sys.executable=vkb.exe
    # 自身，[sys.executable, "-m", "yt_dlp"] 打 usage 挂——走打包进来的官方 yt-dlp.exe
    if getattr(sys, "frozen", False):
        _exe = Path(getattr(sys, "_MEIPASS", ".")) / "yt-dlp.exe"
        if _exe.exists():
            argv = [str(_exe), "--no-warnings", "--cache-dir", str(cache)]
        else:
            raise RuntimeError("yt-dlp.exe 未打包进安装目录（构建缺陷），无法解析 YouTube")
    else:
        argv = [sys.executable, "-m", "yt_dlp", "--no-warnings", "--cache-dir", str(cache)]
    # P1-0d（20261111）：代理配置注入——此前 yt-dlp 只认环境变量代理，VPN 为系统代理/
    # 本地 SOCKS 模式时 YouTube 120s 超时且无处配置（死胡同）；设置→高级 network_proxy
    # 形如 socks5://127.0.0.1:12450 或 http://host:port，空则回落环境变量
    try:
        from app.services import settings_service

        proxy = (settings_service.get("network_proxy", "") or "").strip()
        if proxy:
            argv += ["--proxy", proxy]
    except Exception as _exc:  # 设置读取失败不阻断（回落环境变量代理）
        logging.getLogger(__name__).debug("代理设置读取失败（回落环境变量）：%s", _exc)
    if player_client:
        argv += ["--extractor-args", f"youtube:player_client={player_client}"]
    return argv


def _proxy_env() -> dict:
    """保留代理环境变量（YouTube 需要；若系统无代理则原样）。"""
    env = dict(os.environ)
    # yt-dlp 走 socks 需要 PySocks（已装）；无需额外处理
    return env


class YoutubeClient:
    """YouTube 采集客户端。"""

    platform = "youtube"

    # ---- 元数据 ----

    async def _dump_json(self, url: str, flat: bool = False, timeout: float = 120.0) -> list[dict]:
        """跑 yt-dlp --dump-json，返回 JSON 行列表。"""
        # argv 注入防御：url 必须是 http(s) 或 ytsearch 伪协议（站内搜索入口）；
        # `--` 后只按位置参数解析，无 shell，伪协议无注入面（报告#10：白名单漏放
        # ytsearch 导致整条 YouTube 站内搜索必然失败）
        u = (url or "").strip()
        if not (u.startswith(("http://", "https://")) or u.startswith("ytsearch")):
            raise RuntimeError(f"链接格式非法：{u[:60]}")
        argv = _yt_dlp_argv() + ["--dump-json"]
        if flat:
            argv.append("--flat-playlist")
        argv += ["--", u]
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=_proxy_env(),
            creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError(f"yt-dlp 请求超时（{timeout}s）——网络不通或代理不稳定") from None
        if proc.returncode != 0:
            err_full = err.decode("utf-8", "replace")
            err_text = err_full[:200]
            # 2026-11 第一轮收口：web 客户端遇 403/SABR/PO Token 类失败时降级 tv,mweb
            # 重试一次（T39.6 能力保留）；「needs to be reloaded」是 tv,mweb 的 bot 检测
            # 症状，不在降级触发范围。
            # 匹配用完整 stderr 且不分大小写（评审：bot 症状是「Sign in…」大写 S，
            # 关键词也可能出现在 200 字符截断之后）
            low = err_full.lower()
            if any(k in low for k in ("403", "sabr", "po token", "sign in")):
                argv_tv = _yt_dlp_argv(player_client="tv,mweb") + ["--dump-json"]
                if flat:
                    argv_tv.append("--flat-playlist")
                argv_tv += ["--", u]
                proc = await asyncio.create_subprocess_exec(
                    *argv_tv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    env=_proxy_env(),
                    creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
                )
                try:
                    out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                except asyncio.TimeoutError:
                    proc.kill()
                    raise RuntimeError(f"yt-dlp 请求超时（{timeout}s）——网络不通或代理不稳定") from None
            if proc.returncode != 0:
                raise RuntimeError(f"yt-dlp 失败({proc.returncode}): {err.decode('utf-8', 'replace')[:200]}")
        lines = [json.loads(ln) for ln in out.decode("utf-8", "replace").splitlines() if ln.strip()]
        return lines

    async def get_video_detail(self, vid: str) -> RawVideo | None:
        """单视频详情：接受 11 位 ID / watch?v= / youtu.be / shorts 链接。"""
        vid = _normalize_yt_id(vid)
        if not vid:
            return None
        rows = await self._dump_json(_YT_URL + vid)
        return _raw_from_ytdlp(rows[0]) if rows else None

    # ---- 站内搜索（v11 平台范围：ytsearch 快速入口） ----

    class YouTubeUnreachableError(RuntimeError):
        """网络不可达（典型：无代理环境）——上层转为「请连接 VPN/代理」提示。"""

    async def search_posts(self, keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
        """YouTube 站内搜索：yt-dlp `ytsearch{N}:关键词` flat 模式（秒级）。

        需要系统代理可达 YouTube；不可达抛 YouTubeUnreachableError。
        """
        n = min(max(count, 1), 20)
        try:
            # 60s：ytsearch 冷启动（代理握手+列表页）偶发超过 45s，放宽防误判
            rows = await self._dump_json(f"ytsearch{n}:{keyword}", flat=True, timeout=60)
        except RuntimeError as exc:
            msg = str(exc)
            low = msg.lower()
            if "超时" in msg or "timed out" in low or "timeout" in low:
                raise YoutubeClient.YouTubeUnreachableError(
                    "当前网络无法访问 YouTube（连接超时）——请连接 VPN/代理后重试"
                ) from exc
            if any(k in low for k in ("proxy", "connection", "unable to", "network", "getaddrinfo", "ssl")):
                import logging as _lg
                _lg.getLogger(__name__).warning("YT搜索原始错误：%s", msg[:300])
                raise YoutubeClient.YouTubeUnreachableError(
                    "当前网络无法访问 YouTube——请连接 VPN/代理后重试"
                ) from exc
            raise
        out = []
        for r in rows:
            vid = r.get("id") or ""
            if not vid:
                continue
            out.append(RawVideo(
                aweme_id=vid,
                title=r.get("title") or "",
                desc_text=(r.get("description") or "")[:20000],  # B-29：同上
                author_nickname=r.get("uploader") or r.get("channel") or "",
                video_url=f"https://www.youtube.com/watch?v={vid}",
                duration_ms=(r.get("duration") or 0) * 1000,
                play_count=r.get("view_count"),
                extra={"from_search": True},
            ))
        if not out:
            raise RuntimeError("YouTube 搜索返回 0 条")
        return out[:count]

    async def iter_playlist(self, playlist_url: str, limit: int = 50) -> list[RawVideo]:
        """播放列表批量：--flat-playlist 快速拿全部条目（不逐条取详情，秒级）。"""
        rows = await self._dump_json(playlist_url, flat=True)
        out = []
        for r in rows[:limit]:
            vid = r.get("id") or ""
            if not vid:
                continue
            out.append(RawVideo(
                aweme_id=vid,
                title=r.get("title") or "",
                author_nickname=r.get("uploader") or r.get("channel") or "",
                video_url=_YT_URL + vid,
                duration_ms=(r.get("duration") or 0) * 1000,
                extra={"from_playlist": True},
            ))
        return out

    async def enrich_with_detail(self, raw: RawVideo) -> RawVideo:
        """对 flat 条目补全元数据（逐条 --dump-json，约 1~2 秒/条）。"""
        try:
            full = await self.get_video_detail(raw.aweme_id)
            if full:
                raw.title = full.title or raw.title
                raw.desc_text = full.desc_text
                raw.author_nickname = full.author_nickname or raw.author_nickname
                raw.cover_remote_url = full.cover_remote_url
                raw.duration_ms = full.duration_ms
                raw.publish_time = full.publish_time
                raw.play_count, raw.digg_count = full.play_count, full.digg_count
                raw.comment_count = full.comment_count
        except Exception as exc:
            logger.info("YouTube 详情补全失败 %s：%s", raw.aweme_id, exc)
        return raw

    # ---- 字幕文案 ----

    async def get_transcript(self, vid: str, lang_hints: tuple = ("zh", "zh-Hans", "zh-CN", "en")) -> str:
        """视频字幕纯文本（兼容旧调用；时间轴用 get_transcript_segments）。"""
        segs = await self.get_transcript_segments(vid, lang_hints)
        return "\n".join(s["text"] for s in segs)

    async def get_transcript_segments(
        self, vid: str, lang_hints: tuple = ("zh", "zh-Hans", "zh-CN", "en")
    ) -> list[dict]:
        """视频字幕时间轴（0.5）：youtube-transcript-api 主力，yt-dlp json3 降级。

        返回：[{"text","start_ms","end_ms"}]；无字幕/失败返回空列表（不抛错）。
        """
        vid = _normalize_yt_id(vid) or ""
        # 1) youtube-transcript-api v1.2+：代理经 ProxyConfig 构造传入（走系统代理）
        try:
            def _fetch():
                from youtube_transcript_api import YouTubeTranscriptApi
                from youtube_transcript_api.proxies import GenericProxyConfig

                proxy_url = None
                for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
                    if os.environ.get(k):
                        proxy_url = os.environ[k]
                        break
                api = YouTubeTranscriptApi(
                    proxy_config=GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)
                    if proxy_url else None
                )
                fetched = api.list(vid)

                def _segs(t) -> list[dict]:
                    out = []
                    for seg in t.fetch():
                        text = (getattr(seg, "text", "") or "").strip()
                        if not text:
                            continue
                        start = float(getattr(seg, "start", 0) or 0)
                        dur = float(getattr(seg, "duration", 0) or 0)
                        out.append({
                            "text": text,
                            "start_ms": int(start * 1000),
                            "end_ms": int((start + dur) * 1000),
                        })
                    return out

                for hint in lang_hints:
                    for t in fetched:
                        if t.language_code.lower().startswith(hint.lower().split("-")[0]):
                            return _segs(t)
                for t in fetched:  # 任意语言兜底
                    return _segs(t)
                return []

            return await asyncio.to_thread(_fetch)
        except Exception as exc:
            logger.info("youtube-transcript-api 失败（尝试 yt-dlp 降级）：%s", str(exc)[:100])
        # 2) yt-dlp --write-auto-subs（json3 落临时文件再解析）
        try:
            return await self._transcript_segments_via_ytdlp(vid)
        except Exception as exc:
            logger.info("yt-dlp 字幕降级也失败：%s", str(exc)[:100])
            return []

    async def _transcript_via_ytdlp(self, vid: str) -> str:
        """兼容旧调用：yt-dlp json3 字幕纯文本。"""
        segs = await self._transcript_segments_via_ytdlp(vid)
        return "\n".join(s["text"] for s in segs)

    async def _transcript_segments_via_ytdlp(self, vid: str) -> list[dict]:
        with tempfile.TemporaryDirectory(prefix="ytsub_") as td:
            argv = _yt_dlp_argv() + [
                "--skip-download", "--write-auto-subs", "--write-subs",
                "--sub-langs", "zh-Hans,zh,en,ja.*", "--sub-format", "json3",
                "-o", str(Path(td) / "sub"),
                "--", _YT_URL + vid,  # `--` 分隔：url 不会被当 yt-dlp 选项（argv 注入防御）
            ]
            proc = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env=_proxy_env(),
                creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
            )
            _, err = await asyncio.wait_for(proc.communicate(), timeout=120)
            files = sorted(Path(td).glob("sub*.json3"))
            if not files:
                raise RuntimeError(err.decode("utf-8", "replace")[:120] or "无字幕文件")
            data = json.loads(files[0].read_text(encoding="utf-8"))
            segs: list[dict] = []
            for ev in data.get("events") or []:
                text = "".join(
                    (seg.get("utf8") or "").strip()
                    for seg in ev.get("segs") or []
                ).strip()
                if not text or text == "\n":
                    continue
                start = ev.get("tStartMs")
                dur = ev.get("dDurationMs")
                segs.append({
                    "text": text,
                    "start_ms": int(start) if start is not None else None,
                    "end_ms": int(start + dur) if start is not None and dur is not None else None,
                })
            return segs

    # ---- 契约占位（PlatformAdapter 兼容） ----

    async def list_collects(self) -> list[CollectsFolder]:
        return []  # YouTube 侧无「我的收藏夹」概念，批量走播放列表

    def validate_cookie(self) -> bool:
        return True  # 免登录


# ---- 辅助 ----


def _normalize_yt_id(s: str) -> str | None:
    """URL / ID → 11 位 YouTube 视频 ID。"""
    s = (s or "").strip()
    if not s:
        return None
    if re.fullmatch(r"[0-9A-Za-z_\-]{11}", s):
        return s
    if m := re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([0-9A-Za-z_\-]{11})", s):
        return m.group(1)
    return None


def _raw_from_ytdlp(d: dict) -> RawVideo:
    """yt-dlp --dump-json 单条 → RawVideo。"""
    vid = d.get("id") or ""
    upload = None
    if d.get("upload_date"):
        try:
            upload = datetime.strptime(d["upload_date"], "%Y%m%d")
        except ValueError:
            pass
    return RawVideo(
        aweme_id=vid,
        title=d.get("title") or "",
        desc_text=d.get("description") or "",
        author_nickname=d.get("uploader") or d.get("channel") or "",
        sec_uid=d.get("channel_id") or "",
        video_url=_YT_URL + vid,
        cover_remote_url=d.get("thumbnail") or "",
        duration_ms=(d.get("duration") or 0) * 1000,
        publish_time=upload,
        play_count=d.get("view_count"),
        digg_count=d.get("like_count"),
        comment_count=d.get("comment_count"),
    )
