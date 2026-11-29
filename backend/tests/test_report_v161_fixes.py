# -*- coding: utf-8 -*-
"""v1.6.1 子代理测试报告修复回归（属实项的后端可测面）。

覆盖（对应报告编号）：
- #10  ytsearch 伪协议放行（YouTube 站内搜索通道此前必挂）+ 其他协议仍拒绝
- #16  brief_desc 去话题标签后再去重（不再「标题。标题 #…」）
- #17  docsum- 前缀会话不进问答历史列表
- #22  搜索记录 direction 落库（此前恒 None）
- #27  changelog 解析器识别 vX.Y.Z（date）格式 + 内置兜底含 v1.6.1
- #29  文案链路逐级 reason（对象形态契约 + 旧数据按级兜底文案）
- #4   flow_health_check 人类可读报告（保留 graph 等旧字段）
- #6   统计桶互斥分解、排除演示/软删（加总=总数）
- #11  list_folders 未分类虚拟节点 + videos_by_folder(path="未分类")
"""
from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

import app as app_pkg
from app.extensions import db


# ---- #16 brief_desc ----

def test_brief_desc_no_title_dup_with_topics(client):
    """desc 是「标题 #话题…」整串时不再拼出「标题。标题 #话题…」。"""
    from app.models.video import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id="rd1",
                  title="14款 AI Agent 大比拼 #AI #Agent",
                  desc_text="14款 AI Agent 大比拼 #AI #Agent #教程")
    d = v.brief_desc
    assert d.count("14款 AI Agent 大比拼") == 1


def test_brief_desc_keeps_real_extra_text(client):
    """正文确有额外内容（去话题后非重复）时仍保留展示。"""
    from app.models.video import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id="rd2",
                  title="标题甲 #tag", desc_text="标题甲 #tag 这才是真正的正文内容")
    assert "这才是真正的正文内容" in v.brief_desc


# ---- #10 ytsearch 白名单 ----

def test_ytsearch_passes_url_guard(client, monkeypatch):
    """ytsearch 伪协议放行——整条 YouTube 站内搜索通道此前被 http(s) 白名单拒死。"""
    from app.adapters.youtube.client import YoutubeClient

    class _Proc:
        returncode = 0

        async def communicate(self):
            return (b'{"id":"abc123","title":"T","description":"D"}\n', b"")

    async def _fake_exec(*a, **k):
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    rows = asyncio.run(YoutubeClient().search_posts("AI 教程 含空格", count=1))
    assert rows and rows[0].aweme_id == "abc123"


def test_other_scheme_still_rejected(client):
    """非 http(s)/ytsearch 的 URL 仍被拒绝（注入防御不放宽）。"""
    from app.adapters.youtube.client import YoutubeClient

    with pytest.raises(RuntimeError, match="链接格式非法"):
        asyncio.run(YoutubeClient()._dump_json("ftp://example.com/x"))


# ---- #22 方向列落库 ----

def test_search_record_direction_persisted(client):
    """_save_record 写 direction 后可查（前端记录表「方向」列的数据源契约）。"""
    from app.models.record import SearchRecord
    from app.services import search_pipeline as sp

    sp._save_record("找Agent教程", "sess-dir-test", clarify_round=0,
                    keywords=["k1"], direction="方向A、方向B", results=[])
    row = SearchRecord.query.filter_by(session_id="sess-dir-test").first()
    assert row is not None
    assert row.direction == "方向A、方向B"


# ---- #17 docsum 会话过滤 ----

def test_list_sessions_excludes_docsum(client):
    """文档页 AI 摘要（docsum- 前缀）不混入问答会话历史。"""
    from app.models.record import QARecord
    from app.services import qa_service

    db.session.add(QARecord(user_id=1, session_id="docsum-abc", role="user",
                            question="请用 5 句话以内摘要以下文档…"))
    db.session.add(QARecord(user_id=1, session_id="normal-sess", role="user",
                            question="正常提问"))
    db.session.commit()
    sids = [s["session_id"] for s in qa_service.list_sessions()]
    assert "normal-sess" in sids
    assert "docsum-abc" not in sids


# ---- #27 changelog ----

def test_parse_changelog_md_v161_format():
    from app.api.stats import _parse_changelog_md

    text = (
        "# 更新日志\n\n"
        "## v1.6.1（2026-11-13）\n\n- 修复 A\n- 修复 B\n\n"
        "## v1.6.0（2026-11-12）\n\n- 口径统一\n"
    )
    out = _parse_changelog_md(text)
    assert out[0]["ver"] == "v1.6.1" and out[0]["date"] == "2026-11-13"
    assert out[0]["items"] == ["修复 A", "修复 B"]
    assert out[1]["ver"] == "v1.6.0"


def test_builtin_changelog_has_v161():
    from app.api.stats import _builtin_changelog

    assert _builtin_changelog()[0]["ver"] == "v1.6.1"


# ---- #29 文案链路逐级 reason ----

def test_content_chain_per_level_reasons(client):
    """采集侧按级记录的 reason 逐级透出，三行不再同文。"""
    from app.api.videos import _content_chain
    from app.models.video import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id="c1", title="t")
    extra = {"content_chain": {
        "platform_summary": "empty",
        "platform_summary_reason": "平台详情未返回 AI 总结（已尝试 aigc_summary/extra_info/aigc_info 等字段）",
        "subtitles": "skipped",
        "subtitles_reason": "抖音无公开字幕接口，直接走本地转写",
        "asr": "empty",
        "asr_reason": "本地转写未产出文案（图集/无语音或内容受限）",
        "reason": "平台详情未返回 AI 总结（已尝试 aigc_summary/extra_info/aigc_info 等字段）",
    }}
    c = _content_chain(v, extra)
    assert c["platform_summary"]["status"] == "empty"
    assert c["subtitles"]["reason"] == "抖音无公开字幕接口，直接走本地转写"
    assert c["asr"]["reason"] == "本地转写未产出文案（图集/无语音或内容受限）"
    assert c["subtitles"]["reason"] != c["platform_summary"]["reason"]


def test_content_chain_legacy_fallback_differs(client):
    """旧数据无逐级记录时，各阶段用自己的兜底文案（不再三行同文）。"""
    from app.api.videos import _content_chain
    from app.models.video import VideoCard

    v = VideoCard(user_id=1, platform="douyin", aweme_id="c2", title="t")
    c = _content_chain(v, {"content_chain": {"reason": "平台未返回 AI 总结——已降级字幕/本地转写"}})
    assert c["subtitles"]["reason"] == "平台未提供字幕轨"
    assert c["asr"]["reason"] == "无视频素材，未触发本地转写"
    assert c["platform_summary"]["reason"] == "平台详情未返回 AI 总结——已降级走字幕/本地 ASR"


# ---- #4 体检人类可读报告 ----

def test_flow_health_check_report(client):
    from app.services import agent_orchestrator as ao

    with app_pkg._current_app.app_context():
        r = ao.flow_health_check()
    assert "全库体检报告" in r["report"]
    assert ("修复建议" in r["report"]) or ("很健康" in r["report"])
    assert "graph" in r  # 旧字段保留（MCP 工具兼容）


# ---- #6 统计桶互斥分解 ----

def test_overview_buckets_exclusive_and_exclude_demo(client):
    """total 排除演示/软删；互斥桶加总=总数（分解式统计卡的数据契约）。"""
    from app.models.video import VideoCard

    with app_pkg._current_app.app_context():
        db.session.add_all([
            VideoCard(user_id=1, platform="douyin", aweme_id="s1", title="a",
                      kb_status="included", enrich_status="none"),
            VideoCard(user_id=1, platform="douyin", aweme_id="s2", title="b",
                      kb_status="pending", enrich_status="none"),
            VideoCard(user_id=1, platform="douyin", aweme_id="s3", title="c",
                      kb_status="excluded", enrich_status="none"),
            VideoCard(user_id=1, platform="douyin", aweme_id="s4", title="d",
                      kb_status="excluded", enrich_status="done"),
            VideoCard(user_id=1, platform="douyin", aweme_id="s5", title="e",
                      is_demo=True, kb_status="included", enrich_status="none"),
            VideoCard(user_id=1, platform="douyin", aweme_id="s6", title="f",
                      kb_status="excluded", enrich_status="none"),
        ])
        db.session.commit()
        s6 = VideoCard.query.filter_by(aweme_id="s6").first()
        s6.deleted_at = datetime.now()  # 软删一条
        db.session.commit()

    res = client.get("/api/stats/overview")
    data = res.get_json()["data"]
    total = data["videos"]["total"]
    lv = data["videos"]["levels"]
    assert total == 4  # 6 - 演示1 - 软删1
    assert lv["已入知识库"] == 1 and lv["待向量化"] == 1 and lv["仅身份证"] == 1
    # L9：互斥四桶（「已AI增强」移出 levels，改 enriched_cross 交叉口径单独键）
    assert lv["其他"] == 1  # s4 = excluded + enrich done → 「其他」互斥桶
    assert data["videos"]["enriched_cross"] == 1  # 交叉口径
    assert lv["已入知识库"] + lv["待向量化"] + lv["仅身份证"] + lv["其他"] == total


# ---- #11 未分类口径 ----

def test_list_folders_unclassified_virtual_node(client):
    from app.models.video import VideoCard
    from mcp_server import tools

    with app_pkg._current_app.app_context():
        db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="u1",
                                 title="无分类视频", video_url="https://x"))
        db.session.commit()
        data = tools.list_folders()
    node = next(f for f in data["folders"] if f.get("name") == "未分类")
    assert node["id"] is None and node["video_count"] == 1
    assert data["unclassified"] == 1

    res2 = tools.videos_by_folder(path="未分类")
    assert res2["total"] == 1
    assert res2["videos"][0]["title"] == "无分类视频"
