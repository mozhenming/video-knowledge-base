# -*- coding: utf-8 -*-
"""0.6c 视频复用（同平台+视频 ID 存量文件免重复下载）测试。

覆盖：
- find_existing_video：v9 命名 / v8 遗留命名 / dedup 后缀 / douyin 分类子目录递归命中；缺失 None
- download_via_ytdlp：存量命中零下载返回 (旧文件, False)，内容不被覆盖
- 抖音 extract_only 复用：零下载、转写存量、旧文件不删、路径外泄（0.6d 播放要用）
- 抖音 temp 复用：落库后**不删存量**（防误删 keep 存量文件）
- B站 temp 复用（API 层）：downloaded=False → 不删存量
- _asr_fallback 复用：零下载、直接转写存量文件
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services import settings_service, video_store
from app.services.video_store import find_existing_video, platform_dir

_AWEME_ID = "7123456789012345678"
_BILI_VID = "BV1reuse0001"


# ---- find_existing_video ----

def test_find_existing_variants(client):
    """新旧命名 / dedup 后缀 / 分类子目录全命中；无文件 None。"""
    created = []
    try:
        # v9 规范命名（平台前缀）
        p9 = platform_dir("bilibili") / f"bilibili_{_BILI_VID}_标题.mp4"
        p9.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        created.append(p9)
        assert find_existing_video("bilibili", _BILI_VID) == p9
        p9.unlink()
        created.remove(p9)
        # v8 遗留命名（无平台前缀，落根下）
        p8 = video_store.video_root() / f"{_BILI_VID}_老标题.mp4"
        p8.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        created.append(p8)
        assert find_existing_video("bilibili", _BILI_VID) == p8
        p8.unlink()
        created.remove(p8)
        # dedup 去重后缀 _2
        p2 = platform_dir("bilibili") / f"bilibili_{_BILI_VID}_标题_2.mp4"
        p2.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        created.append(p2)
        assert find_existing_video("bilibili", _BILI_VID) == p2
        p2.unlink()
        created.remove(p2)
        # douyin 分类子目录递归命中
        pd = platform_dir("douyin", "分类A") / f"douyin_{_AWEME_ID}_视频.mp4"
        pd.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        created.append(pd)
        assert find_existing_video("douyin", _AWEME_ID) == pd
        pd.unlink()
        created.remove(pd)
        # 20261127：YouTube .webm 命中（原白名单只收 .mp4——webm 永不命中，
        # 重转写每次重新下载 98 分钟、播放复用失效）
        pw = platform_dir("youtube") / "youtube_f10jf_PQU2E_Claude Code.webm"
        pw.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 16)
        created.append(pw)
        assert find_existing_video("youtube", "f10jf_PQU2E") == pw
        # 非视频容器仍拒绝（防 exe/py 误入删除联动）
        pe = platform_dir("youtube") / "youtube_f10jf_PQU2E_evil.exe"
        pe.write_bytes(b"MZ" + b"\x00" * 16)
        created.append(pe)
        assert find_existing_video("youtube", "f10jf_PQU2E") == pw  # 仍只回 webm
        pe.unlink()
        created.remove(pe)
        pw.unlink()
        created.remove(pw)
        # 无文件 → None
        assert find_existing_video("bilibili", "BV1nothinghere") is None
    finally:
        for f in created:
            f.unlink(missing_ok=True)


# ---- download_via_ytdlp 复用分支（真函数；命中即 return，不碰子进程/网络）----

def test_download_reuse_skips_download(client):
    """存量命中：零下载返回 (旧文件, False)，旧文件内容不被覆盖。"""
    import asyncio

    from app.services.video_downloader import download_platform_video

    old = platform_dir("bilibili") / f"bilibili_{_BILI_VID}_旧标题.mp4"
    old.write_bytes(b"OLD-CONTENT")
    path, downloaded = download_platform_video(
        "bilibili", f"https://www.bilibili.com/video/{_BILI_VID}",
        _BILI_VID, "新标题", platform_dir("bilibili"))
    assert downloaded is False
    assert path == old
    assert old.read_bytes() == b"OLD-CONTENT"  # 复用不覆盖
    assert list(platform_dir("bilibili").glob("*.mp4")) == [old]  # 零新增


# ---- 抖音：extract_only 复用零下载 ----

class _FakeBrowserClient:
    def __init__(self, cookie: str = "", headless: bool = True):
        pass

    def _navigate_and_capture(self, url, api_pattern, wait=6.0, timeout=15.0):
        return {
            "aweme_detail": {
                "desc": "复用测试#话题",
                "author": {"nickname": "作者", "sec_uid": "sec", "uid": "u1"},
                "video": {
                    "play_addr": {"url_list": ["http://example.com/mp4"]},
                    "cover": {"url_list": ["http://example.com/jpg"]},
                },
                "statistics": {"digg_count": 1},
                "create_time": 1700000000,
            }
        }

    def close(self):
        pass


@pytest.fixture()
def reuse_pipeline(monkeypatch):
    """抖音链路替身：下载计数 + 记录转写收到的路径。"""
    from app.services import douyin_collector

    calls = {"downloads": 0, "transcribed": []}
    holder = {"transcript": "存量视频的转写文案"}

    def _fake_download(video_url, dest):
        calls["downloads"] += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        return dest

    def _fake_transcribe(path):
        calls["transcribed"].append(Path(path))
        return holder["transcript"]

    monkeypatch.setattr(douyin_collector, "_fetch_detail_api",
                        lambda aweme_id, cookie: {})  # D-R1：测试离线，走浏览器兜底桩
    monkeypatch.setattr(douyin_collector, "BrowserDouyinClient", _FakeBrowserClient)
    monkeypatch.setattr(douyin_collector, "download_video", _fake_download)
    monkeypatch.setattr(douyin_collector, "transcribe_audio", _fake_transcribe)
    calls["holder"] = holder
    return calls


def _preset_douyin(folder: str = "测试分类") -> Path:
    f = platform_dir("douyin", folder) / f"douyin_{_AWEME_ID}_存量文件.mp4"
    f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
    return f


def _post_douyin(client):
    return client.post("/api/imports/single", json={
        "url": f"https://www.douyin.com/video/{_AWEME_ID}",
        "ai_level": "basic", "fetch_transcript": True, "folder": "测试分类",
    })


def test_douyin_extract_only_reuse(client, reuse_pipeline):
    """extract_only 复用：零下载、转写存量文件、旧文件保留、路径外泄（0.6d 播放用）。"""
    settings_service.save({"video_download_policy": "extract_only"})
    old = _preset_douyin()
    resp = _post_douyin(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert reuse_pipeline["downloads"] == 0, "存量文件命中必须零下载"
    assert reuse_pipeline["transcribed"] == [old], "转写应喂存量文件"
    assert data["video_reused"] is True
    assert data["downloaded"] is False
    assert data["video_cleaned"] is False        # 没删任何东西
    assert Path(data["video_path"]) == old       # 存量路径保留外泄
    assert old.exists(), "复用的存量文件绝不能删"
    assert data["transcript_len"] > 0


def test_douyin_temp_reuse_not_deleted(client, reuse_pipeline):
    """temp 模式复用：落库后不删存量文件（downloaded=False 时 temp 清理跳过）。"""
    settings_service.save({"video_download_policy": "temp"})
    old = _preset_douyin()
    resp = _post_douyin(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert reuse_pipeline["downloads"] == 0
    assert data["video_cleaned"] is False
    assert Path(data["video_path"]) == old
    assert old.exists(), "temp 清理只删本次下载的，复用存量绝不删"


def test_douyin_second_collect_reuses(client, reuse_pipeline):
    """同一视频采两次（keep 模式）：第二次复用，零下载、不产生 _2 重复文件。"""
    settings_service.save({"video_download_policy": "keep"})
    r1 = _post_douyin(client).get_json()
    assert r1["code"] == 0 and r1["data"]["downloaded"] is True
    assert reuse_pipeline["downloads"] == 1
    r2 = _post_douyin(client).get_json()
    assert r2["code"] == 0, r2
    assert reuse_pipeline["downloads"] == 1, "第二次必须复用存量零下载"
    assert r2["data"]["video_reused"] is True
    assert len(list(platform_dir("douyin", "测试分类").glob("*.mp4"))) == 1, "不应产生重复文件"


# ---- B站 API 层：temp 复用不删存量 ----

def test_bili_temp_reuse_not_deleted(client, monkeypatch):
    """B站 temp 模式 + 复用命中（downloaded=False）→ 存量文件保留。"""
    import app.services.video_downloader as vd
    from app.api import imports

    old = platform_dir("bilibili") / f"bilibili_{_BILI_VID}_存量.mp4"
    old.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    def _fake_reuse_dl(platform, page_url, vid, title, dest_dir, cookie=""):
        return old, False  # 模拟 download_via_ytdlp 复用命中

    class _FakeBili:
        def __init__(self, cookie=""):
            pass

        async def get_video_detail(self, url):
            from app.adapters.base import RawVideo
            return RawVideo(aweme_id=_BILI_VID, title="B站复用测试",
                            video_url=f"https://www.bilibili.com/video/{_BILI_VID}",
                            subtitle_text="B站字幕")

        async def get_ai_summary(self, vid):
            return ""

        async def get_subtitle(self, vid):
            return "B站字幕"

    monkeypatch.setattr(imports, "BilibiliClient", _FakeBili)
    monkeypatch.setattr(vd, "download_platform_video", _fake_reuse_dl)
    settings_service.save({"video_download_policy": "temp"})
    r = client.post("/api/imports/single",
                    json={"url": f"https://www.bilibili.com/video/{_BILI_VID}"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert body["data"]["video_cleaned"] is False
    assert old.exists(), "temp 清理只删本次下载的，复用存量绝不删"


# ---- _asr_fallback 复用零下载 ----

def test_asr_fallback_reuse_no_download(client, monkeypatch):
    """extract_only + 官方字幕空 + 存量命中：直接转写存量，零下载零删除。"""
    import app.services.asr as asr_mod
    import app.services.video_downloader as vd
    from app.api import imports
    from app.adapters.base import RawVideo

    old = platform_dir("bilibili") / f"bilibili_{_BILI_VID}_asr存量.mp4"
    old.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    dl_calls = {"n": 0}
    seen = {"path": None}

    def _fake_transcribe(path, language=None):
        seen["path"] = Path(path)
        return "复用存量的转写文案"

    def _no_download(*a, **k):
        dl_calls["n"] += 1
        raise AssertionError("复用命中后不应再下载")

    monkeypatch.setattr(asr_mod, "transcribe", _fake_transcribe)
    monkeypatch.setattr(vd, "download_platform_video", _no_download)

    raw = RawVideo(aweme_id=_BILI_VID, title="x",
                   video_url=f"https://www.bilibili.com/video/{_BILI_VID}")
    text, note = imports._asr_fallback("bilibili", raw, "", "", "extract_only")
    assert text == "复用存量的转写文案"
    assert "复用本地视频转写" in note
    assert seen["path"] == old
    assert dl_calls["n"] == 0
    assert old.exists(), "复用的存量文件绝不能删"
