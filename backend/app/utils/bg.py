"""共享有界后台线程池（P3 收口 20261119）。

替代「每任务起一个线程」——批量入库 74 条 × 多路 = 200+ 线程排队的形态根治：
固定 4 工作线程，任务排队执行（本地单机低并发下吞吐足够，资源面可控）。
任务体自带 app_context 与异常自理（与原线程语义一致，此处只管调度）。
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="vkb-bg")


def submit(fn, *args, **kwargs) -> None:
    """提交后台任务到有界线程池（fire-and-forget；任务内异常由任务自理）。"""
    def _run():
        try:
            fn(*args, **kwargs)
        except Exception:  # 防御：任务未自理的异常不炸池
            logger.warning("后台任务未捕获异常（已吞）：%s", getattr(fn, "__name__", fn), exc_info=True)

    try:
        _POOL.submit(_run)
    except Exception:
        logger.warning("后台任务提交失败：%s", getattr(fn, "__name__", fn), exc_info=True)
