"""带 TTL 与容量上限的线程安全缓存（20261111 健壮性审计·资源泄漏修复）。

替代此前的裸 dict 缓存（bing 搜索结果 / GitHub README 等）：原实现只 set/get，
过期条目永不删除、容量无上限——长期运行条目无界增长（内存泄漏面）。
本工具：读到过期即删 + 写入时顺带清过期 + 超上限 FIFO 淘汰最老。
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any


class TtlCache:
    """线程安全 TTL 缓存（值形态任意；内部存 (写入时间, 值)）。"""

    def __init__(self, ttl: float, maxsize: int = 512):
        self._ttl = float(ttl)
        self._maxsize = max(1, int(maxsize))
        self._lock = threading.Lock()
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        """取缓存；过期条目即删并返回 None。"""
        now = time.time()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            ts, value = item
            if now - ts >= self._ttl:
                del self._data[key]
                return None
            return value

    def set(self, key: str, value: Any) -> None:
        """写缓存；顺带清过期条目，超上限淘汰最老（FIFO）。"""
        now = time.time()
        with self._lock:
            # 清过期（小容量全扫成本可忽略）
            expired = [k for k, (ts, _) in self._data.items()
                       if now - ts >= self._ttl]
            for k in expired:
                del self._data[k]
            self._data[key] = (now, value)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)
