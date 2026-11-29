# -*- coding: utf-8 -*-
"""0.8 版本号单一来源：从 backend/app/__init__.py 生成 packaging/version.iss。

build_installer.ps1 调用；stdout 输出纯版本号（供 ps1 设置版本变量）。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_version() -> str:
    init = ROOT / "backend" / "app" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit(f"无法从 {init} 读取 __version__")
    return m.group(1)


def main() -> None:
    version = read_version()
    out = Path(__file__).resolve().parent / "version.iss"
    out.write_text(
        "; 由 packaging/build_installer.ps1 自动生成（版本号唯一来源 backend/app/__init__.py）\n"
        "; 手改无效：下次构建会被覆盖。\n"
        f'#define AppVersion "{version}"\n',
        encoding="utf-8-sig",  # P3 修（20261118）：UTF-8 BOM——ISCC 按 ANSI 读无 BOM 中文注释会乱码
    )
    print(version)


if __name__ == "__main__":
    main()
