"""会话级防重入守卫（I1）：同一 key 处理中时拒绝重复请求（409 人话提示）。

内存态（单机单用户足够）；TTL 自动过期防线程异常导致的死锁。
覆盖入口：问答 ask / 懒人助手 chat / 智能搜索 start / 一键流程 flow。
"""
from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_busy: dict[str, float] = {}
TTL_SECONDS = 180


def acquire(key: str, ttl: int = TTL_SECONDS) -> float | None:
    """尝试占锁：成功返回代际 token（时间戳）；已被占且未过 TTL 返回 None。

    三轮扫漏 P2（20261120）：TTL 过期接管后，旧持有者的 release 会误放新持有者的锁
    → 第三请求并发进入。改用 token 归属校验。
    """
    now = time.time()
    with _lock:
        ts = _busy.get(key)
        if ts is not None and now - ts < ttl:
            return None
        _busy[key] = now
        return now


def release(key: str, token: float | None = None) -> None:
    """释放锁：传 token 时校验归属（防误放他人锁）；不传 token 时无条件释放（兼容旧调用）。"""
    with _lock:
        if token is not None and _busy.get(key) != token:
            return  # 锁已被他人接管，不误放
        _busy.pop(key, None)


def remaining(key: str) -> int:
    """该 key 距离可再次请求的剩余秒数（0=空闲）。"""
    with _lock:
        ts = _busy.get(key)
        if ts is None:
            return 0
        return max(0, int(TTL_SECONDS - (time.time() - ts)))
