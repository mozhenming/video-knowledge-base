# -*- coding: utf-8 -*-
"""0.6 下载画质 + 0.6b 备份/换机导出测试。

覆盖：
- 0.6 _fmt_args_for：worst/480p/720p/1080p/max → yt-dlp -f 高度上限；无 ffmpeg 兜底
- 0.6 画质设置仅模式三生效（temp 固定 worst）——mock 下载断言 quality 参数
- 0.6b 导出 zip 结构（vkb.db + secret.key + manifest，视频可选）
- 0.6b stage_restore 校验（缺 manifest/vkb.db 拦截）
- 0.6b run_pending_restore 文件覆盖 + 重建标记；finalize_restore 消费标记
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path


# ---- 0.6 画质 ----

def test_fmt_args_mapping():
    """画质档 → -f 高度上限映射正确。

    对账实锤（20261120）：worst 是转写专用档改为音轨优先 ba/b——
    旧 height<=240 表达式对最低 360p 的视频无匹配 → 兜底落纯视频流 → 无音轨。
    """
    from app.services.video_downloader import _fmt_args_for

    ffmpeg = "C:/fake/ffmpeg.exe"
    # worst（转写档）：音轨优先，不再限制高度
    worst = _fmt_args_for("worst", ffmpeg, is_bili=False)
    assert worst[worst.index("-f") + 1] == "ba/b", worst
    assert "--merge-output-format" in worst
    # 其余画质档维持高度上限映射
    for q, h in (("480p", 480), ("720p", 720),
                 ("1080p", 1080), ("max", 1000000)):
        args = _fmt_args_for(q, ffmpeg, is_bili=False)
        fexpr = args[args.index("-f") + 1]
        assert f"height<={h}" in fexpr, (q, fexpr)
        assert "--merge-output-format" in args
    # 无 ffmpeg：YouTube 单文件兜底；B站明确报错
    yt = _fmt_args_for("480p", None, is_bili=False)
    assert "b[ext=mp4]/b" in yt
    import pytest

    from app.utils.result import ApiError

    with pytest.raises(ApiError):
        _fmt_args_for("480p", None, is_bili=True)


def test_quality_only_for_keep_mode(client, monkeypatch):
    """模式二（temp）转写素材固定 worst；模式三（keep）读设置。"""
    import app.services.video_downloader as vd
    from app.api import imports
    from app.services import settings_service

    seen = {"qualities": []}

    def _fake_dl(platform, page_url, vid, title, dest_dir, cookie="", quality=None):
        seen["qualities"].append(quality)
        p = dest_dir / f"{platform}_{vid}_q.mp4"
        p.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return p, True

    class _FakeBili:
        def __init__(self, cookie=""):
            pass

        async def get_video_detail(self, url):
            from app.adapters.base import RawVideo
            return RawVideo(aweme_id="BV1quality01", title="q",
                            video_url="https://www.bilibili.com/video/BV1quality01",
                            subtitle_text="字幕")

        async def get_ai_summary(self, vid):
            return ""

        async def get_subtitle(self, vid):
            return "字幕"

    monkeypatch.setattr(imports, "BilibiliClient", _FakeBili)
    monkeypatch.setattr(vd, "download_platform_video", _fake_dl)
    url = "https://www.bilibili.com/video/BV1quality01"
    # temp 模式 → worst
    settings_service.save({"video_download_policy": "temp", "video_quality": "1080p"})
    r = client.post("/api/imports/single", json={"url": url}).get_json()
    assert r["code"] == 0, r
    assert seen["qualities"][-1] == "worst", "模式二必须固定最低画质"
    # keep 模式 → None（下载器读设置）
    settings_service.save({"video_download_policy": "keep"})
    r2 = client.post("/api/imports/single", json={"url": url}).get_json()
    assert r2["code"] == 0, r2
    assert seen["qualities"][-1] is None, "模式三应把画质交给设置决定"
    # 清理测试文件
    from app.services import video_store

    for f in video_store.platform_dir("bilibili").glob("*BV1quality01*"):
        f.unlink()


def test_quality_setting_roundtrip(client):
    """画质设置保存/读取（video-dirs 响应带 quality）。"""
    from app.services import settings_service

    settings_service.save({"video_quality": "720p"})
    r = client.get("/api/settings/video-dirs")
    assert r.get_json()["data"]["quality"] == "720p"
    settings_service.save({"video_quality": "bad-value"})
    r2 = client.get("/api/settings/video-dirs")
    assert r2.get_json()["data"]["quality"] == "480p", "非法值回退默认"
    settings_service.save({"video_quality": ""})


# ---- 0.6b 备份 ----

def test_export_backup_zip_structure(client, tmp_path, monkeypatch):
    """导出 zip 含 vkb.db + secret.key + manifest；视频可选。"""
    from app.services import backup_service, crypto_service, storage_service

    crypto_service.ensure_key()  # 测试库首次生成 Fernet 密钥（生产在首次加密时生成）
    monkeypatch.setattr(storage_service, "exports_dir", lambda: tmp_path)
    result = backup_service.export_backup(include_videos=False)
    out = Path(result["path"])
    assert out.exists() and out.name.startswith("vkb_backup_")
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        assert "vkb.db" in names
        assert "secret.key" in names
        assert "manifest.json" in names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["includes_videos"] is False
    assert not any(n.startswith("video/") for n in names)


def test_stage_restore_validation(client, tmp_path):
    """导入校验：缺 manifest / 缺 vkb.db 拦截；合法包暂存成功。"""
    import tempfile

    from app.services import backup_service

    # 坏包：缺 manifest
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("vkb.db", "x")
    try:
        backup_service.stage_restore(bad)
        assert False, "应拦截缺 manifest 的包"
    except ValueError as exc:
        assert "manifest" in str(exc)
    # 坏包：缺 vkb.db
    bad2 = tmp_path / "bad2.zip"
    with zipfile.ZipFile(bad2, "w") as zf:
        zf.writestr("manifest.json", "{}")
    try:
        backup_service.stage_restore(bad2)
        assert False, "应拦截缺 vkb.db 的包"
    except ValueError as exc:
        assert "vkb.db" in str(exc)
    # 好包
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": 1, "includes_videos": False}))
        zf.writestr("vkb.db", "db-bytes")
    result = backup_service.stage_restore(good)
    assert "vkb.db" in result["items"]
    assert backup_service.has_pending_restore()
    # 清理 pending（不真跑恢复）
    import shutil

    from app import config as cfg

    shutil.rmtree(Path(cfg.DATA_DIR) / backup_service.RESTORE_DIRNAME, ignore_errors=True)


def test_run_pending_restore_and_finalize(client, monkeypatch):
    """恢复：文件覆盖 + 重建标记；finalize 消费标记并重建。"""
    import shutil

    from app import config as cfg
    from app.services import backup_service

    data_dir = Path(cfg.DATA_DIR)
    pending = data_dir / backup_service.RESTORE_DIRNAME
    if pending.exists():
        shutil.rmtree(pending, ignore_errors=True)
    pending.mkdir(parents=True, exist_ok=True)
    (pending / "manifest.json").write_text(
        json.dumps({"format": 1}), encoding="utf-8")
    (pending / "vkb.db").write_bytes(b"RESTORED-DB")
    (pending / "secret.key").write_bytes(b"RESTORED-KEY")
    rebuilt = {"n": -1}
    monkeypatch.setattr(backup_service, "rebuild_all_vectors",
                        lambda limit=0: rebuilt.__setitem__("n", 7) or 7)
    try:
        # 保护真实 DB/密钥：备份现场再恢复回原样
        real_db = Path(cfg.DB_PATH)
        real_key = Path(cfg.FERNET_KEY_PATH)
        keep_db = real_db.read_bytes() if real_db.exists() else None
        keep_key = real_key.read_bytes() if real_key.exists() else None
        report = backup_service.run_pending_restore()
        assert report["restored_db"] is True
        assert report["restored_secret"] is True
        assert real_db.read_bytes() == b"RESTORED-DB"
        assert backup_service._data_dir().joinpath(".restore_needs_rebuild").exists()
        done = backup_service.finalize_restore()
        assert done == 7, "finalize 应消费标记并调用全量重建"
        assert rebuilt["n"] == 7
        assert not backup_service._data_dir().joinpath(".restore_needs_rebuild").exists()
        # 恢复现场（测试绝不破坏生产库）
        if keep_db is not None:
            real_db.write_bytes(keep_db)
        if keep_key is not None:
            real_key.write_bytes(keep_key)
    finally:
        shutil.rmtree(pending, ignore_errors=True)
        (data_dir / ".restore_needs_rebuild").unlink(missing_ok=True)
