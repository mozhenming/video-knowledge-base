# -*- mode: python ; coding: utf-8 -*-
import os

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import collect_data_files

datas = [('frontend/dist', 'frontend/dist'), ('backend/config', 'config'), ('backend/app/prompts', 'app/prompts'),
         # 20261125 排查轮发现：launcher 托盘图标 frozen 走 _MEIPASS/brand/app-icon-64.png——
         # 此前没收 → 托盘降级蓝色占位方块（大肥鱼托盘图标丢失，与 exe 图标同族问题）
         ('frontend/src/assets/brand', 'brand')]
binaries = []
# B-05（20261124/25 双修）：frozen 形态 yt-dlp 子进程通道——video_downloader/youtube client
# 的 frozen 分支取 _MEIPASS/yt-dlp.exe；缺此文件安装版 YouTube/B 站下载必炸「构建缺陷」。
# 20261125 回归根治：此前 bat 命令行模式 --noconfirm 会重新生成本 spec 抹掉手动行——
# bat 已改为 `PyInstaller --noconfirm vkb.spec` 显式 spec 模式，手动行不再被覆盖。
_yt_dlp_exe = os.path.join(SPECPATH, "packaging", "bin", "yt-dlp.exe")
if os.path.exists(_yt_dlp_exe):
    binaries.append((_yt_dlp_exe, "."))
hiddenimports = ['app.services.asr', 'app.services.video_store', 'app.services.douyin_collector', 'app.services.video_downloader', 'app.services.crypto_service', 'app.services.settings_service', 'app.adapters.douyin.browser_client', 'app.adapters.douyin.cookie_service', 'app.adapters.douyin.search_client', 'app.adapters.douyin.api_endpoints', 'app.adapters.websearch.anysearch', 'app.adapters.websearch.tavily', 'app.adapters.websearch.bing_html', 'app.adapters.websearch.github']
hiddenimports += collect_submodules('yt_dlp')
hiddenimports += collect_submodules('DrissionPage')
# 20261126 BUG-008：collect_submodules 只收 py——DrissionPage 运行时数据 2 个零收录：
# _configs/configs.ini（ChromiumOptions.__init__ 默认 read，缺=默认浏览器路径配置全空，
# 「无法找到浏览器可执行文件路径」嫌疑根因）+ _functions/suffixes.dat（cookie 域后缀提取表，
# 缺=cookies.py:121 提取失效）。与 BUG-001 f2 同族。
datas += collect_data_files('DrissionPage')
hiddenimports += collect_submodules('ctranslate2')
hiddenimports += collect_submodules('tokenizers')
hiddenimports += collect_submodules('av')
hiddenimports += collect_submodules('imageio_ffmpeg')
hiddenimports += collect_submodules('f2')
# BUG-NEW-1 修（20261127 两遍全量审核实锤）：tiktoken 编码定义在 tiktoken_ext.openai_public
# （o200k_base）——registry 靠 pkgutil.iter_modules 动态发现插件，静态分析看不到，
# 不收则 PYZ 无此模块（装机日志 Plugins found: [] → Unknown encoding o200k_base →
# 图谱入图/检索/可视化三大功能全降级）。源码在 vkb_release.spec:57 修过但主线
# bat 用的本 spec 从未带上（「修复被覆盖复发」再现）——两 spec 改动必须同步。
hiddenimports += collect_submodules('tiktoken')
hiddenimports += collect_submodules('tiktoken_ext')
# BPE 词表预置：o200k_base 首用联网下载 3.6MB（离线/被墙必炸）——随包预置缓存，
# knowledge_graph._ensure_tiktoken_ready 启动时复制到 tiktoken 缓存目录命中免下载
datas += [(os.path.join(SPECPATH, "packaging", "tiktoken-cache"), "tiktoken-cache")]
# 20261126 BUG-001 修复：collect_submodules 只收 py 模块——f2 的 7 个数据文件
# （conf/*.yaml ×4、apps/douyin/algorithm/webcast_signature.js、languages/*.mo ×2）
# 零收录 → frozen 读不到 conf.yaml，cookie 校验/采集全炸「配置文件不存在」。
# B-03 同族回归（上次修法被 --noconfirm 重生成 spec 抹掉）；两行必须并存。
datas += collect_data_files('f2')
# 20261125：filter 排除 lightrag.api——其 config.py 模块级 parse_args() 会吃
# PyInstaller 进程 argv 直接 SystemExit（spec 模式实跑炸点）；项目只用核心子包
# （knowledge_graph.py：LightRAG/QueryParam/kg.shared_storage），不用 api 服务端。
hiddenimports += collect_submodules('lightrag', filter=lambda n: not n.startswith('lightrag.api'))
hiddenimports += collect_submodules('httpx')
hiddenimports += collect_submodules('apscheduler')
# 20261125 图二修复：DrissionPage（4.1）依赖 lxml/requests/cssselect/DownloadKit/
# websocket-client/click——其中 **lxml.etree 的 .pyd C 扩展**未被静态分析收录（只进了
# py 模块），`from lxml import etree` ImportError 被 cookie_service 误报「组件未安装」。
# collect_all 全收（datas+binaries+hiddenimports，binaries 含 .pyd）。
tmp_ret = collect_all('lxml')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# 20261125 图三修复：certifi CA 证书——cacert.pem 不进包则 frozen HTTPS 必炸
# [SSL: CERTIFICATE_VERIFY_FAILED]（LLM 测试连接现场实锤）。官方收法 collect_data_files。
datas += collect_data_files('certifi')
# PySocks：urllib3 的 socks5:// 代理可选依赖（设置支持 network_proxy socks5，缺失时代理请求炸）
tmp_ret = collect_all('socks')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('sqlite_vec')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('faster_whisper')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('jieba')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('sherpa_onnx')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('webview')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pystray')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['backend/launcher.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# 20261125 治本选项2：onefile → onedir——启动不再向 %TEMP% 解压 653MB 副本
# （_MEI* 泄漏根治：被杀/崩溃也不留垃圾；启动更快）。EXE 只做 bootloader，
# 内容全部进 COLLECT 目录（dist/vkb/vkb.exe + dist/vkb/_internal/*）。
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='vkb',
    # 20261125 图标修复：根 spec 补 icon（与 vkb_release.spec:94 同款）——此前 bat 主线
    # 打包从未配 icon，桌面快捷方式继承 exe 图标变默认「白纸」（大肥鱼图标丢失）。
    icon=os.path.join(SPECPATH, "frontend", "src", "assets", "brand", "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name='vkb',
)
