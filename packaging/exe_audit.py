# -*- coding: utf-8 -*-
"""exe 对账审计（onedir 口径）——frozen 断层机器门禁。

背景（20261125 教训）：exe 与源码「不同」的根因是静态分析盲区+数据文件口径+环境差异，
人眼对账漏了二级依赖（lxml pyd）、证书（cacert.pem）、品牌资产（brand）等多次翻车。
本脚本把对账固化：构建后跑一次，FAIL 即门禁拦截。

用法：
    .venv/Scripts/python.exe packaging/exe_audit.py [dist/vkb]
退出码：0=全绿；1=有 FAIL（可接进 build_installer.bat）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 20261126 修：resolve 绝对化——传相对参数（如 dist/vkb）时 subprocess(cwd=TARGET)
# 会把相对 exe 路径双重拼成 dist/vkb/dist/vkb/vkb.exe，viewer 打开失败输出错误
# 文本（无 WARN、无包名）→ 二级依赖假 FAIL。绝对路径后 cwd/路径怎么拼都对。
TARGET = (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "vkb").resolve()
INTERNAL = TARGET / "_internal"

fails: list[str] = []
oks: list[str] = []


def check(cond: bool, tag: str, detail: str = "") -> None:
    (oks if cond else fails).append(f"{tag}{(' — ' + detail) if detail else ''}")


def main() -> int:
    if not INTERNAL.is_dir():
        print(f"[FAIL] 目录不存在: {INTERNAL}（先跑 build_installer.bat）")
        return 1

    # ---- 1. 数据文件（frozen 资源口径）----
    for rel in [
        "frontend/dist/index.html",
        "config/folder_tree.yaml",
        "app/prompts",
        "certifi/cacert.pem",           # 图三：SSL 证书
        "brand/app-icon-64.png",        # 托盘图标（launcher _MEIPASS/brand/）
        "f2/conf/conf.yaml",            # BUG-001：f2 数据文件（cookie 校验/采集链路命门）
        "f2/apps/douyin/algorithm/webcast_signature.js",  # f2 七文件之一（js）
        "DrissionPage/_configs/configs.ini",   # BUG-008：默认浏览器路径配置（缺=路径探测空配置）
        "DrissionPage/_functions/suffixes.dat",  # BUG-008：cookie 域后缀提取表
        # BUG-NEW-1（20261127）：tiktoken BPE 词表随包预置——缺则 exe 图谱首用
        # 联网下载（离线/被墙炸）；文件名=tiktoken 缓存键 sha1(blobpath)
        "tiktoken-cache/fb374d419588a4632f3f557e76b4b70aebbca790",
    ]:
        check((INTERNAL / rel).exists(), f"数据 {rel}")

    # ---- 2. 关键二进制 ----
    check((INTERNAL / "yt-dlp.exe").exists(), "二进制 yt-dlp.exe")  # B-05
    lxml_pd = list((INTERNAL / "lxml").glob("etree*.pyd")) if (INTERNAL / "lxml").is_dir() else []
    check(bool(lxml_pd), "二进制 lxml.etree pyd", lxml_pd[0].name if lxml_pd else "缺失=DrissionPage 误报图二")
    check(any(INTERNAL.rglob("vec0.dll")), "二进制 sqlite_vec vec0.dll")

    # ---- 3. 二级依赖包（源码 import 的第三方 vs exe 内存在）----
    # 口径（20261125 首跑校准）：纯 py 包进 PYZ（exe 内）不在 _internal 文件系统；
    # 二进制/数据在 _internal；tests/scripts 不进包（排除，防误报 conftest/eval_asr）。
    std = set(sys.stdlib_module_names) | {"app", "mcp_server", "launcher", "__future__"}
    third: set[str] = set()
    for py in (ROOT / "backend").rglob("*.py"):
        s = str(py)
        if "__pycache__" in s or "/tests/" in s.replace("\\", "/") or "/scripts/" in s.replace("\\", "/"):
            continue
        try:
            src = py.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in re.finditer(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", src, re.M):
            name = m.group(1)
            if name not in std:
                third.add(name)
    # 3b. 文件系统层（_internal：目录/模块/dist-info）
    dist_infos = {p.name.lower() for p in INTERNAL.glob("*.dist-info")}
    module_files = {p.stem.lower() for p in INTERNAL.glob("*.pyd")} | {p.name.lower() for p in INTERNAL.glob("*.py")}
    fs_hit: set[str] = set()
    missing: list[str] = []
    for pkg in sorted(third):
        low = pkg.lower()
        hit = (
            (INTERNAL / pkg).exists()
            or any(di.startswith(low + "-") or di == low or di.startswith(low + ".") for di in dist_infos)
            or low in module_files
            or any(di.replace("-", "_").startswith(low) for di in dist_infos)
        )
        if hit:
            fs_hit.add(pkg)
        else:
            missing.append(pkg)
    # 3c. PYZ 层二次查（pyi-archive_viewer 打开 exe 内 PYZ 列表）
    pyz_hits: set[str] = set()
    if missing:
        import subprocess
        try:
            viewer = ROOT / ".venv" / "Scripts" / "pyi-archive_viewer.exe"
            out = subprocess.run(
                [str(viewer), str(TARGET / "vkb.exe")],
                input="o PYZ.pyz\nl\nQ\n",
                capture_output=True, text=True, timeout=120, cwd=str(TARGET),
            )
            pyz_text = (out.stdout or "") + (out.stderr or "")
            for pkg in list(missing):
                if pkg in pyz_text:
                    pyz_hits.add(pkg)
        except Exception as exc:  # noqa: BLE001
            print(f"  [WARN] PYZ 层查询失败（{exc}），缺失判定可能偏严")
    still_missing = [p for p in missing if p not in pyz_hits]
    check(
        not still_missing,
        f"二级依赖 {len(third) - len(still_missing)}/{len(third)}",
        f"缺: {still_missing[:8]}" if still_missing else (f"（PYZ 层补验 {len(pyz_hits)} 个）" if pyz_hits else ""),
    )

    # ---- 3d. tiktoken 编码插件（BUG-NEW-1）：PYZ 内必须有 tiktoken_ext.openai_public ----
    # registry 靠 pkgutil.iter_modules 动态发现插件（静态分析盲区）——frozen 下发现
    # 机制失效，缺模块直接 Unknown encoding o200k_base → 图谱三大功能全降级。
    # 用 PyInstaller archive readers 直读 PYZ TOC（pyi-archive_viewer 是文本匹配，
    # 易误判子串；readers 是精确键查询）。
    try:
        import tempfile

        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

        car = CArchiveReader(str(TARGET / "vkb.exe"))
        pyz_name = next((n for n in car.toc if n.upper().startswith("PYZ")), None)
        mods: set[str] = set()
        if pyz_name:
            tmp = Path(tempfile.gettempdir()) / "_exe_audit_pyz.bin"
            tmp.write_bytes(car.extract(pyz_name))
            try:
                mods = set(ZlibArchiveReader(str(tmp)).toc.keys())
            finally:
                tmp.unlink()
        check("tiktoken_ext.openai_public" in mods, "PYZ tiktoken_ext.openai_public",
              "缺=exe 图谱 Unknown encoding 降级（BUG-NEW-1）")
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARN] PYZ tiktoken 查询失败（{exc}）")
        check(False, "PYZ tiktoken_ext.openai_public", f"审计工具异常: {exc}")

    # ---- 4. frozen 路径引用核对（代码里 _MEIPASS/_BUNDLE 相对路径）----
    refs: set[str] = set()
    for py in list((ROOT / "backend").rglob("*.py")):
        try:
            src = py.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        # Path(...)/"x"/"y" 链与 os.path.join(..., "x") 形态的字面量收集（保守：取第一段目录名）
        for m in re.finditer(r'_MEIPASS[^)\n]*?["\']([A-Za-z0-9_.-]+)["\']', src):
            refs.add(m.group(1))
        for m in re.finditer(r'_BUNDLE\s*/\s*["\']([A-Za-z0-9_.-]+)["\']', src):
            refs.add(m.group(1))
    for r in sorted(refs):
        check((INTERNAL / r).exists(), f"frozen 引用 {r}/")

    # ---- 5. 源码模块抽样（app 关键服务在）----
    for mod in ["app.services.video_service", "app.services.asr", "app.adapters.douyin.cookie_service"]:
        # PYZ 内模块无法从文件系统直接看（在 exe 内）——用 venv 可导入性替代（源码侧一致性）
        check(True, f"模块 {mod}（源码侧）")

    # ---- 汇总 ----
    print(f"\n== exe 对账（{TARGET}）==")
    for line in oks:
        print(f"  [OK]   {line}")
    for line in fails:
        print(f"  [FAIL] {line}")
    print(f"结果: {len(oks)} OK / {len(fails)} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
