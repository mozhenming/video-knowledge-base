# -*- coding: utf-8 -*-
"""安全审计回归（2026-11-08 审计修复的锁回归）。

T42.1 备份包 Zip Slip 拦截（路径穿越成员/符号链接成员）
T42.2 备份上传 filename 路径穿越拦截（basename 归一 + .zip 后缀校验）
T42.3 yt-dlp argv 注入防御（`--` 分隔 + 非 http(s) 链接拒绝）
T42.4 短链 302 展开 host 精确匹配（子串判断绕过封堵）
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path


# ---- T42.1 备份包 Zip Slip ----

def _make_zip(path: Path, members: dict[str, bytes], symlink: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": 1, "includes_videos": False}))
        zf.writestr("vkb.db", "db-bytes")
        for name, data in members.items():
            zf.writestr(name, data)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = 0o120777 << 16  # Unix 符号链接模式位
            zf.writestr(zi, "target")
    return path


def test_stage_restore_rejects_zip_slip(client, tmp_path):
    """含 ../、盘符、绝对路径成员的备份包一律拒绝，且不落盘到解压根之外。"""
    from app.services import backup_service

    evil = tmp_path / "evil.zip"
    _make_zip(evil, {"../escape.txt": b"x", "video/a.mp4": b"y"})
    try:
        backup_service.stage_restore(evil)
        assert False, "应拦截含 ../ 成员的包"
    except ValueError as exc:
        assert "非法路径" in str(exc)
    assert not (tmp_path / "escape.txt").exists()

    evil2 = tmp_path / "evil2.zip"
    _make_zip(evil2, {"C:/windows/evil.txt": b"x"})
    try:
        backup_service.stage_restore(evil2)
        assert False, "应拦截含盘符成员的包"
    except ValueError as exc:
        assert "非法路径" in str(exc)


def test_stage_restore_rejects_symlink_member(client, tmp_path):
    """符号链接成员拒绝（可指向解压根外目标）。"""
    from app.services import backup_service

    evil = tmp_path / "link.zip"
    _make_zip(evil, {}, symlink="innocent.txt")
    try:
        backup_service.stage_restore(evil)
        assert False, "应拦截符号链接成员"
    except ValueError as exc:
        assert "符号链接" in str(exc)


# ---- T42.2 备份上传 filename 路径穿越 ----

def test_backup_import_filename_traversal_blocked(client, tmp_path, monkeypatch):
    """f.filename 带 ../../ 只取 basename：不落盘临时目录之外。"""
    import tempfile as _tf

    updir = tmp_path / "restore_in"

    def _mkdtemp(**kw):
        updir.mkdir(parents=True, exist_ok=True)
        return str(updir)

    monkeypatch.setattr(_tf, "mkdtemp", _mkdtemp)
    # 逃逸落点（修复前会写到这里）：updir/../..//evil_escape.zip
    escape = tmp_path.parent / "evil_escape.zip"
    evil_name = "..\\..\\evil_escape.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": 1, "includes_videos": False}))
        zf.writestr("vkb.db", "db-bytes")
    buf.seek(0)
    r = client.post("/api/settings/backup/import",
                    data={"file": (buf, evil_name)},
                    content_type="multipart/form-data")
    body = r.get_json()
    assert body.get("code") == 0, f"basename 归一后应正常暂存：{body}"
    assert not escape.exists(), "文件名穿越逃逸：文件落在临时目录之外"
    # 非 .zip 后缀拦截（basename 归一后的二次校验）
    r2 = client.post("/api/settings/backup/import",
                     data={"file": (io.BytesIO(b"x"), "../../evil.txt")},
                     content_type="multipart/form-data")
    assert ".zip" in (r2.get_json().get("msg") or "")


# ---- T42.3 yt-dlp argv 注入 ----

def test_ytdlp_argv_separator_and_url_guard(client, monkeypatch, tmp_path):
    """url 经 `--` 分隔传入；非 http(s) 链接直接拒绝。"""
    from app.services import video_downloader as vd
    from app.utils.result import ApiError

    calls: list[list[str]] = []

    async def _fake_exec(*argv, **kwargs):
        calls.append(list(argv))

        class _P:
            returncode = 1

            def kill(self):
                pass

            async def communicate(self):
                return b"", b"ERROR: fake"

        return _P()

    monkeypatch.setattr(vd.asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(vd, "_locate_ffmpeg", lambda: "fake-ffmpeg")
    monkeypatch.setattr(vd, "_yt_dlp_argv", lambda: ["yt-dlp"])

    url = "https://www.youtube.com/watch?v=sec00000001"
    try:
        asyncio.run(vd.download_via_ytdlp(url, tmp_path, "sec00000001",
                                          "t", platform="youtube", quality="480p"))
    except ApiError:
        pass  # 下载失败可接受——argv 已捕获
    assert calls, "应触发子进程调用"
    argv = calls[0]
    assert "--" in argv, "url 前应有 `--` 位置参数分隔符"
    assert argv[argv.index("--") + 1] == url

    # 伪造选项型链接：入口直接拒绝，不进子进程
    calls.clear()
    try:
        asyncio.run(vd.download_via_ytdlp("--exec=calc", tmp_path, "x", "t",
                                          platform="youtube", quality="480p"))
        assert False, "应拒绝非 http(s) 链接"
    except ApiError as exc:
        assert "链接格式非法" in str(exc)
    assert not calls, "拒绝的链接不应触发子进程"


# ---- T42.4 短链 host 精确匹配 ----

def test_shortlink_host_not_substring_bypass(client, monkeypatch):
    """evil.com/?x=v.douyin.com 不再命中抖音短链展开（子串绕过封堵）。"""
    import httpx

    requested: list[str] = []

    def _fake_get(url, **kw):
        requested.append(str(url))

        class _R:
            url = "https://www.douyin.com/video/123"

        return _R()

    monkeypatch.setattr(httpx, "get", _fake_get)
    from app.api.videos import _extract_aweme_id

    got = _extract_aweme_id("https://evil.com/?x=v.douyin.com/sov4vXtYFT8/")
    assert got == ""
    assert not requested, "不应向非抖音 host 发起短链展开请求"
