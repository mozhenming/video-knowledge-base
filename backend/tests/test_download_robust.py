# -*- coding: utf-8 -*-
"""1.6 下载健壮性 + 1.7 整夹翻页测试。

覆盖：
- HLS/直播回退：指定格式失败（Requested format）→ best 格式兜底成功
- 403 错误提示含换代理节点指引
- O6 改版探测：iter_collect_videos 无 XHR 全程 → meta.notice 含「改版」
- 1.7 滚动翻页：多页 XHR 去重累积 + 滚动触发（mock 页面/监听流）
"""
from __future__ import annotations

import asyncio

import pytest


class _FakeProc:
    def __init__(self, rc, out=b"", err=b""):
        self.returncode = rc
        self._out, self._err = out, err

    async def communicate(self):
        return self._out, self._err

    def kill(self):
        pass


# ---- 1.6 HLS 回退 ----

def test_hls_fallback_best_format(client, monkeypatch, tmp_path):
    """首次 -f bv* 失败（Requested format）→ best 重试成功。"""
    from app.services import video_downloader as vd

    calls = {"argv": []}

    async def _fake_exec(*argv, **kwargs):
        calls["argv"].append(list(argv))
        if len(calls["argv"]) == 1:
            return _FakeProc(1, err=b"ERROR: Requested format is not available")
        # 第二次（best）：落一个 .mp4
        dest_dir = tmp_path
        for f in dest_dir.glob("*.mp4"):
            pass
        # 从 -o 参数推断落盘位置
        o_idx = list(argv).index("-o")
        stem_path = str(argv[o_idx + 1]).replace("%(ext)s", "mp4")
        from pathlib import Path
        Path(stem_path).write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return _FakeProc(0)

    monkeypatch.setattr(vd.asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(vd, "_locate_ffmpeg", lambda: "fake-ffmpeg")
    monkeypatch.setattr(vd, "_yt_dlp_argv", lambda: ["yt-dlp"])

    path, downloaded = asyncio.run(vd.download_via_ytdlp(
        "https://www.youtube.com/watch?v=live0000001", tmp_path, "live0000001",
        "直播回放", platform="youtube", quality="480p"))
    assert downloaded is True
    assert path.exists()
    assert len(calls["argv"]) == 2
    assert "-f" in calls["argv"][1] and "best" in calls["argv"][1], "第二次应改用 best 格式"


def test_403_error_hint(client, monkeypatch, tmp_path):
    """403 失败提示含换代理节点指引。"""
    from app.services import video_downloader as vd
    from app.utils.result import ApiError

    async def _fake_exec(*argv, **kwargs):
        return _FakeProc(1, err=b"HTTP Error 403: Forbidden")

    monkeypatch.setattr(vd.asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(vd, "_locate_ffmpeg", lambda: "fake-ffmpeg")
    monkeypatch.setattr(vd, "_yt_dlp_argv", lambda: ["yt-dlp"])
    with pytest.raises(ApiError) as ei:
        asyncio.run(vd.download_via_ytdlp(
            "https://www.youtube.com/watch?v=err40300001", tmp_path, "err40300001",
            "x", platform="youtube"))
    assert "更换代理节点" in str(ei.value)


# ---- O6 改版探测 ----

def test_iter_collects_change_notice(client, monkeypatch):
    monkeypatch.setattr("app.adapters.douyin.browser_client.time.sleep", lambda s: None)
    """全程无 collects/video/list XHR → meta.notice 提示改版。"""
    import inspect

    from app.adapters.douyin import browser_client as bc

    src = inspect.getsource(bc.BrowserDouyinClient.iter_collect_videos)
    assert "notice" in src and "改版" in src, "iter 应带 O6 改版提示"
    # 构造空结果路径：listen 流无匹配包 → notice 触发
    class _FakeResp:
        status = 200
        body = {}

    class _FakeReq:
        url = "https://www.douyin.com/other"

    class _FakePacket:
        response = _FakeResp()
        request = _FakeReq()

    class _FakeListen:
        def start(self, *a): pass
        def stop(self): pass
        def steps(self, timeout=0, count=0):
            yield _FakePacket()

    class _FakeWait:
        def doc_loaded(self, timeout=0): pass

    class _FakePage:
        listen = _FakeListen()
        wait = _FakeWait()
        def get(self, url): pass

    inst = bc.BrowserDouyinClient.__new__(bc.BrowserDouyinClient)
    inst._ensure_page = lambda: _FakePage()
    videos, meta = asyncio.run(inst.iter_collect_videos("12345", 0, 10))
    assert videos == []
    assert "改版" in meta.get("notice", "")


# ---- 1.7 滚动翻页去重累积 ----

def test_iter_collects_paginated_scroll(client, monkeypatch):
    monkeypatch.setattr("app.adapters.douyin.browser_client.time.sleep", lambda s: None)
    """两页 XHR（第二页含重复+新条目）→ 去重累积；滚动被调用。"""
    import time as _time

    from app.adapters.douyin import browser_client as bc

    pages = [
        [{"aweme_id": "1001", "desc": "a"}, {"aweme_id": "1002", "desc": "b"}],
        [{"aweme_id": "1002", "desc": "b"}, {"aweme_id": "1003", "desc": "c"}],
    ]
    page_idx = {"i": 0}
    scrolls = {"n": 0}

    class _FakeResp:
        def __init__(self, body):
            self.status = 200
            self.body = body

    class _FakeReq:
        def __init__(self, url):
            self.url = url

    class _FakePacket:
        def __init__(self, url, body):
            self.response = _FakeResp(body)
            self.request = _FakeReq(url)

    def _packets():
        # 第一页 + 滚动后的第二页
        body1 = {"data": {"collects_video_list": [
            {"aweme_info": it} for it in pages[0]]}}
        yield _FakePacket("https://x/collects/video/list?collects_id=777", body1)
        body2 = {"data": {"aweme_list": [{"aweme_info": it} for it in pages[1]]}}
        yield _FakePacket("https://x/collects/video/list?collects_id=777&max_cursor=2", body2)

    class _FakeListen:
        def start(self, *a): pass
        def stop(self): pass
        def steps(self, timeout=0, count=0):
            yield from _packets()

    class _FakeWait:
        def doc_loaded(self, timeout=0): pass

    class _FakeScroll:
        def to_bottom(self):
            scrolls["n"] += 1

    class _FakePage:
        listen = _FakeListen()
        wait = _FakeWait()
        scroll = _FakeScroll()
        def get(self, url): pass

    inst = bc.BrowserDouyinClient.__new__(bc.BrowserDouyinClient)
    inst._ensure_page = lambda: _FakePage()
    videos, meta = asyncio.run(inst.iter_collect_videos("777", 0, 10))
    ids = [v.aweme_id for v in videos]
    assert ids == ["1001", "1002", "1003"], f"应去重累积两页：{ids}"
    assert scrolls["n"] >= 1, "收页后应滚动触发翻页"
    assert meta["notice"] == ""


def test_iter_collects_scroll_silence_stops(client, monkeypatch):
    monkeypatch.setattr("app.adapters.douyin.browser_client.time.sleep", lambda s: None)
    """滚动后无新包 → 两轮静默自动停（不死循环）。"""
    from app.adapters.douyin import browser_client as bc

    class _FakeResp:
        status = 200
        body = {"data": {"aweme_list": [{"aweme_info": {"aweme_id": "2001"}}]}}

    class _FakeReq:
        url = "https://x/collects/video/list?collects_id=888"

    class _FakePacket:
        response = _FakeResp()
        request = _FakeReq()

    class _FakeListen:
        def start(self, *a): pass
        def stop(self): pass
        def steps(self, timeout=0, count=0):
            yield _FakePacket()  # 只有一页，之后静默

    class _FakeWait:
        def doc_loaded(self, timeout=0): pass

    class _FakeScroll:
        def to_bottom(self): pass

    class _FakePage:
        listen = _FakeListen()
        wait = _FakeWait()
        scroll = _FakeScroll()
        def get(self, url): pass

    inst = bc.BrowserDouyinClient.__new__(bc.BrowserDouyinClient)
    inst._ensure_page = lambda: _FakePage()
    videos, meta = asyncio.run(inst.iter_collect_videos("888", 0, 10))
    assert [v.aweme_id for v in videos] == ["2001"]
