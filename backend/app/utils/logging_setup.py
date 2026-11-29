# -*- coding: utf-8 -*-
"""
日志配置模块（含脱敏过滤器）

职责：配置应用日志到 logs/app.log，UTF-8 编码；提供 SensitiveDataFilter
     保证 Cookie / API Key 等敏感信息**绝不落入日志明文**（PRD 红线）。
上下游：create_app 启动时调用 setup_logging；各服务 logging.getLogger(__name__) 使用。

脱敏原理：用正则匹配常见敏感键值模式（cookie、api_key、token、authorization），
     命中即替换为 ***REDACTED***。这是「为什么」——即使开发者误把变量打进日志，
     过滤器也兜底，满足「日志无明文密钥」验收项。

路径：默认读 cfg.LOGS_DIR；用户在设置页自定义 path_logs 后由
     reconfigure_log_dir 切换文件 handler（setup_logging 早于设置回放执行）。
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app import config as cfg

# 敏感键模式（不区分大小写）：cookie / api key / token / authorization / sessionid
_SENSITIVE_PATTERN = re.compile(
    r"(cookie|api[_-]?key|apikey|authorization|token|sessionid|sid_tt|passport_csrf_token)"
    r"(\s*[=:]\s*)([^\s;,&\"']+)",
    re.IGNORECASE,
)


class SensitiveDataFilter(logging.Filter):
    """日志脱敏过滤器：改写记录中的敏感键值对后再交给 handler 输出。"""

    def filter(self, record: logging.LogRecord) -> bool:
        """对消息字符串做敏感信息替换（就地修改 record.msg/args 合并后的文本）。

        返回：恒 True（过滤器不拦截记录，只脱敏内容）
        """
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = _SENSITIVE_PATTERN.sub(r"\1\2***REDACTED***", message)
        if redacted != message:
            # 用脱敏后的文本覆盖原始 args，避免 handler 再拼出原文
            record.msg = redacted
            record.args = ()
        return True


def _formatter() -> logging.Formatter:
    return logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )


def _file_handler(directory: Path, level: int) -> RotatingFileHandler:
    """构造 app.log 滚动文件 handler（目录不存在则创建）。"""
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / "app.log", maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(_formatter())
    handler.addFilter(SensitiveDataFilter())
    handler.setLevel(level)
    return handler


def setup_logging(level: int = logging.INFO, log_dir: Path | str | None = None) -> None:
    """初始化应用日志：控制台 + 滚动文件，均带脱敏过滤器与 UTF-8。

    参数：level — 日志级别（默认 INFO）
          log_dir — 日志目录（默认 cfg.LOGS_DIR；测试可显式注入）
    """
    directory = Path(log_dir) if log_dir else Path(cfg.LOGS_DIR)
    root = logging.getLogger()
    root.setLevel(level)
    if root.handlers:
        return  # 根 logger 只配一次，避免重复 handler

    console = logging.StreamHandler()
    console.setFormatter(_formatter())
    console.addFilter(SensitiveDataFilter())
    root.addHandler(console)

    # 滚动文件：单文件 2MB × 5 个备份，防日志无限膨胀
    root.addHandler(_file_handler(directory, level))


def reconfigure_log_dir(log_dir: Path | str) -> Path:
    """把 app.log 文件 handler 切到新目录（启动回放/运行时保存共用）。

    为什么必须单独一个函数：setup_logging 在 create_app 最早期执行，此时
    自定义 path_logs 还没从设置库回放；若只在 setup_logging 里读一次，
    「日志目录可自定义」永远不生效。本函数替换已有 RotatingFileHandler，
    并在根 logger 尚无文件 handler（如 pytest 已挂 capture handler）时补建。
    """
    directory = Path(log_dir)
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, RotatingFileHandler):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    root.addHandler(_file_handler(directory, root.level))
    return directory
