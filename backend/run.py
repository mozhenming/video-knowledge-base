# -*- coding: utf-8 -*-
"""
应用入口

职责：创建应用 → 端口探测（5000 起占用自动顺延）→ 启动 → 自动打开浏览器。
用法：python run.py [--port 5000] [--no-browser]
"""
from __future__ import annotations

import argparse
import logging
import socket
import threading
import webbrowser

logger = logging.getLogger(__name__)


def pick_port(start: int = 5000, limit: int = 21) -> int:
    """探测可用端口：从 start 起逐个 bind 试听，最多尝试 limit 个。

    为什么用 bind 试听而非检查占用：最可靠的可用性判断方式（TIME_WAIT 等状态也考虑）。
    """
    for port in range(start, start + limit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))  # 仅绑定本机回环（不做公网开放，PRD 禁令）
                return port
            except OSError:
                continue
    raise RuntimeError(f"{start}~{start + limit} 端口均被占用，请释放后重试")


def main() -> None:
    """入口：解析参数、选端口、写端口文件、启动服务、开浏览器。"""
    parser = argparse.ArgumentParser(description="视频收藏夹知识库管理器")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    from app import create_app
    from app.utils.paths import data_file

    app = create_app()
    port = pick_port(args.port)
    # 写端口文件：前端/脚本可读取实际端口
    data_file("port").write_text(str(port), encoding="utf-8")
    url = f"http://127.0.0.1:{port}"

    if port != args.port:
        print(f"[提示] 端口 {args.port} 被占用，已自动顺延至 {port}")
    print(f"[启动] 视频收藏夹知识库管理器：{url}")
    print("[提示] 默认账号 admin / admin123（请在设置中修改密码）")

    if not args.no_browser:
        # 延迟 1.2 秒再开浏览器，等服务完成绑定
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    # threaded=True：采集轮询与页面请求并发（单机低并发足够）
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
