# -*- coding: utf-8 -*-
"""
应用配置模块

职责：集中定义路径、密钥文件位置、密钥生成、默认设置等运行配置。
上下游：被 app/__init__.py 的 create_app 加载；被 utils/paths.py 引用。

设计要点：
- 所有数据目录一律落在项目目录内（PRD 数据边界红线），禁止写 C 盘/用户目录
- FERNET_KEY_PATH 首次运行自动生成密钥（crypto_service.ensure_key 负责）
- MOCK 开关：无真实 Cookie 时用模拟数据跑通全流程（演示/自测）
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

# PyInstaller frozen（exe）模式：代码与静态资源在解包目录 _MEIPASS（onedir=_internal），
# 用户数据（data/video）落 exe 旁——可写、可备份、可迁移（4.x 打包口径，V-A 验证引入）
if getattr(sys, "frozen", False):  # pragma: no cover - 仅打包环境生效
    _BUNDLE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    BASE_DIR = Path(sys.executable).resolve().parent  # 用户数据根 = exe 目录
    PROJECT_ROOT = BASE_DIR
else:
    # 项目根目录：backend/ 的上一级（video-knowledge-base/）
    # 用 Path(__file__) 解析，保证从任意工作目录启动都正确（中文路径兼容）
    BASE_DIR = Path(__file__).resolve().parents[1]
    PROJECT_ROOT = BASE_DIR.parent
    _BUNDLE = BASE_DIR  # 源码模式：静态资源与代码同根

# 自定义存储位置配置（建议4：敏感客户可自定义数据目录）
# 文件位于项目根 vkb.config.json，内容如 {"data_root": "D:/vkb-data"}
# 不配置则默认全部落在项目目录内（PRD 数据边界默认口径）
DATA_ROOT_CONFIG = PROJECT_ROOT / "vkb.config.json"

def _resolve_data_root() -> Path:
    """读取自定义数据根目录；未配置或非法时回退项目内默认。

    为什么支持自定义：数据敏感客户不希望身份证/导出等留在共享盘或系统盘，
    设置页可改（保存到 vkb.config.json，重启生效）。
    """
    default = BASE_DIR
    try:
        if DATA_ROOT_CONFIG.exists():
            cfg = json.loads(DATA_ROOT_CONFIG.read_text(encoding="utf-8") or "{}")
            custom = (cfg.get("data_root") or "").strip()
            if custom:
                p = Path(custom).expanduser().resolve()
                if p.exists() and p.is_dir():
                    return p
    except Exception:
        pass
    return default


_DATA_ROOT = _resolve_data_root()

# ---- C 盘写入改道（用户红线：默认盘=项目安装路径，禁止落 C 盘）----
# 1) HuggingFace 模型缓存（faster-whisper download_root 之外的 hub/xet 缓存）：
#    默认 ~/.cache/huggingface 在 C 盘（曾占用 142M）——指到 {BASE_DIR}/models/
#    （与 faster-whisper download_root 同一布局：models/models--Systran--…）。
#    必须在任何 huggingface_hub import 前设置（config 是最早加载点，满足）。
os.environ.setdefault("HF_HOME", str(BASE_DIR / "models"))
os.environ.setdefault("HF_HUB_CACHE", str(BASE_DIR / "models"))


def apply_tempdir_redirect() -> Path:
    """系统临时目录改道到项目内（tempfile 默认落 C 盘 %TEMP%——磁盘红线）。

    tempfile.mkdtemp/TemporaryDirectory/jieba.cache 全部跟随 tempdir；
    在 create_app 早期调用（此时 cfg.BASE_DIR 已是最终值，测试可 patch 后生效）。
    若 tempdir 已被显式设置（如 conftest 指到 .pytest_tmp/），保持不动——
    否则会把测试临时指进「会被逐用例删掉的目录」导致 FileNotFoundError。
    返回：重定向后的临时根
    """
    root = BASE_DIR / "video" / "_temp"
    if tempfile.tempdir:  # 已自定义（测试环境）：不覆盖
        return Path(tempfile.tempdir)
    try:
        root.mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = str(root)
        # 红线修复（2026-11-08 实测）：只改 tempfile.tempdir 不够——
        # 浏览器子进程（Edge/DrissionPage）/yt-dlp/ffmpeg 继承的是 TMP/TEMP
        # 环境变量，实测 Edge 仍往 C 盘 %TEMP% 写 PNG 缓存。同步改道 env。
        os.environ["TMP"] = str(root)
        os.environ["TEMP"] = str(root)
    except OSError as exc:
        import logging

        logging.getLogger(__name__).warning("临时目录改道失败（用系统默认）：%s", exc)
    return root

# 数据目录（PRD 4.3：数据库/向量库/封面/导出/日志；默认项目内，可自定义）
DATA_DIR = _DATA_ROOT / "data"
UPLOADS_DIR = _DATA_ROOT / "uploads"
COVERS_DIR = UPLOADS_DIR / "covers"
EXPORTS_DIR = _DATA_ROOT / "exports"
LOGS_DIR = _DATA_ROOT / "logs"
# 可再生缓存目录走 services/storage_service.cache_dir()（可见可设一键清）——
# 此处不设静态常量，避免与解析器漂移（yt-dlp/jieba 等消费点统一动态读）
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"  # Prompt 模板（可修改 skill）
CONFIG_DIR = _BUNDLE / "config"  # 预置分类树等静态配置（frozen 下在解包目录）

# SQLite 库文件与 Fernet 密钥文件
DB_PATH = DATA_DIR / "vkb.db"
FERNET_KEY_PATH = DATA_DIR / "secret.key"

# 前端构建产物（Flask 静态托管）
FRONTEND_DIST = _BUNDLE / "frontend" / "dist" if getattr(sys, "frozen", False) \
    else PROJECT_ROOT / "frontend" / "dist"

# Flask 会话密钥：不硬编码密钥（PRD 禁令）——首次运行随机生成并持久化
SESSION_SECRET_PATH = DATA_DIR / "session.secret"


def ensure_session_secret() -> str:
    """生成/读取 Flask 会话密钥。

    首次运行生成 32 字节随机密钥写入 data/session.secret，之后复用。
    返回：str 会话密钥
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not SESSION_SECRET_PATH.exists():
        SESSION_SECRET_PATH.write_bytes(os.urandom(32))
    return SESSION_SECRET_PATH.read_bytes().hex()


class Config:
    """基础配置类（Flask Config 子类惯例）。"""

    # Flask 基础
    SECRET_KEY = ensure_session_secret()
    JSON_AS_ASCII = False  # 中文响应不转义
    # 会话 Cookie 加固：HTTPOnly 防 JS 读取；SameSite=Lax 防跨站请求携带会话
    # （浏览器虽已默认 Lax，显式声明不依赖浏览器默认行为）
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # BUG-12 修（20261129）：未设 permanent 时 Cookie 为浏览器会话级（关标签即失效），
    # window.open 新标签下载丢登录态全线 401。双保险之一=会话有效期显式延长 30 天
    # （配合登录处 session.permanent=True 生效；前端下载点已改 fetch+blob 兜底）
    PERMANENT_SESSION_LIFETIME = timedelta(days=30)
    # 安全修（20261118）：请求体上限 2GB——当前最大合法上传=备份 zip（库+清单+可选视频
    # 文件，含视频时可达 GB 级）；上限防「高压缩比 zip 撑爆磁盘」类解压炸弹与误传超大文件
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024 * 1024

    # SQLAlchemy：SQLite 单文件，WAL 提升并发读写体验；busy_timeout 防瞬时锁冲突
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{DB_PATH.as_posix()}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False  # 关闭信号系统，降低开销
    SQLALCHEMY_ENGINE_OPTIONS = {
        "connect_args": {"timeout": 30},  # sqlite 写锁等待超时（秒）
    }

    # 采集默认限流参数（可在设置页覆盖，写入 app_setting）
    COLLECT_DELAY_MIN = 1.5  # 页间随机延时下限（秒）——严格只读低并发防风控
    COLLECT_DELAY_MAX = 3.5
    COLLECT_DAILY_LIMIT = 300  # 每日采集条数上限
    SEARCH_TOP_N = 25  # 功能2 汇总呈现条数（PRD 默认 20–30）

    # Mock 模式：VKB_MOCK=1 或设置页开关 → 无 Cookie 演示
    MOCK = os.environ.get("VKB_MOCK", "") == "1"

    @staticmethod
    def init_app(app) -> None:
        """应用工厂钩子：确保数据目录存在（后续可挂更多初始化）。"""
        for d in (DATA_DIR, UPLOADS_DIR, COVERS_DIR, EXPORTS_DIR, LOGS_DIR):
            d.mkdir(parents=True, exist_ok=True)
