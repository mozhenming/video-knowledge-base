# -*- coding: utf-8 -*-
"""
备份/换机导出服务（0.6b）

导出：zip 数据包 = vkb.db 快照 + secret.key（Fernet 密钥，换机后密文可解）
      + video/（可选）+ manifest.json。**不含向量重建承诺**——向量在 DB 内随行，
      导入后统一 rebuild 重建（换机后 embedding 配置可能不同，旧向量不可信）。

导入：浏览器上传 zip → 解到 data/restore_pending/ → 提示重启 →
      启动时 run_pending_restore 覆盖 DB/密钥/视频 → 自动全量重建向量。

⚠ 备份包含加密密钥（secret.key）与 Cookie/API Key 密文——请用户妥善保管 zip。
"""
from __future__ import annotations

import json
import logging
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
RESTORE_DIRNAME = "restore_pending"
# 安全修（20261118）：恢复包解压总量上限——高压缩比炸弹写满数据盘会连累 SQLite；
# 合法备份=库+密钥+清单（KB 级）+可选视频文件，8GB 上限充裕（模块级便于测试注入）
RESTORE_UNCOMPRESSED_QUOTA = 8 * 1024 * 1024 * 1024


def _cfg():
    from app import config as cfg

    return cfg


def _data_dir() -> Path:
    return Path(_cfg().DATA_DIR)


def _backup_root() -> Path:
    """导出包存放目录（复用导出目录设置）。"""
    from app.services.storage_service import exports_dir

    d = exports_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- 导出 ----


def export_backup(include_videos: bool = False) -> dict:
    """导出数据包 zip。返回 {filename, path, size, includes_videos}。"""
    cfg = _cfg()
    data_dir = _data_dir()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"vkb_backup_{ts}.zip"
    out = _backup_root() / name

    manifest = {
        "app": "video-knowledge-base",
        "format": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "includes_videos": bool(include_videos),
        "note": "含 secret.key（Fernet 密钥）与加密配置——请妥善保管，勿外传",
    }
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        # 1) DB 快照（sqlite3 一致性备份接口，避免复制时写入撕裂）
        db_path = Path(cfg.DB_PATH)
        if db_path.exists():
            import sqlite3

            src = sqlite3.connect(str(db_path))
            tmp_db = data_dir / f".backup_snapshot_{ts}.db"
            dst = sqlite3.connect(str(tmp_db))
            try:
                src.backup(dst)  # sqlite3 一致性快照
                dst.close()
                zf.write(tmp_db, "vkb.db")
            finally:
                # P3 修（20261118）：异常路径 dst 也要关（close 幂等）；
                # unlink 遇占用吞掉（临时快照残留优于炸整轮备份）
                try:
                    dst.close()
                except Exception:
                    pass
                src.close()
                try:
                    tmp_db.unlink(missing_ok=True)
                except OSError:
                    logger.debug("备份清理 tmp_db 残留失败（忽略）")
                    pass
        # 2) Fernet 密钥（换机后密文可解）
        secret = Path(cfg.FERNET_KEY_PATH)
        if secret.exists():
            zf.write(secret, "secret.key")
        # 3) 视频文件（可选，体积大）
        if include_videos:
            video_root = Path(cfg.BASE_DIR) / "video"
            if video_root.is_dir():
                for f in video_root.rglob("*.mp4"):
                    try:
                        zf.write(f, f"video/{f.relative_to(video_root).as_posix()}")
                    except OSError:
                        continue
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
    logger.info("备份导出完成：%s（%s 字节）", out, out.stat().st_size)
    return {"filename": name, "path": str(out), "size": out.stat().st_size,
            "includes_videos": bool(include_videos)}


# ---- 导入（两段式：上传就位 → 重启恢复）----


def _check_safe_member(name: str) -> None:
    """Zip Slip 防护：校验 zip 成员名不逃逸解压根目录。

    拒绝：绝对路径（含 Windows 盘符/UNC）、含 `..` 段、空名、NTFS ADS（名含冒号）。
    不合法抛 ValueError（备份包不可信——上传面直接落盘，穿越即任意文件写）。
    """
    n = (name or "").replace("\\", "/")
    if not n or n.startswith("/"):
        raise ValueError(f"备份包含非法路径成员：{name}")
    if ":" in n:  # Windows 盘符（C:/）与 NTFS ADS（file::$DATA）一并拒绝
        raise ValueError(f"备份包含非法路径成员：{name}")
    if any(seg == ".." for seg in n.split("/")):
        raise ValueError(f"备份包含非法路径成员：{name}")


def stage_restore(zip_path: Path) -> dict:
    """校验并暂存上传的数据包到 data/restore_pending/（不立即覆盖运行中的库）。

    校验：zip 可读 + manifest.json 存在 + vkb.db 存在 + 全部成员名合法（防 Zip Slip）。
    返回 {items}。
    """
    import zipfile as _zip

    data_dir = _data_dir()
    pending = data_dir / RESTORE_DIRNAME
    if pending.exists():
        shutil.rmtree(pending, ignore_errors=True)
    pending.mkdir(parents=True, exist_ok=True)
    with _zip.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if MANIFEST_NAME not in names:
            raise ValueError("不是有效的备份包（缺 manifest.json）")
        if "vkb.db" not in names:
            raise ValueError("不是有效的备份包（缺 vkb.db）")
        # Zip Slip 防护：逐成员校验后再解压；解压落点二重 resolve 校验仍在 pending 内
        root = pending.resolve()
        # 安全修（20261118）：累计解压字节配额——高压缩比包（解压炸弹）写满数据盘
        # 会连累 SQLite；合法备份=库+密钥+清单（KB 级）+可选视频文件，8GB 上限充裕
        # （第三轮复审 🟡-2：提为模块级 RESTORE_UNCOMPRESSED_QUOTA——可测可运维调整）
        total_uncompressed = 0
        for member in zf.infolist():
            _check_safe_member(member.filename)
            # Unix 模式位 S_IFLNK(0o120000) 判符号链接——兼容 Python 3.10（is_symlink 3.11+）
            if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f"备份包含符号链接成员：{member.filename}")
            total_uncompressed += int(member.file_size or 0)
            if total_uncompressed > RESTORE_UNCOMPRESSED_QUOTA:
                raise ValueError("备份包解压总量超过上限（8GB）——疑似异常包，已中止恢复")
            zf.extract(member, pending)
            landed = (pending / member.filename.replace("\\", "/")).resolve()
            if landed != root and not landed.is_relative_to(root):
                raise ValueError(f"备份包含非法路径成员：{member.filename}")
    manifest = json.loads((pending / MANIFEST_NAME).read_text(encoding="utf-8"))
    return {"items": [n for n in names if not n.startswith("video/")],
            "includes_videos": bool(manifest.get("includes_videos")),
            "created_at": manifest.get("created_at")}


def has_pending_restore() -> bool:
    return (_data_dir() / RESTORE_DIRNAME / MANIFEST_NAME).exists()


def run_pending_restore() -> dict | None:
    """启动早期执行待恢复数据包（**必须在任何 SQL 之前**）：dispose 引擎 → 覆盖 DB/密钥/视频。

    两段式设计（Windows 上 SQLite 文件被连接占用时无法覆盖）：
    - 本函数在 create_app 早期调用（migrations 前）——文件级覆盖，随后轻迁移对新库幂等补齐
    - finalize_restore 在启动尾部调用——全量重建向量（换机后 embedding 配置可能不同）
    返回恢复报告；无待恢复返回 None。
    """
    pending = _data_dir() / RESTORE_DIRNAME
    if not (pending / MANIFEST_NAME).exists():
        return None
    cfg = _cfg()
    data_dir = _data_dir()
    report = {"restored_db": False, "restored_secret": False, "restored_videos": 0}
    try:
        # 先断开已有连接（Windows 文件锁），覆盖后 SQLAlchemy 下次查询自动重连新文件
        try:
            from app.extensions import db

            db.engine.dispose()
        except Exception:
            pass
        # 覆盖前先留一份额外保险（restore_pre_backup）
        safe_dir = data_dir / "restore_pre_backup"
        safe_dir.mkdir(parents=True, exist_ok=True)
        db_path = Path(cfg.DB_PATH)
        if db_path.exists():
            shutil.copy2(db_path, safe_dir / "vkb_before_restore.db")
        src_db = pending / "vkb.db"
        if src_db.exists():
            shutil.copy2(src_db, db_path)
            report["restored_db"] = True
        src_secret = pending / "secret.key"
        if src_secret.exists():
            shutil.copy2(src_secret, Path(cfg.FERNET_KEY_PATH))
            report["restored_secret"] = True
        # 视频（包里有才恢复；已有文件不覆盖）
        vroot = Path(cfg.BASE_DIR) / "video"
        pv = pending / "video"
        if pv.is_dir():
            for f in pv.rglob("*.mp4"):
                dest = vroot / f.relative_to(pv)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copy2(f, dest)
                    report["restored_videos"] += 1
        # 重建标记：启动尾部 finalize_restore 消费
        (data_dir / ".restore_needs_rebuild").write_text("1", encoding="utf-8")
    finally:
        shutil.rmtree(pending, ignore_errors=True)
    logger.info("备份文件恢复完成：%s（向量将在启动尾部重建）", report)
    return report


def finalize_restore() -> int:
    """启动尾部：有待重建标记则全量重建向量（换机后 embedding 配置可能不同）。"""
    marker = _data_dir() / ".restore_needs_rebuild"
    if not marker.exists():
        return 0
    done = rebuild_all_vectors()
    marker.unlink(missing_ok=True)
    logger.info("备份恢复后的向量重建完成：%s 条", done)
    return done


def rebuild_all_vectors(limit: int = 0) -> int:
    """全量重建知识向量（逐条调用单条重建；返回成功条数）。"""
    from app.extensions import db
    from app.models import VideoCard
    from app.services.video_service import rebuild_vectors

    done = 0
    # P2 修（20261118）：三闸对齐 rebuild_service._worker（此前全量重建把
    # 已移出知识库/垃圾标记/演示视频重新写向量——excluded 可再被问答检索）
    rows = VideoCard.query.filter_by(deleted_at=None).all()
    ids = [v.id for v in rows
           if v.kb_status != "excluded"
           and (v.knowledge_state or "normal") != "junk"
           and not v.is_demo]
    if limit:
        ids = ids[:limit]
    for vid in ids:
        try:
            rebuild_vectors(vid)
            done += 1
        except Exception as exc:
            logger.warning("重建向量失败（跳过）video %s：%s", vid, exc)
    db.session.commit()
    return done
