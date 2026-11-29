# -*- coding: utf-8 -*-
"""第一轮 A 组回归：D6 口令/收藏夹形态路由。

覆盖：
- 白名单补收藏夹形态（/collection/、/favorite/、fid/collection_id——对照 f2
  utils.py 的 _DOUYIN_MIX_URL_PATTERN = collection/([^/?]*)）
- 整段分享文案「##口令##[抖音口令]」：提取口令码→展开短链→判最终形态
- 命中收藏夹形态 → 路由整夹采集（建 CollectTask），不再报「无法解析」
真实样本 ID（测试夹具，发行构建脱敏）：收藏夹 7688934224765835017 / 7688936142011406106，
口令 0fStvtxUeb9 / TjNxZ7DUeb9。
"""
from __future__ import annotations

import app as app_pkg
from app.api import imports as imports_mod
from app.extensions import db
from app.models import CollectTask

# 真实样本（用户测试资料：手机分享收藏夹口令）
_REAL_FOLDER_ID = "7688934224765835017"
_REAL_FOLDER_ID_2 = "7688936142011406106"
_REAL_PASSCODE = "0fStvtxUeb9"
_REAL_PASSCODE_2 = "TjNxZ7DUeb9"
_REAL_SHARE_TEXT = (
    "【饭海星】长按复制此条消息，打开抖音查看精彩内容"
    f"##{_REAL_PASSCODE}##[抖音口令]"
)


# ---- 形态判定（白名单） ----


def test_d6_classify_video_and_collection_forms():
    """D6：单视频三形态照旧识别；收藏夹三形态（collection/favorite/fid）新纳入。"""
    f = imports_mod._classify_douyin_target
    assert f("https://www.douyin.com/video/7689864800491157864") == ("video", "7689864800491157864")
    assert f("https://www.douyin.com/note/123") == ("video", "123")
    assert f("https://www.douyin.com/user/self?modal_id=456") == ("video", "456")
    # f2 _DOUYIN_MIX_URL_PATTERN 同款 collection 形态 + App 分享 favorite/fid 形态
    assert f("https://www.douyin.com/collection/7360898383181809676") == \
        ("collection", "7360898383181809676")
    assert f("https://www.douyin.com/favorite/7688936142011406106") == \
        ("collection", "7688936142011406106")
    assert f("https://www.douyin.com/user/self?fid=7688934224765835017") == \
        ("collection", "7688934224765835017")
    assert f("https://www.douyin.com/user/MS4wLjABAAAA/x") == ("unknown", "")


def test_d6_video_form_wins_over_collection_when_both_present():
    """形态判定：单视频优先（modal_id 语义与旧白名单一致）。"""
    f = imports_mod._classify_douyin_target
    assert f("https://www.douyin.com/collection/1?modal_id=2") == ("video", "2")


# ---- 口令/短链展开与路由 ----


def test_d6_passcode_share_resolves_to_collection(monkeypatch):
    """D6：整段口令分享文案 → 提取口令码 → 展开 → 收藏夹形态。"""
    monkeypatch.setattr(
        imports_mod, "_expand_douyin_short",
        lambda s: f"https://www.douyin.com/collection/{_REAL_FOLDER_ID}",
    )
    kind, rid, final, code = imports_mod._resolve_douyin_share(_REAL_SHARE_TEXT)
    assert code == _REAL_PASSCODE
    assert kind == "collection"
    assert rid == _REAL_FOLDER_ID


def test_d6_passcode_share_resolves_to_video(monkeypatch):
    """D6：口令展开后是视频页 → 走单条入库形态（kind=video）。"""
    monkeypatch.setattr(
        imports_mod, "_expand_douyin_short",
        lambda s: "https://www.douyin.com/video/7689864800491157864",
    )
    kind, rid, final, code = imports_mod._resolve_douyin_share(_REAL_SHARE_TEXT)
    assert kind == "video" and rid == "7689864800491157864"


def test_d6_short_link_text_resolves(monkeypatch):
    """D6：文本里带 v.douyin.com 短链（非口令）同样展开判形态。"""
    monkeypatch.setattr(
        imports_mod, "_expand_douyin_short",
        lambda s: f"https://www.douyin.com/collection/{_REAL_FOLDER_ID_2}",
    )
    text = "看这个收藏夹 https://v.douyin.com/TjNxZ7DUeb9/ 复制此链接，打开Dou音搜索"
    kind, rid, _final, _code = imports_mod._resolve_douyin_share(text)
    assert kind == "collection" and rid == _REAL_FOLDER_ID_2


def test_d6_unresolvable_gives_guidance_not_quiet_fail(client, monkeypatch):
    """D6：展不开/未知形态给可行动引导（不再干巴巴「无法解析」）。"""
    monkeypatch.setattr(imports_mod, "_expand_douyin_short", lambda s: "")
    r = client.post("/api/imports/single", json={"url": _REAL_SHARE_TEXT}).get_json()
    assert r["code"] == 1002
    assert "复制链接" in r["msg"] and "发起采集" in r["msg"]


def test_d6_collection_share_routes_to_collect_task(client, monkeypatch):
    """D6 端到端：口令分享命中收藏夹 → 建采集任务并启动整夹采集（不再报无法解析）。"""
    launched: list[int] = []
    monkeypatch.setattr(
        imports_mod, "_expand_douyin_short",
        lambda s: f"https://www.douyin.com/collection/{_REAL_FOLDER_ID}",
    )
    monkeypatch.setattr(imports_mod, "_launch_collect",
                        lambda task_id, ai_level: launched.append(task_id))

    r = client.post("/api/imports/single", json={"url": _REAL_SHARE_TEXT}).get_json()
    try:
        assert r["code"] == 0, r
        assert r["data"]["routed"] == "collect"
        assert r["data"]["collects_id"] == _REAL_FOLDER_ID
        assert launched == [r["data"]["task_id"]], "应后台启动整夹采集状态机"
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, r["data"]["task_id"])
            assert t is not None and t.target_name == _REAL_FOLDER_ID
            assert t.status == "pending"
    finally:
        with app_pkg._current_app.app_context():
            t = db.session.get(CollectTask, r["data"]["task_id"])
            if t is not None:
                db.session.delete(t)
                db.session.commit()


def test_d6_demo_mode_blocks_collect_route(client, monkeypatch):
    """D6：演示模式不发起真实采集（与 api/tasks 口径一致）。"""
    from app.services import mode_service

    monkeypatch.setattr(
        imports_mod, "_expand_douyin_short",
        lambda s: f"https://www.douyin.com/collection/{_REAL_FOLDER_ID}",
    )
    monkeypatch.setattr(mode_service, "is_demo_mode", lambda: True)
    r = client.post("/api/imports/single", json={"url": _REAL_SHARE_TEXT}).get_json()
    assert r["code"] == 403
    assert "演示模式" in r["msg"]
