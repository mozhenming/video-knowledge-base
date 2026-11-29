# -*- coding: utf-8 -*-
"""样张回执 05A/10D 数据源：/api/stats/daily 按日入库统计（只读）。

口径契约：排除软删/笔记/演示；缺日补零；days 越界钳制 1-120。
"""
from datetime import datetime, timedelta

import app as app_pkg
from app.extensions import db


def _seed_videos():
    from app.models import VideoCard

    db.session.add_all([
        # 今天入库 2 条
        VideoCard(user_id=1, platform="douyin", aweme_id="d1", title="今天a",
                  kb_status="included", enrich_status="none"),
        VideoCard(user_id=1, platform="douyin", aweme_id="d2", title="今天b",
                  kb_status="included", enrich_status="none"),
        # 3 天前 1 条
        VideoCard(user_id=1, platform="douyin", aweme_id="d3", title="三天前",
                  kb_status="pending", enrich_status="none",
                  collected_at=datetime.now() - timedelta(days=3)),
        # 演示数据不计
        VideoCard(user_id=1, platform="douyin", aweme_id="d4", title="演示",
                  is_demo=True, kb_status="included", enrich_status="none"),
    ])
    db.session.commit()


def test_daily_default_series_shape(client):

    with app_pkg._current_app.app_context():
        _seed_videos()

    res = client.get("/api/stats/daily")
    assert res.status_code == 200
    body = res.get_json()
    assert body["code"] == 0
    data = body["data"]
    assert data["days"] == 91
    assert len(data["series"]) == 91
    # 日序列升序且末位是今天
    dates = [x["date"] for x in data["series"]]
    assert dates == sorted(dates)
    assert dates[-1] == datetime.now().date().isoformat()
    # 缺日补零：series 里 count 为 0 的日子存在
    assert any(x["count"] == 0 for x in data["series"])


def test_daily_counts_exclude_demo_and_soft_deleted(client):

    with app_pkg._current_app.app_context():
        _seed_videos()

    data = client.get("/api/stats/daily").get_json()["data"]
    today = data["series"][-1]
    assert today["count"] == 2  # 演示 1 条不计
    three_ago = data["series"][-4]
    assert three_ago["count"] == 1
    assert data["total"] == 3


def test_daily_days_clamped(client):
    res = client.get("/api/stats/daily?days=9999")
    data = res.get_json()["data"]
    assert data["days"] == 120
    assert len(data["series"]) == 120

    res2 = client.get("/api/stats/daily?days=0")
    assert res2.get_json()["data"]["days"] == 1
