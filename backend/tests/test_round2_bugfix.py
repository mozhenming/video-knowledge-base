# -*- coding: utf-8 -*-
"""回归轮遗留缺陷全修的修复即用例（R3/R4/R5/R6，2026-11-09）：

R3 重建进行中切模型连锁崩溃——单条失败会话隔离（rollback 后继续）+ 重建期禁切模型；
R4 完成态断点续采从头重扫——游标只在推进时更新（末页 cursor=0 不归零）；
R5 坏 JSON 保存静默报成功——严格校验返回 400 中文提示；
R6 模型加载报错英文尾巴——按 9.3 铁律中文分类概括。
"""
from __future__ import annotations

import json
import time

import app as app_pkg
import pytest
from app.extensions import db
from app.models import CollectTask, VideoCard


class TestR3RebuildIsolation:
    def test_single_failure_does_not_cascade(self, client, monkeypatch):
        """单条失败（会话打脏）→ 回滚隔离 → 后续继续，不再整轮连锁崩溃。"""
        from app.services import video_service

        with app_pkg._current_app.app_context():
            for i in range(3):
                db.session.add(VideoCard(user_id=1, platform="douyin",
                                         aweme_id=f"r3-{i}", title=f"R3测{i}",
                                         kb_status="included"))
            db.session.commit()

        calls: list[int] = []

        def fake(vid):
            calls.append(vid)
            if len(calls) == 1:
                # 模拟真实连锁源：一次失败的 execute 把会话打成 rollback-needed
                from sqlalchemy import text

                try:
                    db.session.execute(text("SELECT * FROM no_such_table_xyz"))
                except Exception:
                    raise RuntimeError("模拟 flush 失败（会话已脏）")
            VideoCard.query.first()  # 会话脏且未回滚时这里连锁 PendingRollbackError
            return {"chunks": 1, "vector_failed": 0}

        monkeypatch.setattr(video_service, "rebuild_vectors", fake)
        r = client.post("/api/settings/rebuild-vectors")
        assert r.get_json()["code"] == 0
        deadline = time.time() + 20
        st = {}
        while time.time() < deadline:
            st = client.get("/api/settings/rebuild-progress").get_json()["data"]
            if not st["running"]:
                break
            time.sleep(0.05)
        assert st["running"] is False
        assert len(calls) == 3, "单条失败必须继续后续（不连锁中断）"
        assert st["done"] == 3
        assert st["failed"] == 1, "只有真实失败的 1 条计失败"
        assert st["status"] != "failed" or "异常终止" not in (st.get("message") or "")

    def test_switch_blocked_while_rebuilding(self, client, monkeypatch):
        """重建进行中切模型 → 400 可行动提示；非模型键照常保存。"""
        from app.api import settings as settings_api
        from app.services import rebuild_service

        monkeypatch.setattr(rebuild_service, "get_progress",
                            lambda: {"running": True, "status": "running"})
        r = client.put("/api/settings", json={"emb_model_path": "other-model"})
        d = r.get_json()
        assert d["code"] == 400
        assert "重建" in d["msg"] and "切换" in d["msg"]
        # 非模型切换键不受影响
        r2 = client.put("/api/settings", json={"anysearch_base_url": "https://x.example.com"})
        assert r2.get_json()["code"] == 0
        assert settings_api._MODEL_SWITCH_KEYS & {"emb_model_path", "asr_model_path"}  # 口径存在


class TestR4CursorKeepMax:
    def test_last_page_cursor_zero_does_not_reset(self, client, monkeypatch):
        # 20261118：补 client 夹具——此前蹭上个测试的 _current_app+残留临时库
        # （conftest dispose 假修复掩盖的顺序依赖），dispose 真修后暴露
        """末页 cursor=0（无后续）不得把断点游标归零——续采从断点走而非从头重扫。"""
        from types import SimpleNamespace

        from app.adapters.douyin.collector import Collector

        with app_pkg._current_app.app_context():
            t = CollectTask(user_id=1, type="collects", target_name="66夹",
                            status="pending", total_count=3)
            db.session.add(t)
            db.session.commit()
            tid = t.id
        try:
            pages = [
                ([SimpleNamespace(aweme_id="c1", title="t1"),
                  SimpleNamespace(aweme_id="c2", title="t2")],
                 {"has_more": 1, "max_cursor": 20}),
                ([SimpleNamespace(aweme_id="c3", title="t3")],
                 {"has_more": 0, "max_cursor": 0}),  # 末页归零（R4 根因形态）
            ]

            class _FakeClient:
                mock = True

                async def list_collects(self):
                    return [SimpleNamespace(collects_id="66夹", name="好用",
                                            total_number=3, cover_url="")]

                async def iter_collect_videos(self, collects_id, max_cursor=0, count=10):
                    return pages.pop(0)

            with app_pkg._current_app.app_context():
                col = Collector(tid)
                col.ai_level = "basic"
                task = db.session.get(CollectTask, tid)
                with monkeypatch.context() as m:
                    import app.services.video_service as vs
                    m.setattr(vs, "upsert_from_raw", lambda *a, **k: {"created": True, "kb_upgraded": False})
                    col._run_paged(task, _FakeClient(), 0, 0)
            with app_pkg._current_app.app_context():
                task = db.session.get(CollectTask, tid)
                cur = json.loads(task.cursor_state or "{}")
                assert cur.get("max_cursor") == 20, f"游标应保最大推进值 20，实际 {cur}"
                assert task.progress == 3
        finally:
            with app_pkg._current_app.app_context():
                t = db.session.get(CollectTask, tid)
                if t is not None:
                    db.session.delete(t)
                    db.session.commit()


class TestR5StrictJson:
    def test_bad_json_rejected_with_chinese_msg(self, client):
        r = client.put("/api/settings", data="not-json{{{", content_type="application/json")
        d = r.get_json()
        assert d["code"] == 400
        assert "JSON" in d["msg"]

    def test_empty_body_still_ok(self, client):
        r = client.put("/api/settings", data="", content_type="application/json")
        assert r.get_json()["code"] == 0
        r2 = client.put("/api/settings", json={})
        assert r2.get_json()["code"] == 0


class TestR6LoadErrorMsg:
    def test_onnx_error_classified(self):
        from app.services.local_embedding import _classify_load_error

        msg = _classify_load_error(RuntimeError(
            "[ONNXRuntimeError] : 7 : INVALID_PROTOBUF : Load model from x failed"))
        assert "模型文件损坏" in msg
        assert "INVALID_PROTOBUF" not in msg  # 英文尾巴清除

    def test_tokenizer_error_classified(self):
        from app.services.local_embedding import _classify_load_error

        msg = _classify_load_error(ValueError("expected value at line 1 column 1"))
        assert "分词器" in msg
        assert "expected value" not in msg

    def test_other_error_kept_short(self):
        from app.services.local_embedding import _classify_load_error

        msg = _classify_load_error(RuntimeError("some odd failure"))
        assert "some odd failure" in msg


class TestSummaryAlwaysIndexed:
    """BUG-10 口径反转后：干净元数据独占索引（字幕/平台总结退出，锚点块+分节块进）。"""

    def test_clean_meta_only_indexed(self, client, monkeypatch):
        """BUG-10：字幕/平台总结不进切块；ai_meta 锚点块在（父块回喂在 qa 组装层）。"""
        import app.services.embedding_service as es
        import app.services.llm_client as lc
        import app.services.vector_store as vs

        monkeypatch.setattr(lc, "embed",
                            lambda texts, is_query=False: [[0.1] * 4 for _ in texts])
        monkeypatch.setattr(vs, "upsert", lambda *a, **k: True)
        monkeypatch.setattr(vs, "add_fts", lambda *a, **k: True)
        monkeypatch.setattr(vs, "fake_embedding", lambda t: [0.0] * 4)

        with app_pkg._current_app.app_context():
            v = VideoCard(user_id=1, platform="bilibili", aweme_id="sum1",
                          title="总结切块测试", kb_status="included")
            v.subtitle_text = "这是字幕内容讲学习路线"
            v.platform_ai_summary = "大纲：【测试大纲一二三】基础入门→实战"
            v.ai_summary = "一句话主旨：测试视频口径重构。"
            db.session.add(v)
            db.session.commit()
            vid = v.id
        try:
            with app_pkg._current_app.app_context():
                v = db.session.get(VideoCard, vid)
                es.index_video(v)
            with app_pkg._current_app.app_context():
                from app.models import KnowledgeChunk
                chunks = KnowledgeChunk.query.filter_by(video_id=vid).all()
                contents = [c.content for c in chunks]
                types = {c.source_type for c in chunks}
                assert "subtitle" not in types and "platform_ai" not in types, \
                    f"字幕/平台总结不得进索引（BUG-10），实际：{types}"
                assert not any("字幕" in c for c in contents)
                assert not any("大纲" in c for c in contents), \
                    "平台总结不进切块（父块回喂在 qa 组装层）"
                assert any("总结切块测试" in c for c in contents), "锚点块（标题）必须在"
                assert any("测试视频口径重构" in c for c in contents), "主旨必须在"
        finally:
            with app_pkg._current_app.app_context():
                v = db.session.get(VideoCard, vid)
                if v is not None:
                    db.session.delete(v)
                    db.session.commit()


class TestR7VectorHygiene:
    """R7：假向量跟随表维度 + 裸连接归还前回滚（锁不滞留）。"""

    def test_fake_embedding_follows_table_dims(self, monkeypatch):
        import app.services.model_scan as ms
        import app.services.vector_store as vs

        monkeypatch.setattr(ms, "vector_table_dims", lambda: 640)
        assert len(vs.fake_embedding("x")) == 640  # 修复前固定 1536→写 640 表必维度错
        assert len(vs.fake_embedding("y", 4)) == 4  # 显式传参仍兼容

    def test_vec_conn_pool_clean_after_error(self, client):
        # 20261118：同上——补 client 持有活库，消除跨测试残留依赖
        """异常路径的连接归还后不滞留事务——后续仍可正常读写。"""
        import app.services.vector_store as vs

        with app_pkg._current_app.app_context():
            for _ in range(3):
                try:
                    with vs.vec_conn() as conn:
                        conn.execute("SELECT * FROM no_such_table_xyz")
                except Exception:
                    pass
            with vs.vec_conn() as conn:  # 锁不滞留：池连接可用
                assert conn.execute("SELECT 1").fetchone()[0] == 1


class TestAiSummaryChannel:
    """官方 AI 总结通道（章节要点面板）：清洗/开关/API 契约。"""

    def test_clean_strips_shell_and_marks_source(self):
        from app.services.douyin_ai_summary import _clean

        raw = chr(10).join(["章节要点", "AI时代数学面临挑战。", "00:01",
                           "引言", "内容由AI生成", "页脚噪音"])
        out = _clean(raw)
        assert out.startswith("【抖音官方 AI 总结")
        assert "AI时代数学面临挑战" in out and "00:01" in out
        assert "内容由AI生成" not in out.split("】", 1)[-1]  # 尾注不进正文
        assert "页脚噪音" not in out

    def test_setting_key_registered(self):
        from app.models.setting import AppSetting

        assert "ai_summary_on_import" in AppSetting.KEYS

    def test_api_contract(self, client):
        # 非抖音视频 → 1002 中文引导
        import app as app_pkg
        from app.extensions import db
        from app.models import VideoCard

        with app_pkg._current_app.app_context():
            v = VideoCard(user_id=1, platform="bilibili", aweme_id="sum-api",
                          title="api测", kb_status="included")
            db.session.add(v)
            db.session.commit()
            vid = v.id
        try:
            r = client.post(f"/api/videos/{vid}/ai-summary/fetch")
            d = r.get_json()
            assert d["code"] == 1002 and "抖音" in d["msg"]
        finally:
            with app_pkg._current_app.app_context():
                v = db.session.get(VideoCard, vid)
                if v is not None:
                    db.session.delete(v)
                    db.session.commit()


class TestAiSummaryBatch:
    """P1：批量抓总结单会话复用（冷启动 20s/条 → 5s/条）+ on_each 逐条回调。"""

    def test_batch_reuses_one_session(self, monkeypatch):
        from app.services import douyin_ai_summary as das

        sessions = {"n": 0, "fetches": [], "cb": []}

        class _FakeBrowser:
            def _ensure_page(self):
                return object()

            def close(self):
                pass

        monkeypatch.setattr(das, "_client",
                            lambda cookie="", headless=True: (
                                sessions.__setitem__("n", sessions["n"] + 1)
                                or _FakeBrowser()))
        monkeypatch.setattr(
            das, "_fetch_with_page",
            lambda page, aweme_id, timeout_budget=60: (
                sessions["fetches"].append(aweme_id) or f"总结-{aweme_id}"))

        def _on_each(aweme_id, summary):
            sessions["cb"].append((aweme_id, summary))

        out = das.fetch_ai_summaries_batch(["a1", "a2", "a3"], on_each=_on_each)

        assert sessions["n"] == 1, "批量必须单会话复用（每条冷启动是 P1 效率缺陷）"
        assert sessions["fetches"] == ["a1", "a2", "a3"]
        assert [c[0] for c in sessions["cb"]] == ["a1", "a2", "a3"]
        assert out == {"a1": "总结-a1", "a2": "总结-a2", "a3": "总结-a3"}

    def test_batch_skips_empty_and_continues(self, monkeypatch):
        from app.services import douyin_ai_summary as das

        class _FakeBrowser:
            def _ensure_page(self):
                return object()

            def close(self):
                pass

        monkeypatch.setattr(das, "_client", lambda cookie="", headless=True: _FakeBrowser())
        monkeypatch.setattr(
            das, "_fetch_with_page",
            lambda page, aweme_id, timeout_budget=60: "" if aweme_id == "bad" else f"ok-{aweme_id}")
        out = das.fetch_ai_summaries_batch(["bad", "good"], pause=0)
        assert out == {"good": "ok-good"}


def test_strict_json_propagated_to_write_endpoints(client):
    """R5 推广：坏 JSON 在其他写端点同样 400 中文（不再静默）。"""
    r = client.post('/api/qa/ask', data='broken{{{', content_type='application/json')
    d = r.get_json()
    assert d['code'] == 400 and 'JSON' in d['msg']
    # 空 body 仍兼容
    r2 = client.post('/api/qa/ask', data='', content_type='application/json')
    assert r2.get_json()['code'] != 400 or 'JSON' not in str(r2.get_json().get('msg'))
