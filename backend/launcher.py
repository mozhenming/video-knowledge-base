# -*- coding: utf-8 -*-
"""pywebview 窗口壳（4.1）：Flask 本地服务 + 桌面窗口 + 托盘最小化。

- 无黑窗：Flask 在后台线程，webview 窗口加载 127.0.0.1:{port}
- 关闭行为可控：点 × 弹确认（退出 / 最小化到托盘）
- 托盘：pystray 图标（双击显示窗口；菜单 退出）

用法：.venv/Scripts/python.exe backend/launcher.py [--port 5000]
打包后：vkb.exe 双击即开（4.2 Inno Setup 分发）
"""
from __future__ import annotations

import os
import sys

# B-04 修（20261124）：PyInstaller frozen 在中文 Windows 默认 cp936——无 LLM 兜底路径曾抛
# 「'gbk' codec can't encode '\\ufffd'」。双管：①subprocess 带 UTF-8（yt-dlp 等子进程）；
# ②运行时输出流 reconfigure（windowed 形态 stderr 写入编码错误源之一）。
os.environ.setdefault("PYTHONUTF8", "1")
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass  # 某些流不支持 reconfigure（NullWriter 等）不阻断启动

import argparse
import threading

PORT = 5000


def _start_flask(port: int) -> None:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from run import main as run_main

    sys.argv = ["run.py", "--no-browser", "--port", str(port)]
    t = threading.Thread(target=run_main, daemon=True, name="flask")
    t.start()
    import time
    import urllib.request

    # v1.8.5 修（安装区实测实锤）：旧值 25s——首启动对旧库做「向量维度迁移+全库重建」
    # （如 1536→640）耗时可达 2 分钟+，25s 必超时误杀（RuntimeError 服务启动超时弹错退进程）。
    # 上限提到 300s；等待期不阻塞重建（Flask 初始化在独立线程内继续）。
    for _ in range(600):  # 最多等 300s 起服务（首启动含维度迁移/全库重建，可能 2 分钟+）
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2)
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("服务启动超时（300s）——请查看 logs/run.log 是否仍在初始化（首启动全库重建耗时较长）")


def _tray(webview_app, icon_image):
    """托盘（pystray）：双击显示窗口；菜单退出。"""
    import pystray

    def on_show(icon, item):
        for w in webview_app.windows:
            w.restore()
            w.show()

    def on_quit(icon, item):
        icon.stop()
        for w in list(webview_app.windows):
            w.destroy()

    menu = pystray.Menu(
        pystray.MenuItem("显示窗口", on_show, default=True),
        pystray.MenuItem("退出", on_quit),
    )
    icon = pystray.Icon("vkb", icon_image, "视频知识库", menu)
    threading.Thread(target=icon.run, daemon=True, name="tray").start()
    return icon


_MUTEX_HANDLE = None  # 单实例锁句柄（模块级持有，防 GC 提前释放锁）


def _acquire_single_instance() -> bool:
    """单实例锁（BUG-003 修，20261126 双开实测：两进程+两窗口+两套定时任务同库并发，
    采集会发两遍、port 文件互相覆盖）。返回 True=首实例继续启动；False=已有实例，已提示并拉前台。

    关键时机：必须在 _start_flask 之前调——锁晚了第二实例已开 DB+调度器才退出（附录 B 原样
    照抄的坑）。卸载器的 --stats-json 不走本锁（在调用点之前已 return，统计不受影响）。
    """
    import ctypes
    import hashlib

    key = os.path.abspath(sys.argv[0]).encode("utf-8")
    name = "Local\\vkb_" + hashlib.md5(key).hexdigest()[:12]
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    if kernel32.GetLastError() != 183:  # 183=ERROR_ALREADY_EXISTS；非重复创建即首实例
        global _MUTEX_HANDLE
        _MUTEX_HANDLE = handle  # 句柄保持到进程退出（进程亡=锁自动释放）
        return True

    # 已有实例在跑：读它写的 port 文件提示端口（自定义 data_root 时读不到则兜底 5000）
    port = "5000"
    try:
        from pathlib import Path

        base = Path(sys.executable).parent if getattr(sys, "frozen", False) \
            else Path(__file__).resolve().parent.parent
        pf = base / "data" / "port"
        if pf.exists():
            port = pf.read_text(encoding="utf-8").strip() or port
    except Exception:
        pass
    # 把已有窗口拉到前台（找不到窗口也照常提示退出）
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, "视频收藏夹知识库管理器")
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE（最小化时恢复）
        user32.SetForegroundWindow(hwnd)
    ctypes.windll.user32.MessageBoxW(
        None,
        f"视频知识库已在运行（端口 {port}）。\n已把正在运行的窗口调到前台，本窗口即将退出。",
        "视频知识库", 0x40,  # MB_ICONINFORMATION
    )
    return False


def main() -> None:
    global PORT
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5000)
    # v1.8.6 安装器生命周期：卸载三选「全部删除」二次确认的实数来源
    # （windowed exe 无 stdout——统计写 JSON 文件，Inno 卸载器读文件取数）
    parser.add_argument("--stats-json", type=str, default=None,
                        help="统计库内视频/知识页数量写入指定 JSON 文件后退出（卸载确认用）")
    args = parser.parse_args()

    if args.stats_json:
        import sys as _sys
        from pathlib import Path as _Path

        _sys.path.insert(0, str(_Path(__file__).resolve().parent))
        from app.config import DB_PATH
        from app.services.usage_stats import write_stats_json

        # data_root 一并自报（DB_PATH=DATA_DIR/vkb.db，DATA_DIR=数据根/data）
        write_stats_json(_Path(args.stats_json), DB_PATH, data_root=DB_PATH.parent.parent)
        return

    # 单实例锁（BUG-003）：第二实例在此退出——不碰 DB、不启定时任务、不写 port
    if not _acquire_single_instance():
        return

    PORT = args.port

    _start_flask(PORT)

    import webview

    window = webview.create_window(
        "视频收藏夹知识库管理器",
        url=f"http://127.0.0.1:{PORT}",
        width=1280, height=820, min_size=(1024, 680),
        confirm_close=False,  # BUG-005 修（20261126）：True 会弹 pywebview 英文内置框
        # （localization 'global.quitConfirmation'）——自定义中文框因 dialogs 模块不存在
        # 从未生效过；确认改由下方 on_closing 用原生 MessageBoxW 实现
        text_select=True,
        # BUG-16 修（20261129）：WebView2 渲染器就绪前窗口默认纯白（偶发白屏，最小化恢复
        # 才消失）。补 background_color=前端页面底色（tokens.css --vkb-bg-page），就绪前后
        # 视觉一致不再刺眼。延迟显示（hidden=True+shown 事件 show）评估后不采用：
        # 事件异常时窗口永不出现，风险大于收益。
        background_color="#F1F4F9",
    )

    def on_closing():
        """关闭确认（BUG-005 修 20261126）：是=退出；否=最小化到托盘继续后台。

        根因：pywebview 6.2.1 无 webview.dialogs 模块（dialogs.py 不存在）——
        原 wv.dialogs.confirm 永远 AttributeError 被 except 吞掉 = 中文框从未弹过，
        用户看到的一直是 confirm_close=True 的英文内置框，且「最小化到托盘」选项
        从未存在（原降级 return True = 无确认直接关）。
        """
        import ctypes

        ans = ctypes.windll.user32.MessageBoxW(
            None,
            "退出视频知识库？\n\n点「否」＝ 最小化到托盘，继续后台运行（双击托盘图标可恢复）。",
            "退出确认",
            0x04,  # MB_YESNO | MB_ICONQUESTION（系统本地化按钮=是/否）
        )
        if ans == 6:  # IDYES → 退出
            return True
        # IDNO → 最小化到托盘（阻止关闭；托盘 on_show 恢复）
        try:
            window.hide()
        except Exception:
            pass
        return False

    window.events.closing += on_closing

    try:
        # v1.8.5：托盘图标换鲸鱼娘品牌资产（DESIGN.md §19）——frozen 走 _MEIPASS/brand/，
        # dev 走 frontend/src/assets/brand/；都不可用时回退 PIL 占位图（托盘失败不影响窗口）
        import sys

        img = None
        import os

        brand_png = os.path.join(os.path.dirname(__file__), "..", "frontend", "src", "assets", "brand", "app-icon-64.png")
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", "")
            if meipass:
                brand_png = os.path.join(meipass, "brand", "app-icon-64.png")
        if os.path.isfile(brand_png):
            from PIL import Image as _PILImage

            img = _PILImage.open(brand_png)
        if img is None:
            from PIL import Image, ImageDraw

            img = Image.new("RGB", (64, 64), (64, 128, 255))
            d = ImageDraw.Draw(img)
            d.rectangle([12, 12, 52, 52], fill=(255, 255, 255))
        _tray(webview, img)
    except Exception:
        pass  # 托盘失败不影响窗口

    webview.start()  # 阻塞主循环（GUI）


if __name__ == "__main__":
    main()
