# -*- coding: utf-8 -*-
"""2.10 AI 可读导出测试（llms.txt + JSON-LD 双格式 + 姊妹文件）。

2.6 引用跳转为前端纯函数（build+浏览器手工覆盖）；后端 sources.ts_ms 已有 qa 测试覆盖。
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime

import app as app_pkg
from app.extensions import db
from app.models import VideoCard


def test_export_ai_readable_zip(client, tmp_path, monkeypatch):
    """zip 含 llms.txt/knowledge.jsonld/ai/ 姊妹文件；内容结构正确。"""
    import app.utils.paths as upaths
    from app.services import export_service

    monkeypatch.setattr(upaths, "EXPORTS_DIR", tmp_path)  # export_path 消费点跟随
    with app_pkg._current_app.app_context():
        v = VideoCard(user_id=1, platform="bilibili", aweme_id="BV1airead01",
                      title="AI 可读测试", video_url="https://b23.tv/ai",
                      desc_text="文案内容", subtitle_text="转写内容",
                      ai_keywords='["RAG", "导出"]',
                      publish_time=datetime(2026, 1, 2),
                      knowledge_state="normal")
        db.session.add(v)
        db.session.commit()
        vid = v.id
    try:
        result = export_service.export_ai_readable(None)
        zpath = tmp_path / result["filename"]
        assert zpath.exists()
        with zipfile.ZipFile(zpath) as zf:
            names = zf.namelist()
            assert "llms.txt" in names
            assert "knowledge.jsonld" in names
            assert "ai/bilibili_BV1airead01.txt" in names
            assert "ai/bilibili_BV1airead01.json" in names
            llms = zf.read("llms.txt").decode("utf-8")
            assert "AI 可读测试" in llms and "bilibili:BV1airead01" in llms
            ld = json.loads(zf.read("knowledge.jsonld"))
            assert ld["@type"] == "ItemList"
            assert ld["itemListElement"][0]["identifier"] == "bilibili:BV1airead01"
            full = zf.read("ai/bilibili_BV1airead01.txt").decode("utf-8")
            assert "【文案】文案内容" in full and "【转写】转写内容" in full
    finally:
        with app_pkg._current_app.app_context():
            db.session.delete(db.session.get(VideoCard, vid))
            db.session.commit()


def test_ai_readable_endpoint(client, tmp_path, monkeypatch):
    """POST /api/export/ai-readable 返回 filename 且下载链路可取。"""
    import app.utils.paths as upaths

    monkeypatch.setattr(upaths, "EXPORTS_DIR", tmp_path)
    r = client.post("/api/export/ai-readable", json={}).get_json()
    assert r["code"] == 0, r
    assert r["data"]["filename"].startswith("vkb_ai_readable_")
    assert (tmp_path / r["data"]["filename"]).exists()
