# -*- coding: utf-8 -*-
"""pytest 公共夹具：每个测试用独立的临时数据目录（绝不触碰生产库/生产 library）。

注意：本文件在收集阶段最早被 import——必须在 import app.* 之前完成路径 patch。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]  # backend/
sys.path.insert(0, str(BASE))

# 测试临时根：项目内 .pytest_tmp/（用户红线——测试垃圾也不准落 C 盘 %TEMP%；
# 旧版落系统 TEMP 曾积 3363 个 vkb_test_* 共 1.4G）。
_TEST_TMP_ROOT = BASE / ".pytest_tmp"
_TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(_TEST_TMP_ROOT)  # tempfile.* / jieba.cache 全部跟随


def _sweep_old_test_tmp() -> None:
    """清掉历史测试残留（rmtree 静默失败的兜底；只动 vkb_* 前缀，>1h 未动的才删）。"""
    import shutil
    import time

    for d in _TEST_TMP_ROOT.glob("vkb_*"):
        try:
            if d.is_dir() and time.time() - d.stat().st_mtime > 3600:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


_sweep_old_test_tmp()


def _make_app(tmp_root: Path):
    """在指定临时根目录上创建应用（patch 全部数据路径）。

    关键坑：folder_service 等模块用 `from app.config import DATA_DIR` 在
    首次 import 时**绑定**路径值——若模块已被提前加载（测试文件顶部 import），
    仅 patch config 属性不够，必须同步覆盖模块内的绑定名，
    否则磁盘操作会写到生产 library（首轮 pytest 的真实教训）。
    """
    import app.config as cfg

    cfg._DATA_ROOT = tmp_root
    cfg.DATA_DIR = tmp_root / "data"
    cfg.BASE_DIR = tmp_root  # v9：平台视频默认目录 {BASE_DIR}/video 也随测试隔离
    cfg.UPLOADS_DIR = tmp_root / "uploads"
    cfg.COVERS_DIR = cfg.UPLOADS_DIR / "covers"
    cfg.EXPORTS_DIR = tmp_root / "exports"
    cfg.LOGS_DIR = tmp_root / "logs"
    cfg.DB_PATH = cfg.DATA_DIR / "vkb.db"
    cfg.FERNET_KEY_PATH = cfg.DATA_DIR / "secret.key"
    cfg.SESSION_SECRET_PATH = cfg.DATA_DIR / "session.secret"

    # 覆盖所有持有路径绑定的已加载模块（import 触发加载亦无妨）
    import app.utils.paths as upaths

    upaths.COVERS_DIR = cfg.COVERS_DIR
    upaths.DATA_DIR = cfg.DATA_DIR
    upaths.EXPORTS_DIR = cfg.EXPORTS_DIR

    from app.services import folder_service as _fs

    _fs.DATA_DIR = cfg.DATA_DIR

    from app.config import Config

    Config.SQLALCHEMY_DATABASE_URI = f"sqlite:///{cfg.DB_PATH.as_posix()}"
    # 审计加固（X8）：测试环境显式 TESTING——否则 create_app 的模型自动配置链
    # 会在每次建应用时空跑（若 tmp models/ 下被测试放了模型 fixture 还会写配置）
    Config.TESTING = True

    from app import create_app

    return create_app()


@pytest.fixture(autouse=True)
def _skip_auto_vectorize(monkeypatch):
    """L1 自动向量化是后台线程——测试环境全局跳过调度。

    线程与 fixture teardown 竞态会卡死 pytest（2026-11-14 实测 56% 卡死）；
    向量正确性由用例直接调 rebuild_vectors / backfill 脚本验证。
    """
    import app.services.video_service as _vs

    monkeypatch.setattr(_vs, "_schedule_vectorize", lambda video_id: None)


@pytest.fixture()
def client():
    """独立临时库的 Flask test client（已登录 admin）。"""
    tmp = Path(tempfile.mkdtemp(prefix="vkb_test_"))
    app = _make_app(tmp)
    with app.test_client() as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        c.put("/api/settings", json={"ui_mode": "real"})  # 测试默认正式模式
        yield c
    # 清理临时目录：先释放 SQLAlchemy 连接（Windows 文件占用曾致 rmtree 静默失败
    # 积 3363 个残留目录），再重试删除；失败留给下次 _sweep_old_test_tmp 兜底
    import gc
    import shutil
    import time

    try:
        from app.extensions import db

        with app.app_context():
            # P2 修（20261118）：此前无 app context 时 db.engine 必抛 RuntimeError
            # 被吞——连接从未释放（Windows 文件锁残留的成因之一）
            db.engine.dispose()
    except Exception:
        pass
    for _ in range(3):
        shutil.rmtree(tmp, ignore_errors=True)
        if not tmp.exists():
            break
        gc.collect()
        time.sleep(0.2)


@pytest.fixture()
def lib_root(client):
    """当前测试的 library 根目录（正式模式）。"""
    from app.services import folder_service

    return folder_service.library_root()
