# -*- coding: utf-8 -*-
"""
视频文件存储服务（v9：三平台独立目录 + 下载策略支撑）

目录约定（需求确认）：应用根 = backend/（config.BASE_DIR），
视频文件默认放 {BASE_DIR}/video/{platform}/，「视频身份证/字幕/元数据」
仍在 data/（本次不改），互不混杂。

职责：
- platform_dir(platform)：解析某平台的视频落盘目录（设置可自定义，即时生效）
- validate_platform_dirs(updates)：保存前校验（非空/不与 data 重合/三平台不重复/可创建）
- cleanup_orphan_asr_temps()：启动时清理模式一残留的系统临时目录（进程被杀的孤儿）
- migrate_legacy_videos()：把 v8 旧位置（data/videos、data/library）的历史视频
  一次性迁移到新平台目录（只移动、同名去重不覆盖、逐文件校验）
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# 应用根（= config.BASE_DIR，动态读避免 import 期绑定——conftest 会 patch 路径）
VIDEO_DIRNAME = "video"  # 默认视频根：{BASE_DIR}/video/
PLATFORMS = ("douyin", "bilibili", "youtube")
PLATFORM_DIR_KEYS = {p: f"video_dir_{p}" for p in PLATFORMS}
POLICY_KEY = "video_download_policy"
POLICY_VALUES = ("extract_only", "temp", "keep")
# 默认「仅提取不保存」：官方字幕直取，必须 ASR 时临时下载转写完即删——
# 新客户无感知零磁盘占用；想长期保留的在设置里切 keep
POLICY_DEFAULT = "extract_only"

# 模式一 ASR 临时目录前缀（系统 %TEMP% 下；启动清理按此前缀+超龄识别孤儿）
ASR_TEMP_PREFIX = "vkb_asr_"
# 全部项目临时目录前缀（启动孤儿清理统一扫这些——进程被杀的残留）
TEMP_PREFIXES = ("vkb_asr_", "vkb_browser_", "vkb_restore_in_", "ytsub_")


def _cfg():
    """动态取 config 模块（BASE_DIR/DATA_DIR 可能被测试 patch）。"""
    from app import config as cfg

    return cfg


def _settings_get(key: str, default: str = "") -> str:
    from app.services import settings_service

    return settings_service.get(key, default)


def video_root_default() -> Path:
    """默认视频根：{应用根}/video/（应用根=backend/）。"""
    return _cfg().BASE_DIR / VIDEO_DIRNAME


def platform_dir(platform: str, folder: str = "") -> Path:
    """某平台的视频落盘目录。

    - 路径优先级：设置 video_dir_{platform} > 默认 {BASE_DIR}/video/{platform}
    - douyin 在平台目录下再按用户输入的分类名建子目录；B站/YouTube 平级
    - 目录不存在自动创建；创建失败回退默认（读侧兜底，保存侧已校验）
    """
    # P1 修（20261118）：folder 为用户输入（imports 采集分类名）——路径穿越防护。
    # 统一斜杠后剔除 . / .. 空段并剥 Windows 非法文件名字符——folder 只能是
    # root 下的纯相对子路径（folder_service.validate_folder_name 同语义子集）。
    if folder:
        folder = "/".join(
            seg for seg in (
                seg.translate({ord(c): None for c in ':*?"<>|'})
                for seg in str(folder).replace("\\", "/").split("/")
            )
            if seg and seg not in (".", ".."))
    custom = ""
    try:
        custom = (_settings_get(PLATFORM_DIR_KEYS.get(platform, ""), "") or "").strip()
    except Exception as exc:  # 无 app context（脚本场景）按默认走
        logger.info("读取 %s 失败（按默认目录）：%s", PLATFORM_DIR_KEYS.get(platform), exc)

    if custom:
        try:
            root = Path(custom).expanduser().resolve()
            _ensure_writable(root)
            d = root / folder if (platform == "douyin" and folder) else root
        except OSError as exc:
            default_root = video_root_default() / platform
            logger.warning("平台视频目录不可用（回退默认 %s）：%s：%s", default_root, custom, exc)
            _ensure_writable(default_root)
            d = default_root / folder if (platform == "douyin" and folder) else default_root
    else:
        root = video_root_default() / platform
        _ensure_writable(root)
        d = root / folder if (platform == "douyin" and folder) else root

    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_default_dirs() -> None:
    """首次启动确保 {BASE_DIR}/video/{douyin,bilibili,youtube} 三个空目录存在。"""
    for p in PLATFORMS:
        try:
            (video_root_default() / p).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("默认视频目录创建失败 %s：%s", p, exc)


def _ensure_writable(d: Path) -> None:
    """目录可写探测：不存在则创建，创建/写入失败抛 OSError。"""
    d.mkdir(parents=True, exist_ok=True)
    probe = d / ".vkb_write_probe"
    probe.touch()
    probe.unlink()


def validate_platform_dir(platform: str, value: str) -> str | None:
    """校验单平台路径值。返回错误信息；None=通过。

    规则（需求四）：空值合法（=恢复默认）；resolve 后不得与 data 目录及其
    子目录重合；目录不存在自动创建，创建失败给明确提示。
    （三平台互不重复由 validate_platform_dirs 统一校验。）
    """
    v = (value or "").strip()
    if not v:
        return None  # 空=恢复默认
    cfg = _cfg()
    try:
        p = Path(v).expanduser().resolve()
        data_root = Path(cfg.DATA_DIR).resolve()
        if p == data_root or data_root in p.parents:
            return f"{platform} 的视频目录不能与数据目录（{data_root}）及其子目录重合"
        _ensure_writable(p)
    except OSError as exc:
        return f"{platform} 的视频目录不可用（无法创建或无写入权限）：{exc}"
    return None


def validate_platform_dirs(updates: dict) -> str | None:
    """批量校验设置更新中的平台视频目录（含三平台互不重复）。

    参数：updates — settings_service.save 收到的更新字典
    返回：错误信息；None=通过
    """
    touched = {p: str(updates.get(key, "")).strip()
               for p, key in PLATFORM_DIR_KEYS.items() if key in updates}
    # 混入未更新的键的当前值，保证"三平台互不重复"按最终生效值比较
    for p, key in PLATFORM_DIR_KEYS.items():
        if p not in touched:
            try:
                touched[p] = (_settings_get(key, "") or "").strip()
            except Exception:
                touched[p] = ""
    resolved = {}
    for p, v in touched.items():
        err = validate_platform_dir(p, v)
        if err:
            return err
        if v:
            resolved[p] = str(Path(v).expanduser().resolve()).lower()
    if len(set(resolved.values())) != len(resolved):
        dup = [p for p, v in resolved.items() if list(resolved.values()).count(v) > 1]
        return f"三个平台的视频目录不能相同（重复：{'、'.join(dup)}）"
    return None


def make_asr_temp_dir() -> Path:
    """创建模式一 ASR 临时目录（0.1：放 video/_temp/ 下，替代系统 %TEMP%）。

    命名 {temp_root}/vkb_asr_{时间戳}_{序号}；进程被杀的孤儿由
    cleanup_orphan_asr_temps 启动兜底。
    """
    from app.services.storage_service import temp_root

    root = temp_root()
    root.mkdir(parents=True, exist_ok=True)
    d = root / f"{ASR_TEMP_PREFIX}{int(time.time() * 1000)}_{os.getpid()}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_orphan_asr_temps(max_age_hours: float = 6.0) -> int:
    """清理项目遗留的临时目录（进程被杀没走 finally 的孤儿）。

    扫两处（0.1 迁移）：
    - 新位置 {temp_root}/（video/_temp/ 或自定义）
    - 旧位置 {系统 %TEMP%}/（v13 及更早的孤儿，直接清）
    覆盖全部项目临时前缀：vkb_asr_*（转写现场）/ vkb_browser_*（浏览器 profile）/
    vkb_restore_in_*（备份暂存）/ ytsub_*（YouTube 字幕暂存）。
    只删超过 max_age_hours 未修改的，避免误删正在运行实例的现场。
    返回清理的目录数。
    """
    removed = 0
    now = time.time()
    try:
        from app.services.storage_service import temp_root

        roots = [temp_root(), Path(tempfile.gettempdir())]
    except Exception:
        roots = [Path(tempfile.gettempdir())]
    for r in roots:
        candidates: list[Path] = []
        for prefix in TEMP_PREFIXES:  # 全部项目临时前缀（不只 ASR）
            try:
                candidates.extend(r.glob(f"{prefix}*"))
            except OSError:
                continue
        for d in candidates:
            try:
                if not d.is_dir():
                    continue
                if now - d.stat().st_mtime < max_age_hours * 3600:
                    continue
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
            except OSError:
                continue
    if removed:
        logger.info("已清理孤儿临时目录 %s 个", removed)
    return removed


# ---- 历史视频迁移（v8 → v9）----


def _guess_platform(filename: str) -> str | None:
    """按文件名特征识别平台：纯数字开头=抖音；BV开头=B站；其余尝试 YouTube 11 位 ID。"""
    stem = Path(filename).stem
    if re.match(r"^\d{15,20}_", stem) or re.match(r"^\d{15,20}$", stem):
        return "douyin"
    if stem.startswith("BV"):
        return "bilibili"
    if re.match(r"^(bilibili|douyin|youtube)_", stem):
        return stem.split("_", 1)[0]
    if re.fullmatch(r"[0-9A-Za-z_-]{11}(_.*)?", stem):
        return "youtube"
    return None


def dedup_dest(d: Path, filename: str) -> Path:
    """同名不覆盖：目标已存在时自动追加 _2/_3…（需求三-4）。"""
    dest = d / filename
    stem, suffix = dest.stem, dest.suffix
    n = 2
    while dest.exists():
        dest = d / f"{stem}_{n}{suffix}"
        n += 1
    return dest


def video_root() -> Path:
    """视频根目录（= 默认 {BASE_DIR}/video/）。"""
    return video_root_default()


def iter_existing_videos(platform: str, vid: str, *, nonempty: bool = True) -> list[Path]:
    """按（平台+视频 ID）列出全部视频文件（0.6c 复用 / 0.6d 播放 / 删除联动共用）。

    扫描范围：该平台生效目录（含设置自定义路径与 douyin 分类子目录）+ 默认视频根
    （v8/v9 遗留位置）。兼容新旧命名：`{platform}_{vid}_{标题}*.mp4`（v9 规范）与
    `{vid}_{标题}*.mp4`（v8 遗留），含 dedup 去重后缀 `_2/_3`。
    白名单：视频容器格式（防 exe/py 等误入删除联动）且 resolve 后必须落在扫描根内。
    20261127 修：原只收 .mp4——YouTube 下载产出 .webm 永不命中，重转写每次重新
    下载 98 分钟（实测 4 个 temp 残留 1.4GB）、播放复用同样失效。
    """
    _VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".flv", ".m4v", ".ts", ".avi")
    patterns = [f"{platform}_{vid}_*", f"{vid}_*"]
    roots: list[Path] = []
    try:
        roots.append(platform_dir(platform))  # 设置自定义/默认平台目录（递归分类子目录）
    except Exception as exc:  # 无 app context 等场景按默认根走
        logger.info("解析 %s 平台目录失败（按默认根查找）：%s", platform, exc)
    roots.append(video_root_default())  # 兜底：v8 旧命名可能直接落在根下
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        try:
            key = root.resolve()
            if key in seen:
                continue
            seen.add(key)
        except OSError:
            continue
        for pat in patterns:
            for f in sorted(root.rglob(pat)):
                try:
                    if not f.is_file() or f.suffix.lower() not in _VIDEO_EXTS:
                        continue
                    if nonempty and f.stat().st_size <= 0:
                        continue
                    # 防越权：必须落在扫描根内
                    f.resolve().relative_to(root.resolve())
                except (OSError, ValueError):
                    continue
                if f not in found:
                    found.append(f)
    return found


def find_existing_video(platform: str, vid: str) -> Path | None:
    """按（平台+视频 ID）查找已存在的视频文件；返回首个非空 .mp4，找不到 None。"""
    files = iter_existing_videos(platform, vid)
    return files[0] if files else None


def delete_local_videos(platform: str, vid: str) -> list[str]:
    """删除某视频的全部本地文件（身份证删除联动，防孤儿 MP4 堆积）。

    只删 iter_existing_videos 白名单命中的 .mp4；返回已删除路径（供审计/日志）。
    删除失败不抛异常（文件被播放器占用等场景由用户重试，业务删除不阻断）。
    """
    removed: list[str] = []
    for f in iter_existing_videos(platform, vid, nonempty=False):
        try:
            f.unlink()
            removed.append(str(f))
        except OSError as exc:
            logger.warning("本地视频删除失败 %s：%s", f, exc)
    if removed:
        logger.info("已清理视频 %s:%s 的本地文件 %s 个", platform, vid, len(removed))
    return removed


def _dedup_dest(d: Path, filename: str) -> Path:
    """同名不覆盖：目标存在时自动追加 _2/_3…。"""
    return dedup_dest(d, filename)


def migrate_legacy_videos() -> dict:
    """把 v8 旧位置的历史视频迁移到 v9 平台目录。

    扫描范围：{DATA_DIR}/videos/**（v8 旧默认根）与 {DATA_DIR}/library/**（v8 抖音分类落盘）。
    行为：只移动不删除原目录；同名去重不覆盖；识别不了平台的文件跳过并在报告中说明。
    返回：{"moved": [{from,to}], "skipped": [{file, reason}], "scanned": n}
    """
    cfg = _cfg()
    scan_roots = [Path(cfg.DATA_DIR) / "videos", Path(cfg.DATA_DIR) / "library"]
    report = {"moved": [], "skipped": [], "scanned": 0}
    for root in scan_roots:
        if not root.is_dir():
            continue
        for src in sorted(root.rglob("*.mp4")):
            report["scanned"] += 1
            platform = _guess_platform(src.name)
            if not platform:
                report["skipped"].append({"file": str(src), "reason": "无法识别所属平台"})
                continue
            try:
                dest_dir = platform_dir(platform)
                dest = _dedup_dest(dest_dir, src.name)
                shutil.move(str(src), str(dest))
                report["moved"].append({"from": str(src), "to": str(dest)})
            except OSError as exc:
                report["skipped"].append({"file": str(src), "reason": f"移动失败：{exc}"})
    # 迁移后顺手清空的空目录（只删空壳，不动任何残留文件）
    for root in scan_roots:
        if root.is_dir():
            for d in sorted(root.rglob("*"), reverse=True):
                if d.is_dir():
                    try:
                        d.rmdir()
                    except OSError:
                        pass
    logger.info("历史视频迁移完成：扫描 %s、移动 %s、跳过 %s",
                report["scanned"], len(report["moved"]), len(report["skipped"]))
    return report
