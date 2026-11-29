# -*- coding: utf-8 -*-
"""演示数据快照生成器（build_installer.ps1 无快照时自动调用；也可手动跑）。

职责：在临时实例里 seed_demo 灌演示数据 → 卫生校验 → 只收 vkb.db 到
     packaging/demo_snapshot/vkb.db（demo 组件 payload 真源）。
快照卫生红线：只含演示行 + admin——绝不带 secret.key / 真实数据 / Cookie 密文。
设计（20261118）：演示身份证不落磁盘（P0-4「演示不写磁盘」，smoke 钉+页面承诺），
     因此 library/ 磁盘文档**不进快照**——安装后文档页的演示内容由 docs.py
     虚拟文档层从 DB 合成（bug#2 修法，历史 bug#14 演示目录壳泄漏不复燃）。
用法：.venv/Scripts/python.exe packaging/make_demo_snapshot.py [--out <vkb.db 路径>]
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # 仓库根
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))  # seed_demo.py 所在


def _patch_paths(tmp_root: Path) -> None:
    """把全部数据路径指到临时根（与 tests/conftest._make_app 同口径）。"""
    import app.config as cfg

    cfg._DATA_ROOT = tmp_root
    cfg.DATA_DIR = tmp_root / "data"
    cfg.BASE_DIR = tmp_root
    cfg.UPLOADS_DIR = tmp_root / "uploads"
    cfg.COVERS_DIR = cfg.UPLOADS_DIR / "covers"
    cfg.EXPORTS_DIR = tmp_root / "exports"
    cfg.LOGS_DIR = tmp_root / "logs"
    cfg.DB_PATH = cfg.DATA_DIR / "vkb.db"
    cfg.FERNET_KEY_PATH = cfg.DATA_DIR / "secret.key"
    cfg.SESSION_SECRET_PATH = cfg.DATA_DIR / "session.secret"

    import app.utils.paths as upaths

    upaths.COVERS_DIR = cfg.COVERS_DIR
    upaths.DATA_DIR = cfg.DATA_DIR
    upaths.EXPORTS_DIR = cfg.EXPORTS_DIR

    from app.services import folder_service as _fs

    _fs.DATA_DIR = cfg.DATA_DIR

    from app.config import Config

    Config.SQLALCHEMY_DATABASE_URI = f"sqlite:///{cfg.DB_PATH.as_posix()}"
    Config.TESTING = True  # 跳过模型自动配置链（快照生成不需要）


def _hygiene_check(db_path: Path) -> None:
    """快照卫生红线校验：不达标立即中止（防真实数据外泄进安装包）。"""
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.cursor()
        rows = cur.execute("SELECT aweme_id, is_demo FROM video_card").fetchall()
        if not rows:
            raise SystemExit("[卫生] 快照没有任何演示身份证——seed 未生效，已中止")
        for aweme_id, is_demo in rows:
            aid = str(aweme_id or "")
            if not (is_demo == 1 or aid.startswith(("demo", "mock"))):
                raise SystemExit(f"[卫生] 非演示身份证混入快照：{aweme_id!r}——已中止")
        users = [r[0] for r in cur.execute("SELECT username FROM user").fetchall()]
        if users != ["admin"]:
            raise SystemExit(f"[卫生] 快照用户异常：{users}——只允许 admin")
        # P2 修（20261118）：密文/账号/会话零设防补齐——红线「不含密文/真实数据」
        # 此前只查身份证与用户两表，依赖「seed 不写敏感设置」的隐性约定
        tables = {r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for t in ("douyin_account", "agent_chat", "audit_log", "qa_record",
                  "search_record", "collect_task"):
            if t in tables and cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]:
                raise SystemExit(f"[卫生] 快照混入 {t} 真实数据——已中止")
        if "app_setting" in tables:
            for key, val in cur.execute("SELECT key, value FROM app_setting").fetchall():
                k = str(key or "").lower()
                if any(s in k for s in ("token", "key", "secret", "cookie", "password")) \
                        and str(val or "").strip():
                    raise SystemExit(f"[卫生] 快照设置含密文 {key}——已中止")
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "packaging/demo_snapshot/vkb.db"),
                        help="快照输出路径（默认 packaging/demo_snapshot/vkb.db）")
    args = parser.parse_args()
    out = Path(args.out)

    tmp = Path(tempfile.mkdtemp(prefix="vkb_snap_"))
    try:
        _patch_paths(tmp)
        import seed_demo  # noqa: E402  路径 patch 后再导入（其 create_app 读 cfg）

        seed_demo.seed(force=True)
        db_path = tmp / "data" / "vkb.db"
        if not db_path.is_file():
            raise SystemExit(f"[错误] seed 后未见数据库：{db_path}")
        _hygiene_check(db_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(db_path, out)
        print(f"[完成] 演示快照已生成：{out}（仅 vkb.db，卫生校验通过）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
