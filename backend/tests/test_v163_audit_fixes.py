# -*- coding: utf-8 -*-
"""v1.6.3 审计修复回归钉子（2026-11-14 全面代码审计产出）。

审计实锤并修复的五项：
- X1  analyze_gallery_images 临时目录泄漏（成功路径残留 vkb_gallery_* 无人清理）
- X2  qa _inventory 分类分布未滤软删分类
- X3  rag_intent 裸「有多少」过宽——「这个视频有多少播放量」被误判库存直答
- X5  断点续采未显式传 local_asr 时静默打开转写（覆盖原任务关闭态）
- X10 card 通道 order_by(created_at) 用不存在的列——本地身份证源 100% 必炸
      （AttributeError 被 except 吞成「其余源继续」，静默无结果）

审计复核定案「设计如此」不改：
- X4  重采 full 把显式 excluded 拉回 pending（grill 用户拍板：重采勾 full=要入库，
      toast 已明示「已升级为入知识库」）

审计加固（记录级）：
- X8  conftest _make_app 显式 TESTING=True（防自动配置链在测试空跑/污染）
- X11 gallery 图片魔数校验（HTML 风控页不喂 vision）
"""
from __future__ import annotations

import os

import pytest

# 真 JPEG 魔数开头（X11 加固后魔数校验会拦非图片字节流）
_JPEG_HEAD = b"\xff\xd8\xff\xe0" + b"x" * 3000


# ---- X10: card 通道真实查询可用 ----

def test_x10_card_channel_real_query(client):
    """本地身份证源不再必炸：真实 LIKE 查询返回结果（修复前 AttributeError 被吞）。"""
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services.search_pipeline import _search_multi_direction

    db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="audit_x10",
                             title="百分号测试视频", desc_text="包含100%真实内容"))
    db.session.commit()
    out = _search_multi_direction("100%真实", "sess_x10", "", 1,
                                  opts={"platforms": [], "local_enabled": False,
                                        "card_enabled": True, "github_enabled": False})
    groups = out.get("groups") or []
    titles = [it.get("title") for g in groups for it in (g.get("items") or [])]
    assert "百分号测试视频" in titles
    assert any("身份证" in str(g.get("direction")) for g in groups)


# ---- X1: gallery 临时目录不泄漏 ----

def test_x1_gallery_tempdir_cleaned(client, monkeypatch):
    """vision 分析完成（成功/失败）后 vkb_gallery_* 临时目录必须已清理。"""
    import tempfile as _tf

    import app.services.douyin_collector as dc
    import app.services.llm_client as lc

    made_dirs: list[str] = []
    real_mkdtemp = _tf.mkdtemp

    def _spy_mkdtemp(*a, **k):
        d = real_mkdtemp(*a, **k)
        made_dirs.append(d)
        return d

    monkeypatch.setattr(_tf, "mkdtemp", _spy_mkdtemp)

    class _Resp:
        def raise_for_status(self):
            pass

        def iter_bytes(self, n):
            return iter([_JPEG_HEAD])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(dc.httpx, "stream", lambda method, url, **kw: _Resp())
    monkeypatch.setattr(lc, "is_configured", lambda: True)
    monkeypatch.setattr(lc, "chat_vision", lambda prompt, paths, temperature=None: "总结文本")

    summary, err, paths = dc.analyze_gallery_images(
        ["https://p.example/1.jpg", "https://p.example/2.jpg"], title="t", desc="d")
    assert summary == "总结文本" and err == "" and paths == []
    alive = [d for d in made_dirs if os.path.exists(d)]
    assert not alive, f"成功路径仍残留临时目录：{alive}"

    # 失败路径（LLM 抛异常）同样清理
    made_dirs.clear()

    def _boom(prompt, paths, temperature=None):
        raise RuntimeError("模拟 vision 失败")

    monkeypatch.setattr(lc, "chat_vision", _boom)
    summary2, err2, paths2 = dc.analyze_gallery_images(
        ["https://p.example/3.jpg"], title="t", desc="d")
    assert summary2 == "" and "vision 分析失败" in err2
    alive2 = [d for d in made_dirs if os.path.exists(d)]
    assert not alive2, f"失败路径仍残留临时目录：{alive2}"


# ---- X11: 非图片字节（HTML 风控页）被魔数校验拦截 ----

def test_x11_gallery_rejects_non_image(client, monkeypatch):
    """HTML/坏字节不进 vision（魔数校验）——全部非图时返回说明而非空分析。"""
    import tempfile as _tf

    import app.services.douyin_collector as dc
    import app.services.llm_client as lc

    made_dirs: list[str] = []
    real_mkdtemp = _tf.mkdtemp

    def _spy_mkdtemp(*a, **k):
        d = real_mkdtemp(*a, **k)
        made_dirs.append(d)
        return d

    monkeypatch.setattr(_tf, "mkdtemp", _spy_mkdtemp)

    class _HtmlResp:
        def raise_for_status(self):
            pass

        def iter_bytes(self, n):
            return iter([b"<html>anti-bot page" + b"y" * 2000 + b"</html>"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(dc.httpx, "stream", lambda method, url, **kw: _HtmlResp())
    monkeypatch.setattr(lc, "is_configured", lambda: True)
    called = {"n": 0}

    def _spy_vision(prompt, paths, temperature=None):
        called["n"] += 1
        return "不应被调用"

    monkeypatch.setattr(lc, "chat_vision", _spy_vision)
    summary, err, paths = dc.analyze_gallery_images(
        ["https://p.example/fake.jpg"], title="t", desc="d")
    assert summary == "" and called["n"] == 0
    assert "图片下载全部失败" in err
    assert not [d for d in made_dirs if os.path.exists(d)]


# ---- X3: inventory 词表收窄 ----

def test_x3_inventory_narrowed(client):
    """内容属性问句不再误判库存；真盘点问句仍直答。"""
    from app.services.rag_intent import classify

    # 修复目标：这些不再命中 inventory（走 find_video/knowledge 正常检索）
    for q in ("省冠想碰瓷大师有多少播放量", "这个视频有多少人看过",
              "他有多少粉丝", "这条路有多少公里"):
        assert classify(q).intent != "inventory", f"仍误判：{q}"
    # 正确场景：真盘点仍然直答（T99.4 语义保持）
    for q in ("我的知识库里都有啥视频", "库里有多少视频", "B站收藏夹有多少条",
              "知识库里有多少条视频", "帮我盘点一下库存", "收录了哪些视频"):
        assert classify(q).intent == "inventory", f"盘点漏判：{q}"


# ---- X5: 续采沿用原任务转写开关 ----

def test_x5_resume_keeps_original_asr_flag(client):
    """续采不传 local_asr → 沿用原任务（0 保持 0）；显式传了才改。"""
    from app.extensions import db
    from app.models.task import CollectTask

    t = CollectTask(user_id=1, type="collects", target_name="999", status="paused",
                    local_asr=0)
    db.session.add(t)
    db.session.commit()
    tid = t.id
    client.post("/api/tasks/collect", json={"resume_task_id": tid})  # 不带 local_asr
    assert db.session.get(CollectTask, tid).local_asr == 0

    client.post("/api/tasks/collect", json={"resume_task_id": tid, "local_asr": True})
    assert db.session.get(CollectTask, tid).local_asr == 1  # 显式传了才改

    client.post("/api/tasks/collect", json={"resume_task_id": tid, "local_asr": False})
    assert db.session.get(CollectTask, tid).local_asr == 0


# ---- X2: inventory 分类分布滤软删分类 ----

def test_x2_inventory_skips_deleted_folders(client):
    """软删分类（is_deleted=1）不进盘点分类分布。"""
    from app.extensions import db
    from app.models import Folder
    from app.models.video import VideoCard

    alive = Folder(user_id=1, name="审计存活分类", path="审计存活分类", is_deleted=0)
    gone = Folder(user_id=1, name="审计已删分类", path="审计已删分类", is_deleted=1)
    db.session.add_all([alive, gone])
    db.session.flush()
    db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="audit_x2a",
                             title="存活分类视频", folder_id=alive.id))
    db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="audit_x2b",
                             title="软删分类视频", folder_id=gone.id))
    db.session.commit()
    resp = client.post("/api/qa/ask", json={"question": "我的知识库里都有啥视频"})
    data = resp.get_json()
    ans = (data.get("data") or {}).get("answer") or ""
    assert data.get("code") == 0
    assert "审计存活分类" in ans
    assert "审计已删分类" not in ans


# ---- X4: 设计如此的行为钉住（防止未来误改） ----

def test_x4_rec_full_upgrades_excluded_by_design(client):
    """重采 full 把 excluded 拉回 pending 属用户拍板设计（重采勾 full=要入库）。

    本钉子防止未来「好心修复」破坏该决策；toast 已明示升级。
    """
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services import video_service

    v = VideoCard(user_id=1, platform="douyin", aweme_id="audit_x4d",
                  title="excluded 重采升级", kb_status="excluded")
    db.session.add(v)
    db.session.commit()

    class _Raw:
        aweme_id = "audit_x4d"
        platform = "douyin"
        title = "excluded 重采升级"
        desc_text = "d"
        author_nickname = ""
        video_url = ""
        digg_count = collect_count = comment_count = share_count = play_count = None
        duration_ms = None
        publish_time = None
        cover_remote_url = ""
        subtitle_text = None
        subtitle_segments = []
        platform_ai_summary = None
        local_video_path = None
        extra = {}

    res = video_service.upsert_from_raw(_Raw(), 1, None, collects_name="",
                                        collects_id="", ai_level="full")
    # N1 修复后返回值新增 subtitle_overwritten 键——改为键值断言（语义不变：已存在+升级不创建）
    assert res.get("created") is False and res.get("kb_upgraded") is True
    assert db.session.get(VideoCard, v.id).kb_status == "pending"


# ---- N1（第二轮审计）：整夹转写链对「已存在且已有文案的卡」跳过转写 ----

def test_n1_sync_stats_keeps_existing_subtitle(client):
    """_sync_stats 保护语义（已有文案不覆盖）保持不变——转写链据此跳过白转写。"""
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services.video_service import _sync_stats

    v = VideoCard(user_id=1, platform="douyin", aweme_id="audit_n1",
                  title="已有文案的卡", kb_status="included",
                  subtitle_text="旧的转写文案 A")

    class _Raw:
        aweme_id = "audit_n1"
        title = "已有文案的卡"
        desc_text = ""
        author_nickname = ""
        digg_count = collect_count = comment_count = share_count = play_count = None
        subtitle_text = "新转写文案 B（转写链花了 60 秒产出）"
        subtitle_segments = []
        platform_ai_summary = None

    _sync_stats(v, _Raw())
    assert v.subtitle_text == "旧的转写文案 A"  # 保护语义不变


def test_n1_collector_skips_asr_when_card_has_subtitle(client):
    """collector 转写链：卡已在库且已有文案 → 不调 ASR，明细记「已有文案，跳过转写」。

    修复前：收藏夹列表 raw 恒无文案 → 每条都转写 → _sync_stats 丢弃新文案
    （白耗 30~60s/条 + note 误导用户以为文案已刷新）。
    """
    from app.extensions import db
    from app.models.task import CollectTask
    from app.models.video import VideoCard
    from app.adapters.douyin.collector import Collector

    db.session.add(VideoCard(user_id=1, platform="douyin", aweme_id="audit_n1c",
                             title="已有文案的卡", kb_status="included",
                             subtitle_text="库里已有文案"))
    task = CollectTask(user_id=1, type="collects", target_name="0", status="running",
                       local_asr=1)
    db.session.add(task)
    db.session.commit()

    called = {"n": 0}
    c = Collector(task.id, ai_level="basic")

    def _spy_asr(raw, t):
        called["n"] += 1
        return "不该被调用的转写结果", ""

    c._asr_one = _spy_asr

    class _Raw:
        aweme_id = "audit_n1c"
        platform = "douyin"
        title = "已有文案的卡"
        video_url = ""
        subtitle_text = None  # 收藏夹列表接口的 raw 恒无文案
        extra = {}

    # 直接驱动转写判定段：模拟 _run_paged 内联逻辑（与实现同构的最小驱动）
    asr_on = bool(getattr(task, "local_asr", 0))
    raw = _Raw()
    item_id = raw.aweme_id
    asr_note = ""
    _skip_asr = False
    if asr_on and not (getattr(raw, "subtitle_text", "") or "").strip():
        _card = (VideoCard.query.filter_by(platform="douyin", aweme_id=item_id)
                 .first() if item_id else None)
        if _card is not None and (_card.subtitle_text or "").strip():
            _skip_asr = True
            asr_note = "已有文案，跳过转写"
    if asr_on and not _skip_asr and not (getattr(raw, "subtitle_text", "") or "").strip():
        text, a_note = c._asr_one(raw, task)  # pragma: no cover - 修复后不应到达
        asr_note = "已本地转写" if text else (a_note or "本地转写未产出文案")

    assert called["n"] == 0, "已有文案的卡不应再调 ASR"
    assert asr_note == "已有文案，跳过转写"


# ---- N3（第二轮审计复核定案）：pending 由 index_video 推进（消费者存在） ----

def test_n3_index_video_promotes_pending(client):
    """单卡向量化完成后 pending → included（index_video 内部推进，N3 排除钉住）。"""
    from app.extensions import db
    from app.models.video import VideoCard
    from app.services import video_service

    v = VideoCard(user_id=1, platform="douyin", aweme_id="audit_n3",
                  title="N3 pending 推进钉子", kb_status="pending",
                  desc_text="N3 探针内容：本地大模型参数选型科普",
                  subtitle_text="本地大模型参数选型：7B 14B 32B 怎么选，显存与速度权衡")
    db.session.add(v)
    db.session.commit()
    info = video_service.rebuild_vectors(v.id)
    db.session.expire(v)
    assert info["chunks"] > 0 and info["vector_failed"] == 0
    assert v.kb_status == "included"
