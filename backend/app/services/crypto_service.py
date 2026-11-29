# -*- coding: utf-8 -*-
"""
加密服务模块（Fernet 对称加密）

职责：提供 Cookie / API Key 的加密存储与解密使用能力，以及前端脱敏回显。
上下游：被 accounts/settings 服务调用；密钥文件 data/secret.key 首次运行自动生成。

安全设计（PRD 红线）：
- 密钥与密文分离：密文在 vkb.db，密钥在 data/secret.key（首次运行生成）
- 加密范围：抖音 Cookie、LLM/Embedding API Key（这些需要可逆——接口调用时要还原使用）
- **密码不走本模块**：密码用 werkzeug 单向哈希（check_password_hash 只比对不可还原），
  这是对「全部 Fernet」的有意优化——单向哈希即使库+密钥同时泄露也不暴露密码原文
- 日志/前端永远只出现 mask_* 结果，绝不出现明文或密文全文
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


def _key_path():
    """动态读密钥路径（禁止模块级 from app.config import——conftest patch 不跟随，v9 教训）。"""
    from app.config import FERNET_KEY_PATH

    return FERNET_KEY_PATH


def ensure_key() -> bytes:
    """确保 Fernet 密钥文件存在：不存在则生成并写入 data/secret.key。

    返回：bytes Fernet 密钥（urlsafe base64 格式）
    """
    kp = _key_path()
    kp.parent.mkdir(parents=True, exist_ok=True)
    if not kp.exists():
        key = Fernet.generate_key()
        # P3 修（20261118）：临时文件+原子替换——并发首载曾可双写半截/互覆盖
        tmp = kp.with_name(kp.name + ".tmp")
        tmp.write_bytes(key)
        tmp.replace(kp)
        try:  # Windows 下 chmod 语义有限，失败不阻断（单机自用场景）
            kp.chmod(0o600)
        except OSError:
            pass
    return kp.read_bytes()


_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    """惰性加载 Fernet 实例（进程内复用，避免重复读密钥文件）。

    P3 修（20261118）：首载加锁——并发两线程各自 generate_key 会互相覆盖，
    先者的密文永久解不开。
    """
    global _fernet
    if not hasattr(_get_fernet, "_lock"):
        import threading

        _get_fernet._lock = threading.Lock()
    with _get_fernet._lock:
        if _fernet is None:
            _fernet = Fernet(ensure_key())
    return _fernet


def encrypt(plaintext: str) -> str:
    """加密明文为 urlsafe base64 密文字符串（存库用）。

    参数：plaintext — 明文（如 Cookie、API Key）
    返回：str 密文
    """
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(cipher: str) -> str:
    """解密密文还原明文（接口调用前使用）。

    参数：cipher — 库中密文
    返回：str 明文
    异常：InvalidToken — 密钥不匹配或密文损坏（如换机后未带 secret.key）
    """
    return _get_fernet().decrypt(cipher.encode("ascii")).decode("utf-8")


def try_decrypt(cipher: str) -> str | None:
    """解密但不抛异常版本：失败返回 None（用于展示场景的容错）。"""
    try:
        return decrypt(cipher)
    except (InvalidToken, Exception):
        return None




def mask_api_key(key: str) -> str:
    """API Key 脱敏：保留前 4 后 4，中间打码（如 sk-a***xyz1）。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}***{key[-4:]}"
