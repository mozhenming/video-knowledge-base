# -*- coding: utf-8 -*-
"""R3-B 体验补全后端回归（第三轮）：版本声明 / 转写进度可见 / 信息流摘要通道 / is_query 透传。

覆盖：
- bug#3 版本声明：GET /api/stats/version 契约（version=app.__version__ 动态读）；
  changelog 三级来源（docs/CHANGELOG.md → docs/开发状态.md「各轮速览」表 → 内置简表）
- bug#1 转写进度可见：asr_installer 状态契约（state/received/total/source）；
  download_sensevoice 进度回调透出「已下载 xMB/共 yMB」+ 下载来源 URL；
  GET /api/stats/asr-download-status 状态查询端点
- P3 信息流「内容摘要」补充通道：mapper._extract_feed_summary 多候选路径；
  平台总结与字幕双空时填 subtitle_text（[内容摘要] 前缀）+ ai_extra.video_feed_summary
  别名；content_chain 独立标注 feed_summary 级（ok/skipped/empty），不与三级链冲突
- P3 LLM 图谱查询 is_query 透传：knowledge_graph._embed_adapter 查询侧
  is_query=True（Harrier 查询指令前缀），文档侧 False
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import app as app_pkg


# ---- bug#3 版本声明 ----


def test_version_api_shape(client):
    """GET /api/stats/version 契约：version 动态读 app.__version__，changelog 列表非空。"""
    resp = client.get("/api/stats/version")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["code"] == 0
    data = body["data"]
    assert data["version"] == app_pkg.__version__  # 版本单一来源（禁硬编码）
    assert isinstance(data["changelog"], list) and data["changelog"]
    entry = data["changelog"][0]
    assert {"ver", "date", "items"} <= set(entry)
    assert isinstance(entry["items"], list)


def test_changelog_fallback_builtin_when_no_doc(client):
    """无 docs 文档（测试临时库）→ 内置简表兜底（版本端点永不 500）。"""
    data = client.get("/api/stats/version").get_json()["data"]
    assert data["changelog"][0]["ver"]  # 兜底简表也有 ver/items
    assert data["changelog"][0]["items"]


def test_changelog_parsed_from_rounds_table():
    """开发状态.md「各轮速览」表解析：ver/date（轮次段落标题）/items/commit。"""
    from app.api.stats import _parse_rounds_table

    text = (
        "## 当前状态\n\n| 项 | 值 |\n|---|---|\n| 当前轮次 | 33 |\n\n"
        "## v1.5 各轮速览\n\n"
        "| 轮 | 内容 | 提交 |\n|---|---|---|\n"
        "| 23 | 阶段 0 止血与数据正确性；时间戳贯通 | d0fb7c2 |\n"
        "| 24 | 阶段 1 采集稳定与登录态 | 60a8a8e |\n\n"
        "## 第 23 轮任务（已完成——v1.5 阶段 0，2026-11-08）\n\n"
        "## 第 24 轮任务（已完成——v1.5 阶段 1，2026-11-09）\n"
    )
    entries = _parse_rounds_table(text)
    assert len(entries) == 2
    assert entries[0]["ver"] == "第 23 轮"
    assert entries[0]["date"] == "2026-11-08"  # 从轮次段落标题提取
    assert entries[0]["items"] == ["阶段 0 止血与数据正确性", "时间戳贯通"]  # 「；」拆条
    assert entries[0]["commit"] == "d0fb7c2"
    assert entries[1]["ver"] == "第 24 轮"
    assert entries[1]["date"] == "2026-11-09"
    assert entries[1]["items"] == ["阶段 1 采集稳定与登录态"]


def test_changelog_parsed_from_changelog_md():
    """docs/CHANGELOG.md 解析：## vX.Y.Z（date）小节 + 「- item」条目。"""
    from app.api.stats import _parse_changelog_md

    text = (
        "## v1.5.1（2026-11-09）\n\n- 修复 A\n- 修复 B\n\n"
        "## v1.5.0（2026-11-01）\n\n- 新功能 C\n"
    )
    entries = _parse_changelog_md(text)
    assert entries[0]["ver"] == "v1.5.1"
    assert entries[0]["date"] == "2026-11-09"
    assert entries[0]["items"] == ["修复 A", "修复 B"]
    assert entries[1]["items"] == ["新功能 C"]


def test_version_api_reads_doc_from_docs_dir(client, monkeypatch):
    """端到端：临时库 docs 落盘 → API 返回解析结果（不硬编码）。

    20261118 路径修复后优先级=PROJECT_ROOT/docs → BASE_DIR/docs；测试用
    monkeypatch 把 PROJECT_ROOT 指到临时库保证确定性（开发区真实 CHANGELOG
    不再恒优先压过测试注入文件）。
    """
    from app import config as cfg

    monkeypatch.setattr(cfg, "PROJECT_ROOT", cfg.BASE_DIR)
    docs = Path(cfg.BASE_DIR) / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "CHANGELOG.md").write_text(
        "## v9.9.9（2026-11-18）\n\n- 测试条目 A\n- 测试条目 B\n",
        encoding="utf-8",
    )
    data = client.get("/api/stats/version").get_json()["data"]
    assert data["changelog"][0]["ver"] == "v9.9.9"
    assert data["changelog"][0]["items"] == ["测试条目 A", "测试条目 B"]


# ---- bug#1 转写进度可见 ----


def test_asr_download_status_contract(client):
    """GET /api/stats/asr-download-status 契约键：state/received/total/source。"""
    resp = client.get("/api/stats/asr-download-status")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert {"state", "received", "total", "source"} <= set(data)
    assert data["state"] in ("idle", "downloading", "done", "error")
    assert isinstance(data["received"], int) and isinstance(data["total"], int)


def test_asr_installer_progress_reports_bytes_and_source(monkeypatch, tmp_path):
    """download_sensevoice 进度回调 → 状态透出「已下载 xMB/共 yMB」+ 下载来源 URL。"""
    from app.services import asr, asr_installer, model_scan

    models_root = tmp_path / "models"
    monkeypatch.setattr(asr, "sensevoice_model_dir", lambda: models_root / "sensevoice")

    def fake_download(models_dir, log=None, progress=None):
        if progress:
            progress("下载中（5MB / 约 10MB）", 5 * 1048576, 10 * 1048576,
                     "https://hf-mirror.com/fake/repo/resolve/main/model.int8.onnx")
        d = Path(models_dir) / "sensevoice"
        d.mkdir(parents=True, exist_ok=True)
        (d / "model.onnx").write_bytes(b"onnx")
        (d / "tokens.txt").write_text("tok", encoding="utf-8")
        return "SenseVoice 模型安装完成"

    monkeypatch.setattr(model_scan, "download_sensevoice", fake_download)
    asr_installer._state.update(state="idle", msg="", bytes=0,
                                received=0, total=0, source="")
    asr_installer._worker()  # 同步执行（生产为后台线程）
    st = asr_installer.get_state()
    assert st["state"] == "done"
    assert st["received"] == 5 * 1048576
    assert st["total"] == 10 * 1048576
    assert st["source"].startswith("https://hf-mirror.com/")  # 来源 URL 透出
    assert st["bytes"] == 5 * 1048576  # 向后兼容旧字段


def test_download_sensevoice_progress_signature(monkeypatch, tmp_path):
    """download_sensevoice 的 progress 回调四参（msg/received/total/source）透传到 _download_file。"""
    from app.services import model_scan

    def fake_download_file(urls, dest, label, log=print, sha256=None,
                           expected_size=None, on_bytes=None, on_source=None):
        if on_source:
            on_source(urls[0] if isinstance(urls, tuple) else urls)
        if on_bytes:
            on_bytes(1024, 2048)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"x")  # 占位（不写真实大小，防测试垃圾）

    monkeypatch.setattr(model_scan, "_download_file", fake_download_file)
    monkeypatch.setattr(model_scan, "verify_sha256", lambda path, expected: None)
    progress_calls = []
    result = model_scan.download_sensevoice(
        tmp_path, log=None, progress=lambda *a: progress_calls.append(a))
    assert "完成" in result
    assert progress_calls, "progress 回调必须触发"
    msg, received, total, source = progress_calls[0]
    assert isinstance(msg, str) and "MB" in msg
    assert received == 1024  # 首文件进度
    assert total == sum(v[1] or 0 for v in model_scan.SENSEVOICE_FILES.values())
    assert source.startswith("https://")  # 实际命中下载来源
    assert progress_calls[-1][1] >= 1024  # 跨文件累计（received 单调累加）


def test_asr_scan_lists_no_engine_without_models(monkeypatch, tmp_path):
    """model_scan 确认项：无模型目录时不列引擎（ASR 下拉「扫描才列」）。"""
    from app.services import model_scan

    monkeypatch.setattr(model_scan, "_settings_get", lambda key, default="": default)
    monkeypatch.setattr(model_scan, "models_root", lambda: tmp_path / "models-none")
    monkeypatch.setattr(model_scan, "sensevoice_dir",
                        lambda: tmp_path / "models-none" / "sensevoice")
    assert model_scan.list_asr_models() == []


# ---- P3 信息流「内容摘要」补充通道 ----


def test_feed_summary_extract_paths():
    """_extract_feed_summary 候选路径：desc_summary/share_info/xtuanyan/dict 子键。"""
    from app.adapters.douyin.mapper import _extract_feed_summary

    cases = [
        ({"desc_summary": "摘要A"}, "摘要A"),
        ({"content_summary": "摘要B"}, "摘要B"),
        ({"share_info": {"summary": "摘要C"}}, "摘要C"),
        ({"share_info": {"share_desc": "摘要D"}}, "摘要D"),
        ({"xtuanyan": "摘要E"}, "摘要E"),
        ({"xty_info": {"text": "摘要F"}}, "摘要F"),
        ({"desc_extra": {"summary": {"text": "摘要G"}}}, "摘要G"),  # dict 子键复用口径
    ]
    for item, want in cases:
        text, path = _extract_feed_summary(item)
        assert text == want, f"{item} 应取到 {want}"
        assert path, "命中路径必须明示"
    assert _extract_feed_summary({"aweme_id": "1"}) == ("", "")


def test_feed_summary_fill_when_summary_and_subtitle_empty():
    """双空（无总结无字幕）→ feed 摘要填 subtitle_text（[内容摘要] 前缀）+ 别名 + 新级 ok。"""
    from app.adapters.douyin.mapper import parse_detail

    raw = parse_detail({
        "aweme_id": "9001", "desc": "视频文案",
        "desc_summary": "这是信息流内容摘要",
    })
    assert raw is not None
    assert raw.platform_ai_summary == ""
    assert raw.subtitle_text == "[内容摘要] 这是信息流内容摘要"  # 备用文案源（前缀可辨）
    assert raw.extra["video_feed_summary"] == "这是信息流内容摘要"  # 别名恒存 ai_extra
    chain = raw.extra["content_chain"]
    assert chain["feed_summary"] == "ok"
    assert "内容摘要" in chain["reason"]  # 明示降级原因


def test_feed_summary_skipped_when_higher_level_exists():
    """已有平台总结或字幕 → 不填 subtitle_text（不顶替高级文案），级记 skipped，ai_extra 仍存。"""
    from app.adapters.douyin.mapper import parse_detail

    raw_sum = parse_detail({
        "aweme_id": "9002", "aigc_summary": "平台总结", "desc_summary": "摘要X",
    })
    assert raw_sum.platform_ai_summary == "平台总结"
    assert raw_sum.subtitle_text == ""  # 不填
    assert raw_sum.extra["video_feed_summary"] == "摘要X"  # 原文仍存备查
    assert raw_sum.extra["content_chain"]["feed_summary"] == "skipped"

    raw_sub = parse_detail({
        "aweme_id": "9003", "caption_info": {"caption": "平台字幕"}, "desc_summary": "摘要Y",
    })
    assert raw_sub.subtitle_text == "平台字幕"  # 字幕不被摘要顶替
    assert raw_sub.extra["content_chain"]["feed_summary"] == "skipped"


def test_feed_summary_empty_level_when_absent():
    """信息流无摘要字段 → content_chain.feed_summary=empty（不静默）。"""
    from app.adapters.douyin.mapper import parse_detail

    raw = parse_detail({"aweme_id": "9004", "desc": "普通视频", "aigc_summary": "总结"})
    chain = raw.extra["content_chain"]
    assert chain["feed_summary"] == "empty"
    assert "video_feed_summary" not in raw.extra
    assert raw.subtitle_text == ""  # 无字幕无摘要不造文案


# ---- P3 LLM 图谱查询 is_query 透传 ----


def test_embed_adapter_is_query_passthrough(monkeypatch):
    """_embed_adapter 查询侧 is_query=True、文档侧 False（Harrier 查询指令前缀）。"""
    from app.services import knowledge_graph as kg
    from app.services import llm_client

    seen: list[bool] = []
    monkeypatch.setattr(
        llm_client, "embed",
        lambda texts, is_query=False: seen.append(is_query) or [[0.0]],
    )
    asyncio.run(kg._embed_adapter(["文档"]))          # 文档侧（入图）
    assert seen[-1] is False
    with kg._as_query_side():
        asyncio.run(kg._embed_adapter(["查询问句"]))  # 查询侧
        assert seen[-1] is True
    asyncio.run(kg._embed_adapter(["再文档"]))        # 退出恢复
    assert seen[-1] is False


def test_kg_context_runs_query_under_query_side(monkeypatch):
    """kg_context 的 aquery 在查询侧标志下运行——图谱查询 embed 收到 is_query=True。"""
    from app.services import knowledge_graph as kg
    from app.services import llm_client

    seen: list[bool] = []
    monkeypatch.setattr(llm_client, "is_configured", lambda: True)
    monkeypatch.setattr(
        llm_client, "embed",
        lambda texts, is_query=False: seen.append(is_query) or [[0.0]],
    )

    class FakeRag:
        async def aquery(self, query, param=None):
            await kg._embed_adapter([query])  # 模拟 LightRAG 查询侧向量化
            return ""

    monkeypatch.setattr(kg, "ensure_rag", lambda: FakeRag())
    monkeypatch.setattr(kg, "_init_storages", lambda rag: None)
    monkeypatch.setattr(kg, "_KG_FAIL_UNTIL", 0.0)
    docs = kg.kg_context("测试问题")
    assert docs == []
    assert seen == [True]  # 查询入口必透传 is_query=True
