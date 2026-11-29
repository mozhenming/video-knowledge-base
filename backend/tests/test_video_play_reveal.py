# -*- coding: utf-8 -*-
"""0.6d 本地视频播放/打开文件夹测试。

覆盖：
- POST /videos/<id>/play：命中存量 → os.startfile 被调用；无文件 → 明确提示「视频未保存」
- POST /videos/<id>/reveal：explorer /select, 定位；无文件 → 同样提示
- GET /videos/<id>：has_local_video 标志（前端按钮显隐依据）
- 越权/扩展名白名单防御在 _locate_local_video 内（find 只回视频根内 .mp4，纵深防御）
"""
from __future__ import annotations

import os

from app.services import video_store
from app.services.video_store import platform_dir

_AWEME_ID = "7123456789012345002"


def _make_card(platform: str = "douyin", aweme_id: str = _AWEME_ID) -> int:
    import app as app_pkg
    from app.extensions import db
    from app.models import VideoCard

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform=platform, aweme_id=aweme_id,
                      title="0.6d 测试视频",
                      video_url=f"https://www.douyin.com/video/{aweme_id}")
        db.session.add(v)
        db.session.commit()
        return v.id


def _preset(folder: str = "测试分类"):
    f = platform_dir("douyin", folder) / f"douyin_{_AWEME_ID}_存量.mp4"
    f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
    return f


def test_play_invokes_startfile(client, monkeypatch):
    """播放：命中存量 → os.startfile 收到文件路径。"""
    vid = _make_card()
    old = _preset()
    calls = {"paths": []}
    monkeypatch.setattr(os, "startfile", lambda p: calls["paths"].append(p))
    monkeypatch.setattr("app.api.videos._has_default_player", lambda ext: True)
    r = client.post(f"/api/videos/{vid}/play")
    body = r.get_json()
    assert body["code"] == 0, body
    assert calls["paths"] == [str(old)]
    assert body["data"]["path"] == str(old)


def test_play_no_default_player_no_store_popup(client, monkeypatch):
    """无默认播放器 → 明确提示且绝不 startfile（防 Microsoft Store 弹窗）。"""
    vid = _make_card()
    _preset()
    calls = {"n": 0}
    monkeypatch.setattr(os, "startfile", lambda p: calls.__setitem__("n", calls["n"] + 1))
    monkeypatch.setattr("app.api.videos._has_default_player", lambda ext: False)
    r = client.post(f"/api/videos/{vid}/play")
    body = r.get_json()
    assert body["code"] != 0
    assert "默认播放器" in body["msg"]
    assert calls["n"] == 0


def test_play_reveal_dry_run_no_window(client, monkeypatch):
    """dry_run：校验通过但零窗口弹出（自动化测试防「文档/此电脑」堆积）。"""
    vid = _make_card()
    _preset()
    calls = {"n": 0}
    monkeypatch.setattr(os, "startfile", lambda p: calls.__setitem__("n", calls["n"] + 1))
    monkeypatch.setattr("subprocess.Popen",
                        lambda *a, **k: calls.__setitem__("n", calls["n"] + 1))
    monkeypatch.setattr("app.api.videos._has_default_player", lambda ext: True)
    r1 = client.post(f"/api/videos/{vid}/play", json={"dry_run": True}).get_json()
    r2 = client.post(f"/api/videos/{vid}/reveal", json={"dry_run": True}).get_json()
    assert r1["code"] == 0 and r1["data"].get("dry_run") is True
    assert r2["code"] == 0 and r2["data"].get("dry_run") is True
    assert calls["n"] == 0  # 播放器/资源管理器都没被调起


def test_folder_reveal_dry_run_no_window(client, monkeypatch):
    """分类 reveal dry_run：路径校验通过但不开资源管理器。"""
    r = client.post("/api/folders", json={"name": "dryrun_分类"}).get_json()
    fid = r["data"]["id"]
    calls = {"n": 0}
    monkeypatch.setattr("subprocess.Popen",
                        lambda *a, **k: calls.__setitem__("n", calls["n"] + 1))
    body = client.post(f"/api/folders/{fid}/reveal", json={"dry_run": True}).get_json()
    assert body["code"] == 0 and body["data"].get("dry_run") is True
    assert calls["n"] == 0


def test_play_no_local_video(client, monkeypatch):
    """无本地文件 → 明确提示视频未保存，不调播放器。"""
    vid = _make_card()
    calls = {"n": 0}
    monkeypatch.setattr(os, "startfile", lambda p: calls.__setitem__("n", calls["n"] + 1))
    r = client.post(f"/api/videos/{vid}/play")
    body = r.get_json()
    assert body["code"] != 0
    assert "视频未保存" in body["msg"]
    assert calls["n"] == 0


def test_reveal_invokes_explorer(client, monkeypatch):
    """定位：explorer /select, 带文件路径。"""
    vid = _make_card()
    old = _preset()
    calls = {"argv": []}
    monkeypatch.setattr("subprocess.Popen", lambda argv: calls["argv"].append(argv))
    r = client.post(f"/api/videos/{vid}/reveal")
    body = r.get_json()
    assert body["code"] == 0, body
    assert calls["argv"] == [["explorer", f"/select,{old}"]]  # 逗号后紧接路径（单参数）


def test_reveal_no_local_video(client, monkeypatch):
    """无本地文件 → 提示，不开资源管理器。"""
    vid = _make_card()
    calls = {"n": 0}
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv: calls.__setitem__("n", calls["n"] + 1))
    r = client.post(f"/api/videos/{vid}/reveal")
    body = r.get_json()
    assert body["code"] != 0
    assert "视频未保存" in body["msg"]
    assert calls["n"] == 0


def test_detail_has_local_video_flag(client):
    """详情端点带 has_local_video：有文件 True / 无文件 False（前端按钮显隐依据）。"""
    vid = _make_card()
    r1 = client.get(f"/api/videos/{vid}")
    assert r1.get_json()["data"]["has_local_video"] is False
    old = _preset()
    try:
        r2 = client.get(f"/api/videos/{vid}")
        assert r2.get_json()["data"]["has_local_video"] is True
    finally:
        old.unlink(missing_ok=True)


def test_play_404(client):
    """不存在的身份证 → 404 语义失败。"""
    r = client.post("/api/videos/999999/play")
    assert r.get_json()["code"] == 404
    r2 = client.post("/api/videos/999999/reveal")
    assert r2.get_json()["code"] == 404
