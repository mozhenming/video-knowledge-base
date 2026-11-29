# -*- coding: utf-8 -*-
"""第一轮补测抓出：tv,mweb 客户端触发 YouTube「needs to be reloaded」bot 检测。

2026-11 实测：T39.6 当年为规避 403 强制 player_client=tv,mweb，如今该组合反被
bot 检测拦截；默认 web 客户端可正常拿元数据与字幕。修复口径：
1. _yt_dlp_argv 默认不带 player_client（web 优先），显式传才加
2. _dump_json 遇 403/SABR 类失败降级 tv,mweb 重试一次（T39.6 能力保留）
"""
from __future__ import annotations


def test_yt_dlp_argv_default_has_no_player_client(client):
    """默认 argv 不带 player_client（web 客户端优先）。cache_dir 需 app 上下文。"""
    from app.adapters.youtube.client import _yt_dlp_argv

    with client.application.app_context():
        argv = _yt_dlp_argv()
    assert not any("player_client" in a for a in argv), argv
    assert "-m" in argv and "yt_dlp" in argv


def test_yt_dlp_argv_explicit_player_client(client):
    """显式传 player_client 时才带 extractor-args（降级重试用）。"""
    from app.adapters.youtube.client import _yt_dlp_argv

    with client.application.app_context():
        argv = _yt_dlp_argv(player_client="tv,mweb")
    assert any("player_client=tv,mweb" in a for a in argv), argv
