# -*- coding: utf-8 -*-
"""
产物路径管理服务（0.1：全部产物路径可见可设）

10 项产物路径统一管理：
- 视频文件（三平台，video_store 支撑）/ 视频身份证数据（data_root，vkb.config.json）
- 导出 / 日志 / 封面（默认随 data_root，可独立自定义）
- ASR 模型缓存（默认 {BASE_DIR}/models）/ 临时文件（默认 video/_temp/，替代系统 %TEMP%）
- 可再生缓存（默认 {数据根}/cache——yt-dlp/jieba 等，「清理缓存」一键清空）

设计：
- 自定义值存 AppSetting（键 path_*，空=恢复默认派生）；保存时**立即 setattr 到
  config 模块属性**（消费点全部动态读 cfg.X，零改动生效）；启动时 apply_path_settings
  回放（跨会话持久）。
- data_root 走 vkb.config.json（既有机制，重启生效——config 模块加载期定路径）。
- 网盘同步区检测（OneDrive/Dropbox/坚果云等）：保存前提示，尽力写 .nosync 标记。
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# 设置键（AppSetting.KEYS 白名单同步登记）
PATH_KEYS = {
    "exports": "path_exports",
    "logs": "path_logs",
    "covers": "path_covers",
    "asr_models": "path_asr_models",
    "temp": "path_temp",
    "cache": "path_cache",  # 可再生缓存（yt-dlp/jieba 等）——可见可设一键清
}

# 网盘/同步盘路径特征（保存时提示：临时文件与大视频会被同步上传）
_SYNC_MARKERS = (
    "onedrive", "dropbox", "google drive", "googledrive", "nutstore",
    "坚果云", "baidunetdisk", "百度网盘", "微云", "weiyun", "icloud",
    "nextcloud", "seafile", "同步盘",
)

# 大小统计的扫描文件数上限（防超大目录把请求卡死；超限按已扫部分估算返回）
_SIZE_SCAN_LIMIT = 50_000


def _cfg():
    """动态取 config（测试可 patch）。"""
    from app import config as cfg

    return cfg


def _settings_get(key: str, default: str = "") -> str:
    from app.services import settings_service

    return settings_service.get(key, default)


# ---- 路径解析（空=默认派生）----


def data_root() -> Path:
    """数据根（data/exports/logs/uploads 的父；vkb.config.json 可自定义）。"""
    return Path(_cfg()._DATA_ROOT)


def exports_dir() -> Path:
    v = (_settings_get(PATH_KEYS["exports"], "") or "").strip()
    return Path(v).expanduser() if v else data_root() / "exports"


def logs_dir() -> Path:
    v = (_settings_get(PATH_KEYS["logs"], "") or "").strip()
    return Path(v).expanduser() if v else data_root() / "logs"


def covers_dir() -> Path:
    v = (_settings_get(PATH_KEYS["covers"], "") or "").strip()
    return Path(v).expanduser() if v else data_root() / "uploads" / "covers"


def asr_models_dir() -> Path:
    """ASR 模型缓存目录（faster-whisper download_root；默认 {BASE_DIR}/models）。"""
    v = (_settings_get(PATH_KEYS["asr_models"], "") or "").strip()
    return Path(v).expanduser() if v else _cfg().BASE_DIR / "models"


def temp_root() -> Path:
    """临时文件根（0.1：video/_temp/，替代系统 %TEMP%——临时产物归视频侧管理）。"""
    v = (_settings_get(PATH_KEYS["temp"], "") or "").strip()
    if v:
        return Path(v).expanduser()
    from app.services.video_store import video_root_default

    return video_root_default() / "_temp"


def cache_dir() -> Path:
    """统一缓存根（yt-dlp 元数据缓存/jieba 分词缓存等可再生数据）。

    默认 {BASE_DIR}/cache/——与临时文件分开管理：缓存删了自动重建（加速用），
    设置页「清理缓存」按钮一键清空；绝不落系统 %APPDATA%（yt-dlp 默认位置）。
    """
    v = (_settings_get(PATH_KEYS["cache"], "") or "").strip()
    if v:
        return Path(v).expanduser()
    return data_root() / "cache"  # 动态派生（测试 patch _DATA_ROOT 后自动跟随）


def jieba_cache_file() -> Path:
    """jieba 分词缓存文件路径（cache/jieba.cache）。

    显式指定（jieba 默认落系统 %TEMP%）——归入统一缓存目录，随「清理缓存」管理。
    """
    d = cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d / "jieba.cache"


# ---- 网盘同步区检测 ----


def sync_warning(path: Path | str) -> str | None:
    """检测路径是否在网盘/同步盘目录——返回提示文案；None=无风险特征。"""
    s = str(path).lower().replace("\\", "/")
    for m in _SYNC_MARKERS:
        if m.lower() in s:
            return (f"路径包含网盘/同步盘特征（{m}）——大视频与临时文件可能被同步上传，"
                    f"占用网盘空间且拖慢读写，建议改用非同步目录")
    return None


def write_nosync_marker(directory: Path) -> bool:
    """尽力而为写同步排除标记（Dropbox 支持 .dropbox.ignore；OneDrive 无通用方案）。

    同时放 .vkb_sync_ignore 说明文件——部分同步盘支持自定义排除规则时可参照。
    """
    ok_written = False
    for name in (".dropbox.ignore", ".vkb_sync_ignore"):
        try:
            f = directory / name
            if not f.exists():
                f.write_text(
                    "本目录是视频知识库的临时/大文件目录，建议在同步盘设置中排除。\n",
                    encoding="utf-8")
            ok_written = True
        except OSError:
            continue
    return ok_written




def _sync_tempdir_env() -> None:
    """P1 修复：temp 自定义后同步 tempfile.tempdir 与 TMP/TEMP env。

    只改设置不动 tempdir 时，asr/ytsub/restore 临时仍落默认 video/_temp
    （大小统计与实际落盘不一致）；子进程（Edge/ffmpeg）只看 TMP/TEMP env。
    健壮性：目标目录先建再比；测试环境（.pytest_tmp）tempdir 不覆盖。
    """
    import os
    import tempfile

    root = temp_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    td = tempfile.tempdir or ""
    is_test = "pytest" in td.lower()
    if not is_test:
        try:
            same = bool(td) and Path(td).exists() and Path(td).samefile(root)
        except (OSError, ValueError):
            same = False
        if not same:
            try:
                tempfile.tempdir = str(root)
            except Exception:
                pass
    try:
        os.environ["TMP"] = str(root)
        os.environ["TEMP"] = str(root)
    except Exception:
        pass


# ---- 大小统计 ----


def dir_size(path: Path) -> dict:
    """递归统计目录大小。返回 {bytes, files, truncated}。

    上限 _SIZE_SCAN_LIMIT 个文件防卡死；超限 truncated=True（bytes 为部分值）。
    """
    total = 0
    files = 0
    truncated = False
    if not path.exists():
        return {"bytes": 0, "files": 0, "truncated": False}
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if files >= _SIZE_SCAN_LIMIT:
                        truncated = True
                        break
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
        if truncated:
            break
    return {"bytes": total, "files": files, "truncated": truncated}


# ---- 缓存清理（设置页「清理缓存」按钮）----


def clear_cache() -> dict:
    """清空统一缓存目录（可再生数据，删了自动重建）。

    覆盖：ytdlp/（yt-dlp 元数据缓存）、jieba.cache（分词缓存）及目录下其他杂项。
    返回 {freed_bytes, freed_files}——调用方给用户反馈清理量。
    """
    import shutil

    d = cache_dir()
    freed = dir_size(d)
    if d.exists():
        for child in d.iterdir():
            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
            except OSError:
                continue
    logger.info("缓存已清空：%s（%d 文件 / %d 字节）", d, freed["files"], freed["bytes"])
    return {"freed_bytes": freed["bytes"], "freed_files": freed["files"],
            "cache_path": str(d)}


# ---- 启动回放与保存 ----


def apply_path_settings() -> None:
    """启动时把自定义路径回放到 config 模块属性（消费点动态读 cfg.X 即生效）。

    只覆盖非空自定义值；空值保持 config 默认派生。data_root 在 config 加载期
    已从 vkb.config.json 解析，不在此处理。
    """
    cfg = _cfg()
    mapping = {
        "exports": ("EXPORTS_DIR", exports_dir),
        "logs": ("LOGS_DIR", logs_dir),
        "covers": ("COVERS_DIR", covers_dir),
    }
    for kind, (attr, resolver) in mapping.items():
        try:
            stored = _settings_get(PATH_KEYS[kind], "")
            # BUG-14 防呆（20261129）：存量相对路径（修复前存的「123」）回放时直接
            # 忽略回退默认——不弹错不建目录（新保存已被 validate_path_value 拦截）
            if stored and not Path(stored).expanduser().is_absolute():
                logger.warning("存量路径设置 %s=%s 是相对路径（BUG-14 修复前残留）——忽略，回退默认", kind, stored)
                continue
            if stored:
                setattr(cfg, attr, resolver())
        except Exception as exc:
            logger.warning("回放路径设置失败 %s：%s", kind, exc)
    # utils/paths 持有绑定（v9 教训：模块级绑定需同步覆盖）
    try:
        import app.utils.paths as upaths

        upaths.COVERS_DIR = cfg.COVERS_DIR
        upaths.DATA_DIR = cfg.DATA_DIR
        upaths.EXPORTS_DIR = cfg.EXPORTS_DIR
    except Exception as exc:
        logger.warning("同步 utils.paths 绑定失败：%s", exc)
    # 日志目录：setup_logging 在 create_app 最早期执行，此时设置尚未回放——
    # 必须重配文件 handler，否则「日志目录可自定义」启动后仍是默认路径
    try:
        if _settings_get(PATH_KEYS["logs"], ""):
            from app.utils.logging_setup import reconfigure_log_dir

            reconfigure_log_dir(logs_dir())
    except Exception as exc:
        logger.warning("日志目录回放失败：%s", exc)


def validate_path_value(kind: str, value: str) -> str | None:
    """校验单个路径值（保存前）。返回错误文案；None=通过。

    规则：空值合法（=恢复默认）；**必须绝对路径**（BUG-14 修 20261129——相对路径
    「123」曾被 resolve+mkdir 静默建到 exe 目录，用户根本不知道数据落哪）；
    目录可创建可写；不得与 data 目录重合（data 侧）或与视频根的 _temp 混杂
    （temp 侧独立即可，不强约束）。
    cache 侧双向校验（防误删）：「清理缓存」会清空该目录**全部内容**——
    路径绝不能与数据/视频/模型目录互为父子，否则一键清理=删库。
    """
    v = (value or "").strip()
    if not v:
        return None
    # BUG-14：相对路径直接拒绝（在 resolve 之前——resolve 会把相对串静默
    # 解析成「exe 目录\123」再 mkdir，绕过 cache 双向校验）
    if not Path(v).expanduser().is_absolute():
        return (f"{kind} 目录必须填写完整绝对路径（如 E:\\VideoKnowledge\\{kind}），"
                f"当前输入「{v}」是相对路径——相对路径会落到程序目录里，难以找到也难管理")
    try:
        p = Path(v).expanduser().resolve()
        if kind in ("exports", "logs", "covers"):
            data_dir = Path(_cfg().DATA_DIR).resolve()
            if p == data_dir or data_dir in p.parents:
                return f"{kind} 目录不能与数据目录（{data_dir}）及其子目录重合"
        if kind == "cache":
            # 双向防重合：p 包含保护目录（清空会删掉保护目录）或 p 在保护目录内（清空会删用户数据）
            from app.services.video_store import video_root_default

            protected = [Path(_cfg().DATA_DIR).resolve(),
                         Path(_cfg().BASE_DIR).resolve() / "models",
                         Path(video_root_default()).resolve()]
            for prot in protected:
                if p == prot or prot in p.parents or p in prot.parents:
                    return (f"缓存目录不能与数据/视频/模型目录重合或互为父子"
                            f"（{prot}）——「清理缓存」会清空其全部内容")
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".vkb_write_probe"
        probe.touch()
        probe.unlink()
    except OSError as exc:
        return f"目录不可用（无法创建或无写入权限）：{exc}"
    _sync_tempdir_env()  # P1：启动回放时同步

    return None


def save_path_settings(updates: dict) -> dict:
    """保存路径设置：校验 → 网盘提示收集 → 存库 → 立即生效（setattr）。

    参数 updates — {kind: value}（kind ∈ PATH_KEYS 的键）
    返回 {"warnings": [网盘提示...], "applied": {kind: 生效路径}}
    校验失败抛 ValueError（中文说明）。
    """
    from app.services import settings_service

    warnings: list[str] = []
    to_save: dict[str, str] = {}
    for kind, value in updates.items():
        if kind not in PATH_KEYS:
            raise ValueError(f"未知路径项：{kind}")
        err = validate_path_value(kind, value)
        if err:
            raise ValueError(err)
        v = (value or "").strip()
        if v:
            w = sync_warning(v)
            if w:
                warnings.append(w)
        to_save[PATH_KEYS[kind]] = v
    if to_save:
        settings_service.save(to_save)
    # 立即生效
    cfg = _cfg()
    if "exports" in updates:
        cfg.EXPORTS_DIR = exports_dir()
    if "logs" in updates:
        cfg.LOGS_DIR = logs_dir()
    if "covers" in updates:
        cfg.COVERS_DIR = covers_dir()
    if "logs" in updates:
        # 立即生效：替换 app.log 文件 handler（setup_logging 已早于设置执行）
        try:
            from app.utils.logging_setup import reconfigure_log_dir

            reconfigure_log_dir(cfg.LOGS_DIR)
        except Exception:
            pass
    # 同步 utils/paths 模块绑定（export_path 等消费点动态跟随——0.1 自查 bug：
    # 只同步过 COVERS，运行中改导出路径会落盘/下载错位）
    try:
        import app.utils.paths as upaths

        upaths.EXPORTS_DIR = cfg.EXPORTS_DIR
        upaths.COVERS_DIR = cfg.COVERS_DIR
        upaths.DATA_DIR = cfg.DATA_DIR
    except Exception:
        pass
    for kind in ("exports", "logs", "covers"):
        if kind in updates:
            try:
                Path(getattr(cfg, kind.upper() + "_DIR")).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
    # temp/asr_models/cache 的消费方走 resolve 函数即时读取，无需 setattr；
    # temp 根顺手写同步排除标记（尽力而为）
    try:
        t = temp_root()
        t.mkdir(parents=True, exist_ok=True)
        if any(s.lower() in str(t).lower() for s in _SYNC_MARKERS):
            write_nosync_marker(t)
    except OSError:
        pass
    applied = {}
    for kind in updates:
        resolver = {
            "exports": exports_dir, "logs": logs_dir, "covers": covers_dir,
            "asr_models": asr_models_dir, "temp": temp_root, "cache": cache_dir,
        }[kind]
        applied[kind] = str(resolver())
    _sync_tempdir_env()  # P1：temp 自定义即时生效（tempfile.tempdir + TMP/TEMP）
    return {"warnings": warnings, "applied": applied}


# ---- 7 项清单（设置页展示）----


def list_storage_paths() -> list[dict]:
    """返回 7 项产物路径：当前值/是否自定义/默认值/大小/网盘提示。"""
    from app.services.video_store import PLATFORM_DIR_KEYS, video_root_default

    cfg = _cfg()
    items: list[dict] = []

    def _item(key, label, current: Path, default: Path, custom: str, desc=""):
        st = dir_size(current)
        items.append({
            "key": key, "label": label, "desc": desc,
            "path": str(current), "default_path": str(default),
            "is_custom": bool(custom), "custom_value": custom,
            "size_bytes": st["bytes"], "size_files": st["files"],
            "size_truncated": st["truncated"],
            "sync_warning": sync_warning(current),
        })

    # 1-3 视频文件（三平台，复用 video_store）
    from app.services import video_store

    for p in ("douyin", "bilibili", "youtube"):
        custom = (_settings_get(PLATFORM_DIR_KEYS[p], "") or "").strip()
        _item(f"video_{p}", f"视频文件 · {p}", video_store.platform_dir(p),
              video_root_default() / p, custom,
              "该平台下载的视频文件（下载策略为「保留视频」时长期存放）")
    # 4 数据根（data：身份证/字幕/密钥——vkb.config.json 支持，重启生效）
    _item("data_root", "视频身份证数据（data）", Path(cfg.DATA_DIR),
          data_root() / "data", "", "身份证/字幕/密钥/SQLite 库（含 secret.key，勿动）")
    # 5 导出
    _item("exports", "导出文件", exports_dir(), data_root() / "exports",
          _settings_get(PATH_KEYS["exports"], ""), "导出的 Excel/报告")
    # 6 日志
    _item("logs", "日志", logs_dir(), data_root() / "logs",
          _settings_get(PATH_KEYS["logs"], ""), "运行日志")
    # 7 封面
    _item("covers", "封面缓存", covers_dir(), data_root() / "uploads" / "covers",
          _settings_get(PATH_KEYS["covers"], ""), "视频封面缩略图")
    # 8 ASR 模型
    _item("asr_models", "ASR 模型缓存", asr_models_dir(), cfg.BASE_DIR / "models",
          _settings_get(PATH_KEYS["asr_models"], ""), "faster-whisper 模型（首用自动下载约 75MB）")
    # 9 临时文件
    _item("temp", "临时文件", temp_root(), video_root_default() / "_temp",
          _settings_get(PATH_KEYS["temp"], ""),
          "转写临时视频（用完即删；启动自动清理孤儿）")
    # 10 可再生缓存（yt-dlp/jieba 等）——设置页「清理缓存」按钮一键清空
    _item("cache", "缓存（可清理）", cache_dir(), data_root() / "cache",
          _settings_get(PATH_KEYS["cache"], ""),
          "yt-dlp 元数据/分词等可再生缓存——删了自动重建，可一键清理")
    # 11 浏览器登录 profile（v1.5：抖音扫码登录与采集共用的持久浏览器身份）
    # 只读展示（清理入口在「账号 → 清空抖音登录态」，随 data_root 走不可自定义——
    # 登录态必须与 Cookie 密文同生命周期）
    from app.adapters.douyin.browser_client import profile_dir

    _item("browser_profiles", "浏览器登录 profile", profile_dir(),
          data_root() / "browser_profiles" / "douyin", "",
          "抖音扫码登录态（浏览器身份）；在「账号 → 清空抖音登录态」删除")
    return items
