# -*- coding: utf-8 -*-
"""
抖音端点常量桥接模块

职责：从 f2 的 DouyinAPIEndpoints 类读取端点路径（M0 已核实全部与 PRD 附录 A 一致），
     供 validate_cookie / search_client 等需要直接构造请求的场景使用。
为什么桥接而不复制字符串：f2 升级改端点时这里自动跟随，避免硬编码漂移。
"""
from __future__ import annotations


def endpoint(name: str) -> str:
    """按常量名取端点路径。

    参数：name — DouyinAPIEndpoints 的类属性名（如 USER_COLLECTS）
    返回：端点路径字符串
    异常：AttributeError — 常量不存在（f2 版本变动时暴露）
    """
    from f2.apps.douyin.api import DouyinAPIEndpoints

    value = getattr(DouyinAPIEndpoints, name, None)
    if not value:
        raise AttributeError(f"f2 DouyinAPIEndpoints 中不存在端点：{name}（请检查 f2 版本）")
    return value
