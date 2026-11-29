# -*- mode: python ; coding: utf-8 -*-
"""V-A PyInstaller 打包冒烟 spec（onedir + 控制台）。

验证目标（阶段 0.8 前置技术验证）：
Flask + sqlite-vec + faster-whisper + DrissionPage + yt-dlp + jieba 全栈
可打包成 exe 并启动服务（/api/health 过 + 页面可开）。

用法：.venv/Scripts/python.exe -m PyInstaller packaging/vkb_smoke.spec --noconfirm
产物：dist/vkb-smoke/（onedir；用户数据 data/video 生成在 exe 旁）

打包口径（V-C f2 定夺）：直接从当前 venv 打包，**不按 requirements 重装**——
f2 钉子（babel/click/pydantic）已漂移且实测兼容，锁回旧版反而破坏 lightrag。
"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPECDIR = Path(SPECPATH)          # packaging/
PROJ = SPECDIR.parent             # video-knowledge-base/
BACKEND = PROJ / "backend"

# sqlite-vec 的 loadable 扩展 vec0.dll 由 ctypes 动态加载（sqlite_vec.load），
# PyInstaller 静态分析追踪不到——必须手动收进包内 sqlite_vec/ 目录，
# 否则运行时报 sqlite3.OperationalError「找不到指定的模块」（V-A 实测坑）
binaries = []
try:
    import sqlite_vec
    _vec_dll = Path(sqlite_vec.__file__).resolve().parent / "vec0.dll"
    if _vec_dll.exists():
        binaries.append((str(_vec_dll), "sqlite_vec"))
except Exception:
    pass

datas = [
    (str(PROJ / "frontend" / "dist"), "frontend/dist"),   # SPA 构建产物
    (str(BACKEND / "config"), "config"),                  # 预置分类树等静态配置
    (str(BACKEND / "app" / "prompts"), "app/prompts"),    # Prompt 模板（可修改 skill）
]
# 包数据：jieba 词典（FTS 预分词依赖）、faster-whisper 预处理器配置
for pkg in ("jieba", "faster_whisper"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

# 惰性 import（函数内 import）PyInstaller 静态分析发现不了，必须显式收
hiddenimports = []
for pkg in ("faster_whisper", "ctranslate2", "tokenizers", "av", "jieba",
            "imageio_ffmpeg", "yt_dlp", "DrissionPage", "sqlite_vec",
            "f2", "lightrag", "httpx", "apscheduler"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
# app 内被函数内 import 的模块（grep "    from app." 确认过的清单）
hiddenimports += [
    "app.services.asr", "app.services.douyin_collector",
    "app.services.video_downloader", "app.services.video_store",
    "app.services.crypto_service", "app.services.settings_service",
    "app.adapters.douyin.browser_client", "app.adapters.douyin.cookie_service",
    "app.adapters.douyin.search_client", "app.adapters.douyin.api_endpoints",
    "app.adapters.websearch.anysearch", "app.adapters.websearch.tavily",
    "app.adapters.websearch.bing_html", "app.adapters.websearch.github",
]

a = Analysis(
    [str(BACKEND / "run.py")],
    pathex=[str(BACKEND)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "tkinter", "PIL.ImageQt", "pytest", "IPython"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="vkb-smoke",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,          # 冒烟要看服务日志；4.x pywebview 版改 windowed
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="vkb-smoke",
)
