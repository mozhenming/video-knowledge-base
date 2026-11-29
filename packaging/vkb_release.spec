# -*- mode: python ; coding: utf-8 -*-
"""vkb 正式打包 spec（onefile + windowed）——构建链单一事实源。

用法：.venv/Scripts/python.exe -m PyInstaller packaging/vkb_release.spec --noconfirm
产物：dist/vkb.exe（onefile 窗口壳，内嵌便携 Python 全依赖）

20261118 审计修（D#5/D#16）：
- 收集清单与 vkb_smoke.spec 同源（惰性 import 静态盲区——此前 ps1 内联清单
  与冒烟 spec 双轨漂移，onefile 缺 yt_dlp/f2/lightrag 等运行期缺模块）；
- 由 spec 取代 ps1 内联 PyInstaller 参数（双轨漂移源根治）。
- 实测坑：CLI 多个 --collect-submodules 会走 _child.py 子进程收集，lightrag
  import 时污染子进程 argv（unrecognized arguments: 936 824 之谜）——
  spec 形态进程内收集无此问题，冒烟链长期实证。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPECDIR = Path(SPECPATH)          # packaging/
PROJ = SPECDIR.parent             # video-knowledge-base/
BACKEND = PROJ / "backend"

# sqlite_vec 的 vec0.dll 由 ctypes 动态加载，必须手动收（同 smoke.spec 实测坑）
binaries = []
# B-05 修（20261124）：frozen 形态 yt-dlp 子进程通道（video_downloader._yt_dlp_argv frozen 分支）
_yt_dlp_exe = PROJ / "packaging" / "bin" / "yt-dlp.exe"
if _yt_dlp_exe.exists():
    binaries.append((str(_yt_dlp_exe), "."))
try:
    import sqlite_vec
    _vec_dll = Path(sqlite_vec.__file__).resolve().parent / "vec0.dll"
    if _vec_dll.exists():
        binaries.append((str(_vec_dll), "sqlite_vec"))
except Exception:
    pass

datas = [
    (str(PROJ / "frontend" / "dist"), "frontend/dist"),
    (str(BACKEND / "config"), "config"),
    (str(BACKEND / "app" / "prompts"), "app/prompts"),
    # v1.8.5：品牌托盘图标（launcher pystray 用；DESIGN.md §19）
    (str(PROJ / "frontend" / "src" / "assets" / "brand" / "app-icon-64.png"), "brand"),
]
for pkg in ("jieba", "faster_whisper", "f2"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
# BUG-NEW-1 修（20261127）：tiktoken BPE 词表预置（与根 vkb.spec 同步——两 spec 改动必须一致）
datas += [(str(PROJ / "packaging" / "tiktoken-cache"), "tiktoken-cache")]

hiddenimports = []
for pkg in ("faster_whisper", "ctranslate2", "tokenizers", "av", "jieba",
            "imageio_ffmpeg", "yt_dlp", "DrissionPage", "sqlite_vec",
            "f2", "lightrag", "httpx", "apscheduler",
            # P3 修（20261120 安装器生命周期轮实测）：tiktoken 编码定义在
            # tiktoken_ext.openai_public（o200k_base）——不收则打包后 lightrag
            # 计 token 报「Unknown encoding」致图谱检索降级
            "tiktoken", "tiktoken_ext"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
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
    [str(BACKEND / "launcher.py")],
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
    a.binaries,
    a.datas,
    [],
    name="vkb",
    icon=str(PROJ / "frontend" / "src" / "assets" / "brand" / "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,         # 窗口壳（launcher.py 托盘/窗口模式）
    disable_windowed_traceback=False,
)
