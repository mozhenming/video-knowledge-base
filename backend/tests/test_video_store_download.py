# -*- coding: utf-8 -*-
"""视频文件存储（三平台目录）+ 下载策略的回归测试（v9）。

覆盖：
- 首启默认目录：{BASE_DIR}/video/{douyin,bilibili,youtube} 存在
- video-dirs API：保存/查询/恢复默认；非法路径（与 data 重合、三平台重复、不可创建）拦截
- B站/YouTube 单条：模式一不下载；模式三下载保留；模式二 upsert 后删除；下载失败不阻断
- 文件名规范：平台标识前缀
- 模式一孤儿临时目录清理
- 历史视频迁移工具
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from app.services import settings_service, video_store
from app.utils.result import ApiError

_BILI_URL = "https://www.bilibili.com/video/BV1test12345"  # BV+10 位合法格式
_YT_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


# ---- 默认目录与首启创建 ----

def test_default_platform_dirs_created(client):
    """验收1：默认 {BASE_DIR}/video/{douyin,bilibili,youtube} 三个目录存在。"""
    from app import config as cfg

    for p in video_store.PLATFORMS:
        d = cfg.BASE_DIR / "video" / p
        assert d.is_dir(), f"默认目录不存在：{d}"
        assert video_store.platform_dir(p) == d


# ---- video-dirs API 与校验 ----

def test_video_dirs_roundtrip(client, tmp_path):
    """自定义目录保存→生效→查询回显→恢复默认。"""
    r = client.post("/api/settings/video-dirs", json={"bilibili": str(tmp_path)})
    assert r.get_json()["code"] == 0, r.get_json()
    assert video_store.platform_dir("bilibili") == tmp_path.resolve()
    g = client.get("/api/settings/video-dirs")
    body = g.get_json()["data"]
    assert body["dirs"]["bilibili"]["custom_dir"] == str(tmp_path)
    assert body["policy"] == "extract_only"
    # 恢复默认（空值）
    c = client.post("/api/settings/video-dirs", json={"bilibili": ""})
    assert c.get_json()["code"] == 0
    from app import config as cfg

    assert video_store.platform_dir("bilibili") == cfg.BASE_DIR / "video" / "bilibili"


def test_video_dirs_reject_data_overlap(client, tmp_path):
    """验收5：与 data 目录及其子目录重合 → 拦截。"""
    from app import config as cfg

    data_root = Path(cfg.DATA_DIR).resolve()
    for bad in (data_root, data_root / "library"):
        r = client.post("/api/settings/video-dirs", json={"douyin": str(bad)})
        body = r.get_json()
        assert body["code"] != 0, body
        assert "重合" in body["msg"]


def test_video_dirs_reject_duplicates(client, tmp_path):
    """三平台路径互相重复 → 拦截。"""
    r = client.post("/api/settings/video-dirs",
                    json={"douyin": str(tmp_path), "bilibili": str(tmp_path)})
    body = r.get_json()
    assert body["code"] != 0
    assert "不能相同" in body["msg"]


def test_video_dirs_reject_unwritable(client):
    """把一个普通文件当目录 → 创建失败拦截。"""
    f = Path(tempfile.mkdtemp(prefix="vkb_notdir_")) / "占用.txt"
    f.write_text("x")
    try:
        r = client.post("/api/settings/video-dirs", json={"youtube": str(f)})
        body = r.get_json()
        assert body["code"] != 0
        assert "不可用" in body["msg"]
    finally:
        f.unlink(missing_ok=True)
        settings_service.save({"video_dir_youtube": ""})


# ---- B站/YouTube 单条入库 × 下载策略 ----

class _FakeBiliClient:
    def __init__(self, cookie=""):
        pass

    async def get_video_detail(self, url):
        from app.adapters.base import RawVideo
        return RawVideo(aweme_id="BV1test12345", title="B站测试视频",
                        video_url=_BILI_URL, subtitle_text="B站字幕")

    async def get_ai_summary(self, vid):
        return ""

    async def get_subtitle(self, vid):
        return "B站字幕"


class _FakeYtClient:
    def __init__(self):
        pass

    async def get_video_detail(self, url):
        from app.adapters.base import RawVideo
        return RawVideo(aweme_id="dQw4w9WgXcQ", title="YT测试视频",
                        video_url=_YT_URL, subtitle_text="YT字幕")

    async def get_transcript(self, vid):
        return "YT字幕"


@pytest.fixture()
def fake_bili_yt(monkeypatch):
    """替身 B站/YouTube 详情客户端 + 下载器调用记录（键=平台名）。"""
    from app.api import imports

    calls = {"bilibili": 0, "youtube": 0, "fail": False}

    def _fake_dl(platform, page_url, vid, title, dest_dir, cookie="", quality=None):
        calls[platform] += 1
        if calls["fail"]:
            raise ApiError("模拟下载失败", code=1002)
        dest = dest_dir / f"{platform}_{vid}_t.mp4"
        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return dest, True  # (路径, 本次真实下载)——0.6c 起 download_platform_video 返回 tuple

    import app.services.video_downloader as vd

    monkeypatch.setattr(imports, "BilibiliClient", _FakeBiliClient)
    monkeypatch.setattr(imports, "YoutubeClient", _FakeYtClient)
    monkeypatch.setattr(vd, "download_platform_video", _fake_dl)
    return calls


def test_bili_mode1_no_download(client, fake_bili_yt):
    """模式一：B站只取平台字幕，不下载视频。"""
    settings_service.save({"video_download_policy": "extract_only"})
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 0
    assert body["data"]["video_path"] == ""


def test_bili_mode3_download_keep(client, fake_bili_yt):
    """模式三：下载并保留，文件名带平台标识，落平台目录。"""
    settings_service.save({"video_download_policy": "keep"})
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 1
    path = body["data"]["video_path"]
    assert path and Path(path).name.startswith("bilibili_")
    assert Path(path).parent == video_store.platform_dir("bilibili")


def test_bili_mode2_delete_after_upsert(client, fake_bili_yt):
    """模式二：字幕+身份证落库成功后删除视频。"""
    settings_service.save({"video_download_policy": "temp"})
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 1
    assert body["data"]["video_cleaned"] is True
    assert body["data"]["video_path"] == ""
    assert not list(video_store.platform_dir("bilibili").glob("*.mp4"))


def test_bili_mode2_keep_when_upsert_fails(client, fake_bili_yt, monkeypatch):
    """模式二：upsert 失败 → 视频保留（防字幕/身份证丢失）。"""
    settings_service.save({"video_download_policy": "temp"})
    from app.api import imports

    def _boom(*a, **k):
        return {"imported": 0, "updated": 0, "failed": 1}

    monkeypatch.setattr(imports, "_upsert_many", _boom)
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert body["data"]["video_cleaned"] is False
    assert body["data"]["video_path"], "upsert 失败必须保留视频"
    # 清理保留的测试文件
    for f in video_store.platform_dir("bilibili").glob("*.mp4"):
        f.unlink()


def test_bili_download_fail_not_blocking(client, fake_bili_yt):
    """下载失败不阻断入库：video_error 带出，视频身份证照常生成。"""
    settings_service.save({"video_download_policy": "keep"})
    fake_bili_yt["fail"] = True
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 1
    assert "模拟下载失败" in body["data"]["video_error"]


def test_yt_mode3_download(client, fake_bili_yt):
    """YouTube 模式三走同一链路，落 youtube/ 目录。"""
    settings_service.save({"video_download_policy": "keep"})
    r = client.post("/api/imports/single", json={"url": _YT_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["youtube"] == 1
    assert Path(body["data"]["video_path"]).parent == video_store.platform_dir("youtube")


# ---- 默认策略（v10：extract_only）与 B站/YT 本地转写保底 ----

def test_default_policy_is_extract_only(client):
    """验收：未设置过策略时默认「仅提取不保存」（已有设置的库不受影响）。"""
    from app.api.imports import _get_policy

    assert _get_policy() == "extract_only"
    g = client.get("/api/settings/video-dirs")
    assert g.get_json()["data"]["policy"] == "extract_only"


class _FakeBiliNoSubtitle(_FakeBiliClient):
    """官方字幕拉不到（接口失败/无字幕轨统一表现：空串）。"""

    async def get_subtitle(self, vid):
        return ""


@pytest.fixture()
def fake_asr(monkeypatch):
    """替身本地转写：记录 language 参数，返回保底文案。"""
    import app.services.asr as asr_mod

    calls = {"langs": []}

    def _fake_transcribe(path, language=None):
        calls["langs"].append(language)
        return "本地转写保底文案"

    monkeypatch.setattr(asr_mod, "transcribe", _fake_transcribe)
    return calls


def _bili_no_sub_client(monkeypatch):
    from app.api import imports

    monkeypatch.setattr(imports, "BilibiliClient", _FakeBiliNoSubtitle)


def _video_subtitle(url: str) -> str | None:
    """在 app context 里查身份证的 subtitle_text（测试断言用）。"""
    import app as app_pkg
    from app.models import VideoCard

    with app_pkg._current_app.app_context():
        v = VideoCard.query.filter_by(video_url=url).first()
        return v.subtitle_text if v else None


def test_bili_asr_fallback_mode1(client, fake_bili_yt, fake_asr, monkeypatch):
    """模式一：官方字幕空 → 临时下载→本地转写→立即删；video 目录零残留、文案入库。"""
    settings_service.save({"video_download_policy": "extract_only"})
    _bili_no_sub_client(monkeypatch)
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 1          # 兜底走了临时下载
    assert body["data"]["asr_fallback"] is True
    assert body["data"]["video_path"] == ""       # 素材已删，不外泄路径
    assert "本地转写" in body["msg"]
    assert _video_subtitle(_BILI_URL) == "本地转写保底文案"
    # video 目录零残留
    assert not list(video_store.platform_dir("bilibili").glob("*.mp4"))
    assert fake_asr["langs"] == [None]            # 语言自动检测


def test_bili_asr_fallback_mode2(client, fake_bili_yt, fake_asr, monkeypatch):
    """模式二：下载→本地转写保底→身份证落库→删除视频。"""
    settings_service.save({"video_download_policy": "temp"})
    _bili_no_sub_client(monkeypatch)
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 1
    assert body["data"]["video_cleaned"] is True
    assert body["data"]["asr_fallback"] is True
    assert not list(video_store.platform_dir("bilibili").glob("*.mp4"))
    assert _video_subtitle(_BILI_URL) == "本地转写保底文案"


def test_bili_asr_fallback_mode3(client, fake_bili_yt, fake_asr, monkeypatch):
    """模式三：视频保留，本地转写保底产出文案。"""
    settings_service.save({"video_download_policy": "keep"})
    _bili_no_sub_client(monkeypatch)
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert body["data"]["video_cleaned"] is False
    assert body["data"]["asr_fallback"] is True
    path = Path(body["data"]["video_path"])
    assert path.exists(), "模式三视频应保留"
    assert _video_subtitle(_BILI_URL) == "本地转写保底文案"
    path.unlink()  # 清理


def test_bili_no_asr_when_transcript_off(client, fake_bili_yt, fake_asr, monkeypatch):
    """不勾转写（fetch_transcript=false）→ 不做任何字幕/ASR 动作。"""
    settings_service.save({"video_download_policy": "extract_only"})
    _bili_no_sub_client(monkeypatch)
    r = client.post("/api/imports/single",
                    json={"url": _BILI_URL, "ai_level": "basic", "fetch_transcript": False})
    body = r.get_json()
    assert body["code"] == 0, body
    assert fake_bili_yt["bilibili"] == 0          # 模式一且不转写：连临时下载都不发生
    assert fake_asr["langs"] == []                # 无 ASR 调用


def test_bili_asr_fallback_temp_download_fail(client, fake_bili_yt, fake_asr, monkeypatch):
    """模式一下临时下载失败 → 明确提示，不崩、不产生残留。"""
    settings_service.save({"video_download_policy": "extract_only"})
    _bili_no_sub_client(monkeypatch)
    fake_bili_yt["fail"] = True
    r = client.post("/api/imports/single", json={"url": _BILI_URL, "ai_level": "basic"})
    body = r.get_json()
    assert body["code"] == 0, body
    assert "临时下载转写素材失败" in body["msg"]
    assert not list(video_store.platform_dir("bilibili").glob("*.mp4"))


# ---- 模式一孤儿临时目录清理 ----

def test_cleanup_orphan_asr_temps(client):
    """启动清理：只删超龄孤儿，不动新目录。"""
    import time

    old = Path(tempfile.mkdtemp(prefix="vkb_asr_old_"))
    new = Path(tempfile.mkdtemp(prefix="vkb_asr_new_"))
    os.utime(old, (time.time() - 7 * 3600, time.time() - 7 * 3600))  # 置为 7 小时前
    try:
        removed = video_store.cleanup_orphan_asr_temps(max_age_hours=6)
        assert removed >= 1
        assert not old.exists()
        assert new.exists()
    finally:
        import shutil
        shutil.rmtree(new, ignore_errors=True)


# ---- 历史视频迁移 ----

def test_migrate_legacy_videos(client, tmp_path):
    """迁移：旧位置 mp4 按平台识别移动、同名去重、不识别的跳过、只移动不删目录。"""
    from app import config as cfg

    legacy = Path(cfg.DATA_DIR) / "videos" / "douyin" / "分类A"
    legacy.mkdir(parents=True, exist_ok=True)
    files = {
        "douyin": legacy / "douyin_7123456789012345002_测试.mp4",
        "bilibili": legacy / "BV1xxxxxxxxxx_老视频.mp4",
        "youtube": legacy / "dQw4w9WgXcQ_老视频.mp4",
        "unknown": legacy / "随便什么名字.mp4",
    }
    for f in files.values():
        f.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    # 制造同名冲突：平台目录里预置同前缀文件 → 应去重为 _2
    preset = video_store.platform_dir("douyin") / "douyin_7123456789012345002_测试.mp4"
    preset.write_bytes(b"preset")

    try:
        r = client.post("/api/settings/migrate-videos", json={})
        report = r.get_json()["data"]
        moved_names = {Path(m["to"]).name for m in report["moved"]}
        assert "douyin_7123456789012345002_测试_2.mp4" in moved_names  # 去重不覆盖
        assert "BV1xxxxxxxxxx_老视频.mp4" in moved_names
        assert "dQw4w9WgXcQ_老视频.mp4" in moved_names
        skipped = [s["file"] for s in report["skipped"]]
        assert any("随便什么名字" in s for s in skipped)
        assert preset.read_bytes() == b"preset"  # 预置文件未被覆盖
        # 移动后源文件不存在
        assert not files["douyin"].exists()
    finally:
        # 清理迁移产物，恢复现场
        for f in video_store.platform_dir("douyin").glob("douyin_7123456789012345002_测试*.mp4"):
            f.unlink()
        for f in video_store.platform_dir("bilibili").glob("BV1xxxxxxxxxx_老视频.mp4"):
            f.unlink()
        for f in video_store.platform_dir("youtube").glob("dQw4w9WgXcQ_老视频.mp4"):
            f.unlink()
        shutil.rmtree(Path(cfg.DATA_DIR) / "videos", ignore_errors=True)
