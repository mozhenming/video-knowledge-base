# -*- coding: utf-8 -*-
"""抖音采集「模式二（提取后删）」与「模式一（仅提取不保存）」的回归测试（v9）。

外部依赖（浏览器解析 / 视频下载 / whisper 转写）全部替身化，验证：
- 模式二：字幕+身份证落库成功 → 视频删除；ASR 无文案 → 保留
- 模式三：视频保留在 video/{douyin}/{分类}/
- 模式一：视频不落 video 目录（系统临时目录 ASR 后 finally 清理），文案正常；
  ASR 崩溃也必须清干净
- 文件名规范：平台标识前缀 douyin_
"""
from __future__ import annotations

import glob
import os
import tempfile

import pytest

from app.services import douyin_collector, settings_service
from app.services.video_store import platform_dir

_AWEME_ID = "7123456789012345678"

_DETAIL = {
    "aweme_detail": {
        "desc": "测试视频#话题",
        "author": {"nickname": "作者", "sec_uid": "sec", "uid": "u1"},
        "video": {
            "play_addr": {"url_list": ["http://example.com/mp4"]},
            "cover": {"url_list": ["http://example.com/jpg"]},
        },
        "statistics": {"digg_count": 1},
        "create_time": 1700000000,
    }
}


class _FakeBrowserClient:
    """替身浏览器客户端：固定返回 detail，记录 close 调用。"""

    closed = False

    def __init__(self, cookie: str = "", headless: bool = True):
        pass

    def _navigate_and_capture(self, url, api_pattern, wait=6.0, timeout=15.0):
        return _DETAIL

    def close(self):
        _FakeBrowserClient.closed = True


@pytest.fixture()
def fake_pipeline(monkeypatch):
    """monkeypatch 三件套：浏览器 client、下载（写带 ftyp 头的假 MP4）、可编程转写。"""
    holder = {"transcript": "这是语音转写文本"}

    def _fake_download(video_url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        return dest

    monkeypatch.setattr(douyin_collector, "_fetch_detail_api",
                        lambda aweme_id, cookie: {})  # D-R1：测试离线，走浏览器兜底桩
    monkeypatch.setattr(douyin_collector, "BrowserDouyinClient", _FakeBrowserClient)
    monkeypatch.setattr(douyin_collector, "download_video", _fake_download)
    monkeypatch.setattr(douyin_collector, "transcribe_audio",
                        lambda path: holder["transcript"])
    return holder


def _set_policy(mode: str):
    settings_service.save({"video_download_policy": mode})


def _post_single(client, *, fetch_transcript=True):
    return client.post("/api/imports/single", json={
        "url": f"https://www.douyin.com/video/{_AWEME_ID}",
        "ai_level": "basic",
        "fetch_transcript": fetch_transcript,
        "folder": "测试分类",
    })


def _asr_leftovers() -> list:
    return glob.glob(os.path.join(tempfile.gettempdir(), "vkb_asr_*"))


@pytest.fixture
def asr_temp_guard():
    """只断言「本测试新增的 vkb_asr_* 为零」——系统 TEMP 可能存在
    之前真实运行/强杀留下的孤儿目录（由启动时 cleanup_orphan_asr_temps 兜底），
    不属于本测试进程的职责，直接断言全空会误报。"""
    before = set(_asr_leftovers())
    yield before
    added = set(_asr_leftovers()) - before
    assert not added, f"ASR 临时目录残留（本测试新增）：{added}"


def test_mode2_deletes_after_transcript_and_upsert(client, fake_pipeline):
    """模式二：转写出文案 + 身份证落库成功 → 视频被删除、路径置空。"""
    _set_policy("temp")
    resp = _post_single(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["video_cleaned"] is True
    assert data["video_path"] == ""
    assert data["transcript_len"] > 0
    assert list(platform_dir("douyin", "测试分类").glob("*.mp4")) == []
    assert _FakeBrowserClient.closed is True


def test_mode2_keeps_video_when_asr_empty(client, fake_pipeline):
    """模式二：ASR 未产出文案（字幕丢失风险）→ 视频保留，不静默丢弃唯一产出。"""
    _set_policy("temp")
    fake_pipeline["transcript"] = ""
    resp = _post_single(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["video_cleaned"] is False
    assert data["video_path"], "ASR 失败必须保留视频文件"
    files = list(platform_dir("douyin", "测试分类").glob("*.mp4"))
    assert len(files) == 1
    assert files[0].name.startswith("douyin_")  # 文件名平台标识规范


def test_mode3_keeps_video(client, fake_pipeline):
    """模式三（默认）：视频保留在 video/{douyin}/{分类}/。"""
    _set_policy("keep")
    resp = _post_single(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["video_cleaned"] is False
    assert data["video_path"] and data["video_size"] > 0
    files = list(platform_dir("douyin", "测试分类").glob("*.mp4"))
    assert len(files) == 1
    assert files[0].name.startswith("douyin_")


def test_mode1_no_video_left_in_video_dir(client, fake_pipeline, asr_temp_guard):
    """模式一：视频走系统临时目录 ASR 后立即清理——video 目录零残留、文案正常。"""
    _set_policy("extract_only")
    resp = _post_single(client)
    body = resp.get_json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["video_cleaned"] is True
    assert data["video_path"] == ""
    assert data["transcript_len"] > 0, "模式一必须仍产出转写文案"
    assert list(platform_dir("douyin", "测试分类").glob("*.mp4")) == []
    # ASR 临时目录由 asr_temp_guard 在测试结束时断言「无新增」


def test_mode1_asr_failure_also_cleans(client, fake_pipeline, monkeypatch, asr_temp_guard):
    """模式一：ASR 抛异常也必须清理临时目录（finally 兜底），流程不炸。"""
    _set_policy("extract_only")

    def _boom(path):
        raise RuntimeError("模拟 ASR 崩溃")

    monkeypatch.setattr(douyin_collector, "transcribe_audio", _boom)
    resp = _post_single(client)
    body = resp.get_json()
    assert body["code"] == 0, body  # ASR 崩溃被降级吞掉
    # 临时目录清理由 asr_temp_guard 断言
