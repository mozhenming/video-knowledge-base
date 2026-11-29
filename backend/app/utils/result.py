# -*- coding: utf-8 -*-
"""
统一响应模块

职责：定义 REST API 的统一 JSON 响应结构 {code, data, msg} 与业务异常类。
     code=0 成功；非 0 为业务错误码（前端据此分支提示）。
上下游：全部 api 蓝图使用 ok()/fail()/abort；common.py 注册异常处理器。

常见错误码约定：
  0    成功
  400  参数错误 / 业务校验失败
  401  未登录
  403  无权限 / 未同意合规知情
  404  资源不存在
  409  冲突（如合并有子节点的文件夹）
  500  服务器内部错误
  1001 llm_not_configured 未配置模型（AI 功能降级引导，不崩溃）
  1002 cookie_invalid 抖音登录失效
"""
from __future__ import annotations

from flask import jsonify


def ok(data=None, msg: str = "ok"):
    """成功响应包装。

    参数：data — 业务数据（dict/list/None）
          msg — 提示信息
    返回：Flask Response
    """
    return jsonify({"code": 0, "data": data, "msg": msg})


def fail(msg: str = "操作失败", code: int = 400, data=None):
    """失败响应包装（HTTP 状态码与业务 code 分离：HTTP 恒 200 由前端统一处理，
    或按需传入 HTTP 状态——本项目约定 API 层统一 200 + body.code 区分）。"""
    return jsonify({"code": code, "data": data, "msg": msg})


class ApiError(Exception):
    """业务异常基类：api 层 raise，common.py 全局捕获转 JSON。

    属性：message — 中文错误信息
          code — 业务错误码
          http_status — HTTP 状态码（鉴权类用 401 让 axios 拦截器跳登录）
    """

    def __init__(self, message: str, code: int = 400, http_status: int = 200):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


class NotFoundError(ApiError):
    """资源不存在。"""

    def __init__(self, message: str = "资源不存在"):
        super().__init__(message, code=404, http_status=200)


class UnauthorizedError(ApiError):
    """未登录/登录失效。"""

    def __init__(self, message: str = "请先登录"):
        super().__init__(message, code=401, http_status=401)


class LLMNotConfiguredError(ApiError):
    """未配置大模型：AI 功能降级引导（前端提示去设置页），不视为系统错误。"""

    def __init__(self, message: str = "请先在设置中配置大模型后再使用 AI 功能"):
        super().__init__(message, code=1001, http_status=200)


class CookieInvalidError(ApiError):
    """抖音 Cookie 失效：中止采集并提示重新配置登录态。"""

    def __init__(self, message: str = "抖音登录已失效，请在设置中重新配置登录态"):
        super().__init__(message, code=1002, http_status=200)
