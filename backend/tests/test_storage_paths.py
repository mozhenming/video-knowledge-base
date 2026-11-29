# -*- coding: utf-8 -*-
"""0.1 产物路径管理测试（storage_service + /api/settings/storage-paths）。

覆盖：
- 7+2 项清单：当前路径/默认值/大小统计/网盘提示
- 自定义保存即时生效（config 属性随动）；空值恢复默认
- 校验拦截：与 data 目录重合 / 不可创建
- 网盘同步区检测（OneDrive 特征）→ warnings
- 临时目录迁移：make_asr_temp_dir 落 temp_root（video/_temp/）；启动清理双位置
"""
from __future__ import annotations

import time
from pathlib import Path


def _fresh_settings():
    from app.services import settings_service

    for k in ("path_exports", "path_logs", "path_covers", "path_asr_models",
              "path_temp", "path_cache"):
        settings_service.save({k: ""})


def test_list_storage_paths_shape(client):
    """GET /storage-paths 返回完整清单（视频×3 + data + 导出/日志/封面 + 模型 + 临时 + 缓存）。"""
    _fresh_settings()
    r = client.get("/api/settings/storage-paths")
    body = r.get_json()
    assert body["code"] == 0, body
    items = {i["key"]: i for i in body["data"]["items"]}
    # v1.5：+browser_profiles（抖音扫码登录持久 profile，只读展示）
    assert set(items) == {"video_douyin", "video_bilibili", "video_youtube",
                          "data_root", "exports", "logs", "covers",
                          "asr_models", "temp", "cache", "browser_profiles"}
    it = items["exports"]
    for field in ("path", "default_path", "is_custom", "size_bytes",
                  "size_files", "sync_warning", "desc"):
        assert field in it, field
    # 临时文件默认落 video/_temp/
    assert items["temp"]["path"].endswith("_temp")
    # ASR 模型默认 {BASE_DIR}/models
    assert items["asr_models"]["path"].endswith("models")
    # 缓存默认 {数据根}/cache（可见可清——yt-dlp/jieba 等可再生数据）
    assert items["cache"]["path"].endswith("cache")
    # 浏览器登录 profile 默认 {数据根}/browser_profiles/douyin（随 data_root 走）
    assert items["browser_profiles"]["path"].replace("\\", "/").endswith(
        "browser_profiles/douyin")


def test_save_exports_and_effective_immediately(client, tmp_path):
    """自定义导出目录：保存即生效（cfg.EXPORTS_DIR 随动），可恢复默认。"""
    from app import config as cfg

    _fresh_settings()
    custom = tmp_path / "我的导出"
    r = client.post("/api/settings/storage-paths", json={"exports": str(custom)})
    assert r.get_json()["code"] == 0, r.get_json()
    assert Path(cfg.EXPORTS_DIR) == custom.resolve()
    assert custom.is_dir()  # 自动创建
    # 恢复默认
    r2 = client.post("/api/settings/storage-paths", json={"exports": ""})
    assert r2.get_json()["code"] == 0
    assert Path(cfg.EXPORTS_DIR) == Path(cfg._DATA_ROOT) / "exports"


def test_validate_reject_data_overlap_and_bad_path(client):
    """校验：与 data 目录重合拦截；不可创建的路径拦截。"""
    from app import config as cfg

    _fresh_settings()
    bad = Path(cfg.DATA_DIR) / "exports"  # data 子目录——重合
    r = client.post("/api/settings/storage-paths", json={"exports": str(bad)})
    body = r.get_json()
    assert body["code"] != 0 and "重合" in body["msg"]
    # 不存在的父目录但可创建的会自动过；用文件占位的路径制造失败
    f = Path(cfg.DATA_DIR) / "占用.txt"
    f.write_text("x", encoding="utf-8")
    try:
        r2 = client.post("/api/settings/storage-paths", json={"logs": str(f)})
        assert r2.get_json()["code"] != 0
    finally:
        f.unlink(missing_ok=True)


def test_onedrive_warning(client, tmp_path):
    """网盘同步区路径：保存成功但附 warnings 提示。"""
    _fresh_settings()
    syncy = tmp_path / "OneDrive" / "exports"
    r = client.post("/api/settings/storage-paths", json={"exports": str(syncy)})
    body = r.get_json()
    assert body["code"] == 0, body
    assert body["data"]["warnings"], "网盘路径必须给同步提示"
    assert "同步" in body["data"]["warnings"][0]
    _fresh_settings()  # 恢复，防污染后续测试


def test_asr_temp_dir_and_cleanup(client):
    """临时目录落 temp_root（video/_temp/）；启动清理覆盖新位置与旧 %TEMP% 双位置。"""
    import tempfile

    from app.services.video_store import cleanup_orphan_asr_temps, make_asr_temp_dir

    d = make_asr_temp_dir()
    assert d.is_dir()
    assert "_temp" in str(d.parent), f"临时目录应在 video/_temp/ 下：{d}"
    assert d.name.startswith("vkb_asr_")
    # 用完即删语义由调用方 finally 负责——这里直接删再测孤儿清理
    import shutil

    shutil.rmtree(d, ignore_errors=True)
    # 孤儿：超龄目录被清（新旧位置各造一个）
    old_new = d  # 新位置
    old_new.mkdir(parents=True, exist_ok=True)
    legacy = Path(tempfile.gettempdir()) / "vkb_asr_legacy_test"
    legacy.mkdir(parents=True, exist_ok=True)
    os_utime = time.time() - 7 * 3600
    import os

    os.utime(old_new, (os_utime, os_utime))
    os.utime(legacy, (os_utime, os_utime))
    try:
        removed = cleanup_orphan_asr_temps(max_age_hours=6)
        assert removed >= 2
        assert not old_new.exists()
        assert not legacy.exists()
    finally:
        shutil.rmtree(old_new, ignore_errors=True)
        shutil.rmtree(legacy, ignore_errors=True)


def test_asr_models_dir_custom(client, tmp_path):
    """ASR 模型缓存目录可自定义（resolve 函数读设置）。"""
    from app.services.storage_service import asr_models_dir

    _fresh_settings()
    custom = tmp_path / "whisper-models"
    r = client.post("/api/settings/storage-paths", json={"asr_models": str(custom)})
    assert r.get_json()["code"] == 0
    assert asr_models_dir() == custom.resolve()
    _fresh_settings()


def test_cover_custom_dir_served_immediately(client, tmp_path):
    """封面目录运行中修改后立即命中（禁模块级绑定回归——v1.4.0 曾返回 404）。"""
    _fresh_settings()
    custom = tmp_path / "自定义封面"
    r = client.post("/api/settings/storage-paths", json={"covers": str(custom)})
    assert r.get_json()["code"] == 0, r.get_json()
    (custom / "probe.jpg").write_bytes(b"probe-bytes")
    r2 = client.get("/api/files/covers/probe.jpg")
    # 封面是静态文件直出（非 JSON 包装）
    assert r2.status_code == 200, r2.status_code
    assert r2.data == b"probe-bytes", r2.data[:80]
    # 恢复默认（走 API 才会同步 cfg 与模块绑定）
    client.post("/api/settings/storage-paths", json={"covers": ""})


def test_logs_custom_dir_reconfigures_handler(client, tmp_path):
    """日志目录运行中修改 → app.log 文件 handler 切到新目录（v1.4.0 曾永不生效）。"""
    import logging
    from logging.handlers import RotatingFileHandler

    _fresh_settings()
    custom = tmp_path / "自定义日志"
    try:
        r = client.post("/api/settings/storage-paths", json={"logs": str(custom)})
        assert r.get_json()["code"] == 0, r.get_json()
        handlers = [h for h in logging.getLogger().handlers
                    if isinstance(h, RotatingFileHandler)]
        assert handlers, "应存在 app.log 文件 handler"
        assert Path(handlers[-1].baseFilename).parent == custom.resolve()
    finally:
        # 收尾：移除文件 handler 并恢复默认，避免占用临时目录（Windows 删除失败）
        for h in [h for h in logging.getLogger().handlers
                  if isinstance(h, RotatingFileHandler)]:
            logging.getLogger().removeHandler(h)
            h.close()
        client.post("/api/settings/storage-paths", json={"logs": ""})
        for h in [h for h in logging.getLogger().handlers
                  if isinstance(h, RotatingFileHandler)]:
            logging.getLogger().removeHandler(h)
            h.close()


def test_browser_check_endpoint(client):
    """0.2 浏览器检测端点：结构完整（edge/chrome bool + ok + tip）。"""
    r = client.get("/api/settings/browser-check")
    body = r.get_json()
    assert body["code"] == 0, body
    d = body["data"]
    assert isinstance(d["edge"], bool) and isinstance(d["chrome"], bool)
    assert d["ok"] == (d["edge"] or d["chrome"])
    assert d["tip"]


def test_cache_dir_default_and_custom(client, tmp_path):
    """缓存目录：默认 {数据根}/cache；可自定义（resolve 函数读设置）。"""
    from app.services.storage_service import cache_dir

    _fresh_settings()
    assert cache_dir().as_posix().endswith("cache")  # 默认派生
    custom = tmp_path / "我的缓存"
    r = client.post("/api/settings/storage-paths", json={"cache": str(custom)})
    assert r.get_json()["code"] == 0
    assert cache_dir() == custom.resolve()
    _fresh_settings()


def test_clear_cache_endpoint(client):
    """清理缓存：只清可再生缓存目录，返回清理量；可重复调用（幂等）。"""
    from app.services.storage_service import cache_dir

    _fresh_settings()
    d = cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "ytdlp").mkdir(exist_ok=True)
    (d / "ytdlp" / "demo.cache").write_bytes(b"x" * 1024)
    (d / "jieba.cache").write_bytes(b"y" * 2048)
    r = client.post("/api/settings/clear-cache")
    body = r.get_json()
    assert body["code"] == 0, body
    assert body["data"]["freed_bytes"] >= 3072
    assert body["data"]["freed_files"] >= 2
    assert not (d / "jieba.cache").exists()
    assert not (d / "ytdlp" / "demo.cache").exists()
    # 幂等：再清一次不报错
    r2 = client.post("/api/settings/clear-cache")
    assert r2.get_json()["code"] == 0
    _fresh_settings()


def test_ytdlp_cache_dir_redirected(client):
    """yt-dlp 缓存改道项目 cache/（默认 %APPDATA%/yt-dlp 落 C 盘——用户红线）。"""
    from app.adapters.youtube.client import _yt_dlp_argv
    from app.services.storage_service import cache_dir

    _fresh_settings()
    argv = _yt_dlp_argv()
    assert "--cache-dir" in argv
    idx = argv.index("--cache-dir")
    assert argv[idx + 1] == str(cache_dir() / "ytdlp")
    assert "AppData" not in argv[idx + 1]  # 绝不落 C 盘用户目录
    _fresh_settings()


def test_jieba_cache_file_in_cache_dir(client):
    """jieba 分词缓存指到 cache/jieba.cache（不混临时区/系统 TEMP）。"""
    from app.services.storage_service import cache_dir, jieba_cache_file

    _fresh_settings()
    f = jieba_cache_file()
    assert f == cache_dir() / "jieba.cache"
    assert f.parent.is_dir()  # 目录已自动创建
    _fresh_settings()


def test_cache_path_reject_data_overlap(client, tmp_path):
    """缓存路径防删库：不能与 data/视频/模型目录互为父子（清理缓存会清空目录内容）。"""
    from app import config as cfg

    _fresh_settings()
    # 1) 指向 data 目录本身 → 拒绝
    r = client.post("/api/settings/storage-paths", json={"cache": str(cfg.DATA_DIR)})
    assert r.get_json()["code"] != 0
    # 2) 指向 data 的父目录（清空会连 data 一起删）→ 拒绝
    r2 = client.post("/api/settings/storage-paths", json={"cache": str(cfg.DATA_DIR.parent)})
    assert r2.get_json()["code"] != 0
    # 3) 指向 data 的子目录 → 拒绝
    sub = cfg.DATA_DIR / "sub_cache"
    r3 = client.post("/api/settings/storage-paths", json={"cache": str(sub)})
    assert r3.get_json()["code"] != 0
    # 4) 指向视频根 → 拒绝
    from app.services.video_store import video_root_default

    r4 = client.post("/api/settings/storage-paths", json={"cache": str(video_root_default())})
    assert r4.get_json()["code"] != 0
    # 5) 正常独立目录 → 放行
    ok_dir = tmp_path / "ok_cache"
    r5 = client.post("/api/settings/storage-paths", json={"cache": str(ok_dir)})
    assert r5.get_json()["code"] == 0
    _fresh_settings()


def test_cleanup_covers_all_temp_prefixes(client, tmp_path):
    """孤儿清理覆盖面：vkb_asr_/vkb_browser_/vkb_restore_in_/ytsub_ 全部前缀都清。"""
    import os
    import time as _time

    from app.services.storage_service import temp_root
    from app.services.video_store import cleanup_orphan_asr_temps

    _fresh_settings()
    root = temp_root()
    root.mkdir(parents=True, exist_ok=True)
    olds = []
    for prefix in ("vkb_asr_", "vkb_browser_", "vkb_restore_in_", "ytsub_"):
        d = root / f"{prefix}孤儿_{os.getpid()}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "x.tmp").write_bytes(b"0" * 16)
        old = _time.time() - 7 * 3600  # 7h 前（超 6h 清理阈值）
        os.utime(d, (old, old))
        olds.append(d)
    # 新鲜目录（1 分钟内）不删
    fresh = root / "vkb_asr_新鲜"
    fresh.mkdir(exist_ok=True)
    removed = cleanup_orphan_asr_temps(max_age_hours=6)
    assert removed >= 4, f"应清理 4 个孤儿，实际 {removed}"
    for d in olds:
        assert not d.exists(), f"{d.name} 未被清理"
    assert fresh.exists()  # 新鲜的保留
    import shutil

    shutil.rmtree(fresh, ignore_errors=True)
    _fresh_settings()
