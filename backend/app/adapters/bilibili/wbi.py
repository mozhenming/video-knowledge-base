# -*- coding: utf-8 -*-
"""
B站 WBI 签名（纯 Python）

职责：对需要 WBI 鉴权的 B站 Web 接口（如 AI 视频总结、新版播放器字幕）做
     w_rid/wts 签名。算法出处：bilibili-API-collect（SocialSisterYi）公开文档。
为什么不引第三方库：核心只有一张重排表 + md5，约 40 行；nemo2011/bilibili-api
     依赖较重，本项目只要签名这一小块。
"""
from __future__ import annotations

import hashlib
import time
from functools import lru_cache
from urllib.parse import urlencode

# 固定重排表（bilibili-API-collect docs/misc/sign/wbi.html）
_MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

# 签名参数中需要剔除的字符（官方文档：排除 !'()* 字符）
_FILTER_CHARS = "!'()*"


def _mixin_key(img_key: str, sub_key: str) -> str:
    """img_key + sub_key 按重排表取前 32 位得到 mixin_key。"""
    raw = img_key + sub_key
    return "".join(raw[i] for i in _MIXIN_KEY_ENC_TAB)[:32]


def sign_wbi(params: dict, img_key: str, sub_key: str) -> dict:
    """对参数做 WBI 签名：加 wts，按 key 排序 urlencode 后 md5 得 w_rid。

    返回：已加 wts/w_rid 的新参数字典（可直接拼 query）。
    """
    signed = dict(params)
    signed["wts"] = int(time.time())
    # 值过滤：去 !'()* 字符（官方文档要求）
    cleaned = {}
    for k, v in signed.items():
        cleaned[k] = "".join(ch for ch in str(v) if ch not in _FILTER_CHARS)
    query = urlencode(sorted(cleaned.items()))
    signed["w_rid"] = hashlib.md5((query + _mixin_key(img_key, sub_key)).encode()).hexdigest()
    return signed


class WbiKeys:
    """WBI 密钥持有者（img/sub key 从 nav 接口获取，缓存一段时间）。"""

    _cache: dict = {"keys": None, "ts": 0.0}
    TTL = 3600 * 12  # 官方约一天轮换，半天缓存足够

    @classmethod
    def invalidate(cls) -> None:
        """强制失效缓存（1.7 自愈：-352/-412 风控或跨日轮换后重取）。"""
        cls._cache = {"keys": None, "ts": 0.0}

    @classmethod
    def get(cls, fetch_nav) -> tuple[str, str] | None:
        """取当前 WBI 密钥（带缓存）。fetch_nav: () -> dict（nav 接口 data）。"""
        now = time.time()
        if cls._cache["keys"] and now - cls._cache["ts"] < cls.TTL:
            return cls._cache["keys"]
        data = fetch_nav()
        if not data:
            return None
        wbi = data.get("wbi_img") or {}
        img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        if not img or not sub:
            return None
        cls._cache = {"keys": (img, sub), "ts": now}
        return cls._cache["keys"]
