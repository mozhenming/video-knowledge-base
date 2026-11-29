# -*- coding: utf-8 -*-
"""第二轮采集扩展回归：B站分P/合集多集展开 + 抖音图文笔记（图集）。

覆盖（2026-11 用户实测缺陷修复）：
- B站 view 的 pages（分P）/ ugc_season（合集）→ 逐集 RawVideo：
  extra 契约（part/part_title/season_title/total_parts/parent_bvid）齐全，
  title 拼法「主标题 - P{序} {集标题}」（截 80），单集行为不回归
- 单条入库多集逐集 upsert：msg 带「共 N 集，入库 X 集」，同归一个项目
- 抖音图文（images 图集、无 video.play_addr）：collect_single 不抛、
  extra.images ≤9 张、无下载（download_video 不被调用）、
  subtitle_text 留空、duration_ms 留 None（后端不造值）
"""
from __future__ import annotations

import asyncio

import app as app_pkg
import pytest
from app.extensions import db
from app.models import Project, VideoCard


# ---- B站 mock view 响应 ----

_VIEW_PAGES = {
    "bvid": "BV1xx411c7mD",
    "aid": 1001,
    "cid": 111,
    "title": "合集测试主标题",
    "desc": "主简介",
    "owner": {"mid": 42, "name": "测试UP"},
    "pic": "http://example.com/cover.jpg",
    "duration": 300,
    "pubdate": 1700000000,
    "stat": {"view": 100, "like": 10, "favorite": 5, "reply": 2, "share": 1},
    "pages": [
        {"cid": 111, "page": 1, "part": "开端", "duration": 100},
        {"cid": 222, "page": 2, "part": "发展", "duration": 120},
        {"cid": 333, "page": 3, "part": "结局", "duration": 80},
    ],
}

_VIEW_SEASON = {
    "bvid": "BV1aa1111aaa",
    "aid": 2001,
    "cid": 211,
    "title": "合集主集标题",
    "desc": "主简介",
    "owner": {"mid": 42, "name": "测试UP"},
    "pic": "http://example.com/cover2.jpg",
    "duration": 200,
    "pubdate": 1700000000,
    "stat": {"view": 50, "like": 5, "favorite": 3, "reply": 1, "share": 1},
    "ugc_season": {
        "id": 900,
        "title": "科幻合集",
        "episodes": [
            {
                "aid": 2001,
                "bvid": "BV1aa1111aaa",
                "title": "合集第1集",
                "arc": {
                    "title": "合集第1集", "desc": "集1简介", "pic": "http://example.com/e1.jpg",
                    "pubdate": 1700000000,
                    "owner": {"mid": 42, "name": "测试UP"},
                    "stat": {"view": 50, "like": 5, "favorite": 3, "reply": 1, "share": 1},
                },
                "page": {"cid": 211, "part": "合集第1集", "duration": 200},
            },
            {
                "aid": 2002,
                "bvid": "BV1bb2222bbb",
                "title": "合集第2集",
                "arc": {
                    "title": "合集第2集", "desc": "集2简介", "pic": "http://example.com/e2.jpg",
                    "pubdate": 1700001000,
                    "owner": {"mid": 42, "name": "测试UP"},
                    "stat": {"view": 60, "like": 6, "favorite": 4, "reply": 2, "share": 1},
                },
                "page": {"cid": 222, "part": "合集第2集", "duration": 180},
            },
        ],
    },
}

_VIEW_SINGLE = {
    "bvid": "BV1ss3333sss",
    "aid": 3001,
    "cid": 311,
    "title": "普通单集视频",
    "desc": "单集简介",
    "owner": {"mid": 42, "name": "测试UP"},
    "pic": "http://example.com/cover3.jpg",
    "duration": 60,
    "pubdate": 1700000000,
    "stat": {"view": 10, "like": 1, "favorite": 1, "reply": 0, "share": 0},
    "pages": [
        {"cid": 311, "page": 1, "part": "普通单集视频", "duration": 60},
    ],
}


def _fake_client(view_data: dict):
    """B站客户端替身：_get 直接返回 mock view data（不触网）。"""
    from app.adapters.bilibili.client import BilibiliClient

    class _Fake(BilibiliClient):
        def _get(self, path, params=None, timeout=15.0, allow_codes=(-101,)):
            return view_data

    return _Fake(cookie="")


# ---- B站分P（pages）展开 ----


def test_bili_pages_expand_to_three_raws():
    """pages 3 项 → 3 个 RawVideo：主视频照旧 + 2 个分P独立身份证。"""
    from app.adapters.bilibili.client import _raws_from_view

    raws = _raws_from_view(_VIEW_PAGES)
    assert len(raws) == 3
    assert raws[0].aweme_id == "BV1xx411c7mD", "主视频 aweme_id 照旧（bvid）"
    assert raws[0].title == "合集测试主标题", "主视频 title 照旧不拼"
    assert raws[1].aweme_id == "BV1xx411c7mD_p2"
    assert raws[2].aweme_id == "BV1xx411c7mD_p3"
    assert raws[1].title == "合集测试主标题 - P2 发展"
    assert raws[2].title == "合集测试主标题 - P3 结局"
    assert raws[1].duration_ms == 120000, "分P 时长取该 P 的 duration"
    assert "?p=2" in raws[1].video_url


def test_bili_pages_extra_contract_fields():
    """每集 extra 五键契约齐全（part/part_title/season_title/total_parts/parent_bvid）。"""
    from app.adapters.bilibili.client import _raws_from_view

    raws = _raws_from_view(_VIEW_PAGES)
    for raw in raws:
        ex = raw.extra
        assert ex["parent_bvid"] == "BV1xx411c7mD"
        assert ex["total_parts"] == 3
        assert ex["season_title"] == ""  # 纯分P无合集名
        assert ex["part"].startswith("P")
        assert ex["part_title"]
    assert raws[0].extra["part"] == "P1" and raws[0].extra["part_title"] == "开端"
    assert raws[1].extra["part"] == "P2" and raws[1].extra["part_title"] == "发展"
    assert raws[2].extra["part"] == "P3" and raws[2].extra["part_title"] == "结局"


def test_bili_part_title_truncated_to_80():
    """分集 title 拼法截断 80 字符（超长集标题不撑爆字段）。"""
    from app.adapters.bilibili.client import _raws_from_view

    data = dict(_VIEW_PAGES)
    data["pages"] = [
        {"cid": 111, "page": 1, "part": "A", "duration": 10},
        {"cid": 222, "page": 2, "part": "长" * 120, "duration": 10},
    ]
    raws = _raws_from_view(data)
    assert len(raws[1].title) <= 80


# ---- B站合集（ugc_season）展开 ----


def test_bili_ugc_season_expand_episodes():
    """ugc_season 2 集 → 2 个 RawVideo（主视频在 episodes 内，去重后主 + 1 集）。"""
    from app.adapters.bilibili.client import _raws_from_view

    raws = _raws_from_view(_VIEW_SEASON)
    assert len(raws) == 2
    assert raws[0].aweme_id == "BV1aa1111aaa" and raws[0].title == "合集主集标题"
    ep = raws[1]
    assert ep.aweme_id == "BV1bb2222bbb", "合集集数用各集独立 bvid"
    assert ep.title == "合集主集标题 - P2 合集第2集"
    assert ep.video_url == "https://www.bilibili.com/video/BV1bb2222bbb"
    assert ep.desc_text == "集2简介"
    assert ep.extra["part"] == "P2"
    assert ep.extra["part_title"] == "合集第2集"
    assert ep.extra["season_title"] == "科幻合集"
    assert ep.extra["total_parts"] == 2
    assert ep.extra["parent_bvid"] == "BV1aa1111aaa"


def test_bili_season_main_extra_contract():
    """主视频 extra 合集归属优先：part=P1（合集内集序）+ season_title。"""
    from app.adapters.bilibili.client import _raws_from_view

    raws = _raws_from_view(_VIEW_SEASON)
    ex = raws[0].extra
    assert ex["part"] == "P1" and ex["part_title"] == "合集第1集"
    assert ex["season_title"] == "科幻合集"
    assert ex["total_parts"] == 2
    assert ex["parent_bvid"] == "BV1aa1111aaa"


# ---- 单集兼容（不回归） ----


def test_bili_single_video_unchanged():
    """无多分P/无合集 → 单元素列表，extra 不加契约（旧行为不回归）。"""
    from app.adapters.bilibili.client import _raws_from_view

    raws = _raws_from_view(_VIEW_SINGLE)
    assert len(raws) == 1
    assert raws[0].aweme_id == "BV1ss3333sss"
    assert raws[0].title == "普通单集视频"
    assert "part" not in raws[0].extra


def test_bili_get_video_detail_compat_signature():
    """旧接口 get_video_detail 仍返回单个 RawVideo|None（list[0] 包装）。"""
    fake = _fake_client(_VIEW_PAGES)
    raw = asyncio.run(fake.get_video_detail("BV1xx411c7mD"))
    assert raw is not None and raw.aweme_id == "BV1xx411c7mD", "旧签名兼容返回主视频"

    multi = asyncio.run(fake.get_video_detail_multi("BV1xx411c7mD"))
    assert len(multi) == 3, "新接口返回多集列表"

    empty = asyncio.run(fake.get_video_detail_multi("不是链接"))
    assert empty == [], "无法识别的 vid 返回空列表"


# ---- 真实 API 形态回归（2026-11-09 浏览器实测抓出） ----


def test_bili_ugc_season_sections_nested():
    """ugc_season 真实形态：集数嵌在 sections[].episodes[]（顶层 episodes 只是
    兼容旧形态）——两种结构都必须展开，主视频也要带合集契约。"""
    from app.adapters.bilibili.client import _raws_from_view

    nested = dict(_VIEW_SEASON)
    nested["ugc_season"] = {
        "title": "科幻合集",
        "sections": [
            {"title": "正片", "episodes": _VIEW_SEASON["ugc_season"]["episodes"]},
        ],
    }
    raws = _raws_from_view(nested)
    assert len(raws) == 2, "sections 嵌套形态必须与扁平形态同样展开"
    assert raws[0].aweme_id == "BV1aa1111aaa"
    assert raws[0].extra["season_title"] == "科幻合集", "主视频也要带合集契约"
    assert raws[1].aweme_id == "BV1bb2222bbb"
    assert raws[1].extra["total_parts"] == 2
    assert raws[1].extra["part"] == "P2"


# ---- 单条入库：多集逐集 upsert ----


class _FakeBiliMulti:
    """imports 用 B站客户端替身：get_video_detail_multi 返回 3 集（不触网）。"""

    def __init__(self, cookie=""):
        pass

    async def get_video_detail_multi(self, url):
        from app.adapters.bilibili.client import _raws_from_view

        return _raws_from_view(_VIEW_PAGES)

    async def get_ai_summary(self, vid):
        return ""

    async def get_subtitle_segments(self, vid):
        return [{"text": "主视频字幕", "start_ms": 0, "end_ms": 1000}]


class _FakeBiliSingle:
    """只有旧接口的替身（模拟旧客户端/测试替身：无 get_video_detail_multi）。"""

    def __init__(self, cookie=""):
        pass

    async def get_video_detail(self, url):
        from app.adapters.bilibili.client import _raws_from_view

        return _raws_from_view(_VIEW_SINGLE)[0]

    async def get_ai_summary(self, vid):
        return ""

    async def get_subtitle_segments(self, vid):
        return []


def test_import_bili_multi_upserts_all_parts(client, monkeypatch):
    """单条入库分P 3 集：逐集入库同项目，msg 带「共 3 集，入库 3 集」。"""
    from app.api import imports as imports_mod
    from app.services import cover_util

    monkeypatch.setattr(imports_mod, "BilibiliClient", _FakeBiliMulti)
    monkeypatch.setattr(cover_util, "ensure_cover", lambda raw: "covers/mock.jpg")
    r = client.post("/api/imports/single",
                    json={"url": "https://www.bilibili.com/video/BV1xx411c7mD"}).get_json()
    assert r["code"] == 0, r
    assert "共 3 集" in r["msg"] and "入库 3 集" in r["msg"]
    assert r["data"]["total_parts"] == 3
    with app_pkg._current_app.app_context():
        cards = VideoCard.query.filter_by(platform="bilibili").all()
        assert len(cards) == 3, "3 集必须全部入库（此前只抓 1 集）"
        pids = {c.project_id for c in cards}
        assert len(pids) == 1 and None not in pids, "各集归同一个项目"
        proj = db.session.get(Project, pids.pop())
        assert proj is not None and proj.name == "B站单条入库"
        by_id = {c.aweme_id: c for c in cards}
        assert set(by_id) == {"BV1xx411c7mD", "BV1xx411c7mD_p2", "BV1xx411c7mD_p3"}
        # extra 契约落 ai_extra（前端展示分P/合集归属）
        import json as _json

        ex = _json.loads(by_id["BV1xx411c7mD_p2"].ai_extra or "{}")
        assert ex["part"] == "P2" and ex["parent_bvid"] == "BV1xx411c7mD"
        assert ex["total_parts"] == 3


def test_import_bili_single_legacy_client_compat(client, monkeypatch):
    """旧客户端（无 get_video_detail_multi）走包装分支：单集行为不回归。"""
    from app.api import imports as imports_mod
    from app.services import cover_util

    monkeypatch.setattr(imports_mod, "BilibiliClient", _FakeBiliSingle)
    monkeypatch.setattr(cover_util, "ensure_cover", lambda raw: "covers/mock.jpg")
    r = client.post("/api/imports/single",
                    json={"url": "https://www.bilibili.com/video/BV1ss3333sss"}).get_json()
    assert r["code"] == 0, r
    assert "已入库" in r["msg"] and "共" not in r["msg"], "单集 msg 保持原文案"
    assert r["data"]["total_parts"] == 1
    with app_pkg._current_app.app_context():
        assert VideoCard.query.filter_by(platform="bilibili").count() == 1


# ---- 详情 API 透出 extra（徽标数据源，2026-11-09 浏览器实测回归） ----


def test_detail_api_exposes_extra_contract(client):
    """详情 payload 必须带 extra 整体——前端 seasonInfo 徽标读
    extra.season_title/part/total_parts，此前只透出 chapters 等子字段，
    三键全空 → 徽标恒不显示。"""
    import json as _json

    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="bilibili", aweme_id="BV1badge0001",
                      title="徽标测试",
                      ai_extra=_json.dumps({"part": "P2", "part_title": "集名",
                                            "season_title": "测试合集", "total_parts": 5,
                                            "parent_bvid": "BV1badge0001"}))
        db.session.add(v)
        db.session.commit()
        vid = v.id
    r = client.get(f"/api/videos/{vid}").get_json()
    assert r["code"] == 0
    ex = r["data"].get("extra") or {}
    assert ex.get("season_title") == "测试合集", "详情必须透出 extra（徽标数据源）"
    assert ex.get("part") == "P2" and ex.get("total_parts") == 5


# ---- 抖音图文笔记（图集） ----

_GALLERY_ID = "7123456789012345678"
_GALLERY_DETAIL = {
    "aweme_id": _GALLERY_ID,
    "desc": "图文正文#标签",
    "author": {"nickname": "作者", "sec_uid": "sec", "uid": "u1"},
    "images": [
        {"url_list": ["http://example.com/img1.jpg", "http://example.com/img1b.jpg"]},
        {"url_list": ["http://example.com/img2.jpg"]},
    ],
    "statistics": {"digg_count": 3},
    "create_time": 1700000000,
}


def test_douyin_gallery_collect_single(client, monkeypatch):
    """图文（2 图无 play_addr）：collect_single 不抛、extra.images 正确、零下载零转写。"""
    from app.services import douyin_ai_summary, douyin_collector

    calls = {"download": 0, "transcribe": 0}

    def _no_download(video_url, dest):
        calls["download"] += 1
        raise AssertionError("图集无播放地址，不应触发下载")

    def _no_transcribe(path):
        calls["transcribe"] += 1
        return "不该转写"

    monkeypatch.setattr(douyin_collector, "_fetch_detail_api",
                        lambda aweme_id, cookie: dict(_GALLERY_DETAIL))
    monkeypatch.setattr(douyin_collector, "download_video", _no_download)
    monkeypatch.setattr(douyin_collector, "transcribe_audio", _no_transcribe)
    monkeypatch.setattr(douyin_ai_summary, "fetch_ai_summary",
                        lambda *a, **k: "")  # 防真起浏览器抓「章节要点」

    from app.services.video_store import platform_dir

    with app_pkg._current_app.app_context():
        result = douyin_collector.collect_single(
            f"https://www.douyin.com/note/{_GALLERY_ID}",
            platform_dir("douyin", "图集测试"),
            ai_level="basic", fetch_transcript=True, mode="extract_only",
        )
    raw = result["raw"]
    assert raw.aweme_id == _GALLERY_ID
    assert raw.extra["images"] == ["http://example.com/img1.jpg",
                                   "http://example.com/img2.jpg"]
    assert raw.desc_text == "图文正文#标签", "图文正文=desc 入库"
    assert not raw.subtitle_text, "图集无语音，subtitle_text 留空"
    assert raw.duration_ms is None, "后端不造时长（前端显示 —）"
    assert "/note/" in raw.video_url, "图集页面链接是 /note/ 形态"
    assert raw.cover_remote_url == "http://example.com/img1.jpg", "封面取首图"
    assert calls["download"] == 0 and calls["transcribe"] == 0
    assert result["video_path"] is None, "图集不落视频文件"


def test_douyin_gallery_images_capped_at_nine():
    """images 超 9 张只取前 9（契约上限）。"""
    from app.adapters.douyin import mapper

    item = {
        "aweme_id": "7123456789012345679",
        "desc": "很多图",
        "author": {"nickname": "作者", "sec_uid": "s"},
        "images": [{"url_list": [f"http://example.com/g{i}.jpg"]} for i in range(12)],
    }
    raw = mapper.parse_detail(item)
    assert raw is not None
    assert len(raw.extra["images"]) == 9
    assert raw.extra["images"][0] == "http://example.com/g0.jpg"


def test_douyin_gallery_mapper_fields(client):
    """mapper.parse_detail 对 images 形态通用字段提取照常（aweme_id/desc/author）。"""
    from app.adapters.douyin import mapper

    raw = mapper.parse_detail(_GALLERY_DETAIL)
    assert raw is not None
    assert raw.aweme_id == _GALLERY_ID
    assert raw.desc_text == "图文正文#标签"
    assert raw.author_nickname == "作者"
    assert raw.duration_ms is None
    assert "/note/" in raw.video_url
    assert raw.extra["images"] == ["http://example.com/img1.jpg",
                                   "http://example.com/img2.jpg"]


def test_douyin_note_url_extracts_aweme_id():
    """URL 链路：/note/ 形态提取 aweme_id（与 /video/ 同正则）。"""
    from app.services.douyin_collector import extract_aweme_id, extract_url

    url = f"https://www.douyin.com/note/{_GALLERY_ID}"
    assert extract_url(url) == url
    assert extract_aweme_id(url) == _GALLERY_ID

def test_gallery_with_play_addr_placeholder_still_gallery(client, monkeypatch):
    """T51.2 实测回归（bug③）：真实图文的 video.play_addr 有动效占位 URL——
    有图即图集，不得误走下载（此前 not play_urls 判定被占位骗过）。"""
    from app.services import cover_util, douyin_collector

    detail = {
        "aweme_id": "7123456789012347777", "desc": "占位图集",
        "images": [{"url_list": ["http://img/1.jpg"]}, {"url_list": ["http://img/2.jpg"]}],
        "video": {"play_addr": {"url_list": ["http://placeholder/effect.mp3"]}},
        "statistics": {}, "author": {"nickname": "图主"},
    }
    monkeypatch.setattr(douyin_collector, "_resolve_detail", lambda aid, cookie: detail)
    monkeypatch.setattr(cover_util, "ensure_cover", lambda raw: "covers/x.jpg")
    called = {}
    monkeypatch.setattr(douyin_collector, "download_video", lambda *a, **k: called.setdefault("dl", True))
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        result = douyin_collector.collect_single("https://www.douyin.com/note/7123456789012347777", __import__("pathlib").Path(td))
    raw = result["raw"]
    ex = raw.extra or {}
    assert ex.get("images") == ["http://img/1.jpg", "http://img/2.jpg"]
    assert raw.video_url.endswith("/note/7123456789012347777"), "图集链接必须 /note/"
    assert not called.get("dl"), "图集绝不能触发下载"
