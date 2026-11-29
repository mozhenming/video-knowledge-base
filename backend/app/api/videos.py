# -*- coding: utf-8 -*-
"""
视频身份证 API

职责：单条链接手动入库、详情、编辑（联动重建向量）、删除、标记失效、
     AI 增强/知识库状态控制（借鉴增强 E）、分类确认与批量确认（PRD 5.4/5.5）。
"""
from __future__ import annotations

import asyncio
import threading
import logging
import os
import re
import subprocess
from urllib.parse import urlparse

from flask import Blueprint, current_app, request
from flask_login import current_user

from app.adapters.douyin.client import DouyinClient
from app.extensions import db
from app.models import Project, VideoCard
from app.services import ai_enrich, audit_service, video_service
from app.api.common import int_param, strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("videos", __name__)
logger = logging.getLogger(__name__)

# 0.6d 播放/定位允许的视频扩展名白名单
_ALLOWED_VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}


def _active_cookie_or_empty() -> str:
    """读当前用户已保存的抖音 Cookie（浏览器兜底通道注入登录态用）。"""
    try:
        from app.models import DouyinAccount
        from app.services import crypto_service

        acc = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
        return crypto_service.try_decrypt(acc.cookie_cipher) or "" if acc else ""
    except Exception:
        return ""


@bp.post("/manual-import")
def manual_import():
    """单条视频链接手动入库（PRD 5.2 单条兜底 / AC-5.2-5）。

    body: {"url": "https://www.douyin.com/video/xxx", "project_id": 1, "ai_level": "enriched"}
    """
    payload = strict_json_payload()
    url = (payload.get("url") or "").strip()
    aweme_id = _extract_aweme_id(url)
    if not aweme_id:
        return fail("无法识别视频链接，请粘贴形如 https://www.douyin.com/video/123... 的链接")
    ai_level = payload.get("ai_level") or "enriched"

    client = _client_or_optional()  # v4 条1②：无 Cookie 也可尝试公开解析
    raw = None
    # 20261111 发行部署轮迭代（P1 体验修复）：公开解析曾挂满 180s 无响应（f2 内部
    # 请求超时不可控）——改为 daemon 线程 + 75s 限时：超时按 1002 中文引导返回，
    # 挂起线程自灭不阻塞响应与进程退出
    _box: list = []
    _done = threading.Event()

    def _fetch():
        try:
            _box.append(("ok", asyncio.run(client.get_video_detail(aweme_id))))
        except Exception as exc:  # 采集异常转外层原降级链路（非吞没——外层走 403/1002 降级）
            logger.debug("manual-import 采集异常转降级链路：%s", exc)
            _box.append(("err", exc))
        finally:
            _done.set()

    threading.Thread(target=_fetch, daemon=True, name="manual-import").start()
    if not _done.wait(timeout=75):
        return fail(
            f"链接识别成功（视频ID {aweme_id}），但抖音公开解析超过 75 秒未响应"
            "（网络慢或被风控冷却）——请稍后重试，或到设置页配置抖音登录态后采集",
            code=1002)
    _kind, _val = _box[0] if _box else ("err", RuntimeError("空结果"))
    if _kind == "ok":
        raw = _val
    else:
        exc = _val
        text = str(exc)
        # v7 突破：HTTP 被风控拦截时自动降级到**浏览器代理通道**——
        # 真实 Chromium 导航 + XHR 拦截（浏览器自己算全部签名，已实测可过 Argus）
        if "403" in text or "风控" in text or "CollectAborted" in text:
            try:
                from app.adapters.douyin.browser_client import BrowserDouyinClient

                browser_client = BrowserDouyinClient(
                    cookie=_active_cookie_or_empty(),
                    headless=True,
                )
                try:
                    raw = asyncio.run(browser_client.get_video_detail(aweme_id))
                finally:
                    browser_client.close()
            except Exception as bexc:
                logger.warning("浏览器兜底通道也失败：%s", bexc)
        if raw is None:
            return fail(
                f"链接识别成功（视频ID {aweme_id}），但抖音风控拦截了详情接口（403），"
                f"浏览器兜底通道也未能解析（{str(exc)[:60]}）。"
                f"可能原因：视频已删除/私密/需登录；或本机无可用的 Chrome/Edge 浏览器",
                code=1002,
            )
    if raw is None:
        return fail("未取到视频信息（可能已删除、私密或需登录查看）", code=1002)

    project = None
    project_id = payload.get("project_id")
    if project_id:
        # 复审修（🟡）：int() 裸转换（"abc"→500 兜底）——try 回落默认项目
        try:
            project = db.session.get(Project, int(project_id))
        except (TypeError, ValueError):
            project = None
    if project is None:
        # 无指定项目 → 归入「手动入库」默认项目
        project = Project.query.filter_by(
            user_id=current_user.id, mode="manual", name="单条手动入库"
        ).first()
        if project is None:
            project = Project(user_id=current_user.id, name="单条手动入库", mode="manual")
            db.session.add(project)
            db.session.flush()
            # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用）
            from app.services import folder_service

            folder_service.ensure_project_folder(project.name)

    from app.services import video_service as vs

    res = vs.upsert_from_raw(
        raw, current_user.id, project, collects_name="", collects_id="", ai_level=ai_level
    )
    created = res["created"]
    video = VideoCard.query.filter_by(platform="douyin", aweme_id=aweme_id).first()
    audit_service.log("video.manual_import", {"aweme_id": aweme_id}, user_id=current_user.id)
    msg = "已入库" if created else (
        "已在库，已升级为入知识库（向量化中）" if res.get("kb_upgraded") else "已在库，已更新统计"
    )
    return ok(
        {"created": created, "kb_upgraded": res.get("kb_upgraded", False),
         "video": video.to_dict() if video else None},
        msg=msg,
    )


def _content_chain(video: VideoCard, extra: dict) -> dict:
    """D9 文案链路状态契约：{platform_summary, subtitles, asr, reason}。

    三级链路 = 平台 AI 总结(0 token) → 平台字幕 → 本地 ASR；
    status ∈ ok / empty / failed / skipped，reason 为失败或降级原因（成功为空）。
    优先用采集时记录（ai_extra.content_chain，由 mapper/imports 逐级写入）；
    旧数据无记录时按字段推断（有时间轴字幕=字幕 ok；仅文本=视为已有文案）。
    前端（D 组）按此契约渲染链路状态与降级原因。
    """
    recorded = (extra.get("content_chain") or {}) if isinstance(extra, dict) else {}
    has_summary = bool((video.platform_ai_summary or "").strip())
    has_text = bool((video.subtitle_text or "").strip())
    has_segments = bool(video.subtitle_segments_list)

    platform_summary = recorded.get("platform_summary") or ("ok" if has_summary else "empty")
    subtitles = recorded.get("subtitles") or ("ok" if (has_segments or has_text) else "empty")
    asr = recorded.get("asr")
    if not asr:
        if has_segments:
            asr = "skipped"  # 平台字幕已够用，未触发本地转写
        elif has_text:
            asr = "ok"       # 无时间轴文本（转写产出或旧数据字幕）
        else:
            asr = "empty"
    reason = str(recorded.get("reason") or "")
    if not reason:
        if platform_summary == "empty":
            reason = "平台未返回 AI 总结——已降级字幕/本地转写"
        if not reason and subtitles == "empty" and asr in ("empty", "failed"):
            reason = "平台总结/字幕/本地转写均未产出文案（图集/无语音或内容受限）"
    # 报告#29：三级降级原因按级区分——采集侧 _mark_chain/mapper 按级落 {stage}_reason；
    # 旧数据无逐级记录时，各阶段用自己的推断文案兜底，不再三行同文
    stage_fallback = {
        "platform_summary": "平台详情未返回 AI 总结——已降级走字幕/本地 ASR",
        "subtitles": "平台未提供字幕轨",
        "asr": "无视频素材，未触发本地转写",
    }

    def _level(status: str, stage: str) -> dict:
        lv_reason = str(recorded.get(f"{stage}_reason") or "")
        if not lv_reason and status in ("empty", "failed"):
            lv_reason = stage_fallback.get(stage, "") or reason
        return {"status": status, "reason": lv_reason}

    return {
        "platform_summary": _level(platform_summary, "platform_summary"),
        "subtitles": _level(subtitles, "subtitles"),
        "asr": _level(asr, "asr"),
        "reason": reason,
    }


@bp.get("/<int:video_id>")
def detail(video_id: int):
    """身份证详情（0.6d：附带本地视频存在标志，前端决定显示播放按钮或「视频未保存」）。"""
    from app.services.video_store import find_existing_video

    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    data = video.to_dict(full_text=True)  # B-17：详情输出转写全文（列表仍 500 预览）
    data["has_local_video"] = find_existing_video(video.platform, video.aweme_id) is not None
    # 2.5 章节大纲（ai_extra 里的缓存结果，前端详情展示）
    extra = video.extra_dict
    # 多集契约等 extra 整体透出（前端 seasonInfo 徽标读 extra.season_title/part/
    # total_parts——2026-11-09 浏览器实测：详情 payload 缺此键导致徽标恒不显示）
    data["extra"] = extra
    data["chapters"] = extra.get("chapters") or []
    data["quotes"] = extra.get("quotes") or []
    data["analysis"] = extra.get("analysis") or ""  # 2.4 结构化解析
    # D9 文案链路状态（三级链路 + 降级原因，前端 D 组按契约渲染）
    data["content_chain"] = _content_chain(video, extra)
    # 1.2/1.3：身份证序号（去重依据）+ 古早自动建议（发布距今超阈值提示手动标）
    data["card_no"] = f"{video.platform}:{video.aweme_id}"
    try:
        from app.services import settings_service

        stale_days = int(settings_service.get("stale_days", "540") or 0)
    except (TypeError, ValueError):
        stale_days = 540
    suggest_stale = False
    if stale_days > 0 and video.publish_time and video.knowledge_state == "normal":
        from datetime import datetime as _dt

        suggest_stale = (_dt.now() - video.publish_time).days > stale_days
    data["stale_suggest"] = suggest_stale
    return ok(data)


@bp.patch("/<int:video_id>")
def update(video_id: int):
    """编辑关键词/摘要/分类/标签/状态（AC-5.4-3 联动重建向量）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    payload = strict_json_payload()
    updates = {}
    for key in ("ai_keywords", "ai_summary", "folder_id", "status", "tags", "title"):
        if key in payload:
            updates[key] = payload[key]
    # 审查#B2：服务层校验失败（folder 不存在/非法 status 等 ValueError）走 400 而非 500——
    # 弹窗打开期间分类被并发删除是参数问题，不该记成服务器错误误导排障
    try:
        updated, rebuild_info = video_service.update_video(video_id, updates)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("video.update", {"video_id": video_id, "fields": list(updates)}, user_id=current_user.id)
    # 二态提示（v4 图6）：向量部分失败给可重试说明，业务保存不受影响
    failed = rebuild_info.get("vector_failed", 0)
    if failed:
        msg = f"已保存，但 {failed} 个片段向量写入失败，可点「重建向量」重试"
    elif rebuild_info.get("rebuilt"):
        msg = "已保存（知识库向量已同步）"
    else:
        msg = "已保存"
    data = updated.to_dict()
    data["vector_rebuilt"] = rebuild_info.get("rebuilt", False)
    data["vector_failed"] = failed
    return ok(data, msg=msg)


@bp.delete("/<int:video_id>")
def delete(video_id: int):
    """删除视频（联动删除向量，PRD 5.6）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    video_service.delete_video(video_id)
    audit_service.log("video.delete", {"video_id": video_id}, user_id=current_user.id)
    return ok(msg="已删除（向量同步删除）")


@bp.post("/<int:video_id>/mark-invalid")
def mark_invalid(video_id: int):
    """手动标记失效。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    video.status = "invalid"
    db.session.commit()
    return ok(video.to_dict(), msg="已标记为失效")


def _locate_local_video(video: VideoCard):
    """定位身份证对应的本地视频文件（0.6d 播放/定位共用）。

    防御三道：find_existing_video 只认视频根内非空 mp4 → 扩展名白名单
    → resolve 后再验一次在 video_root 内（防 symlink 越权）。
    返回 (Path, None) 命中；(None, 中文原因) 未命中/被拦。
    """
    from app.services.video_store import find_existing_video, video_root

    f = find_existing_video(video.platform, video.aweme_id)
    if f is None:
        return None, ("视频未保存到本地——下载策略为「仅提取」时不留文件，"
                      "可在设置切换为「保留视频」后重新采集")
    if f.suffix.lower() not in _ALLOWED_VIDEO_EXT:
        return None, f"不支持的视频文件类型：{f.suffix}"
    try:
        f.resolve().relative_to(video_root().resolve())
    except (OSError, ValueError):
        return None, "视频文件不在视频存储目录内，已拦截"
    return f, None


def _has_default_player(ext: str) -> bool:
    """查注册表判断该扩展名是否已关联默认播放器（仅 Windows）。

    无关联时 os.startfile 会弹「Microsoft Store 查找应用」（用户误触发的根源），
    提前拦截给出可操作提示。非 Windows 或查询失败时放行（不误伤）。
    """
    if os.name != "nt":
        return True
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as key:
            prog_id, _ = winreg.QueryValueEx(key, "")
        if not prog_id:
            return False
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{prog_id}\\shell\\open\\command") as key:
            cmd, _ = winreg.QueryValueEx(key, "")
        return bool(cmd and cmd.strip())
    except OSError:
        return True  # 查不到不拦：宁可弹播放器也不误报


@bp.post("/<int:video_id>/play")
def play(video_id: int):
    """本地视频用系统默认播放器打开（0.6d）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    f, err = _locate_local_video(video)
    if err:
        return fail(err, code=1002)
    payload = strict_json_payload()
    if not hasattr(os, "startfile"):
        return fail("当前系统不支持调用播放器（仅 Windows）", code=1002)
    if not _has_default_player(f.suffix.lower()):
        # 无关联时 startfile 会弹「Microsoft Store 找应用」（反复误触发的根源）——
        # 提前拦截给出可操作提示，绝不触发商店
        return fail(f"系统未给 {f.suffix} 文件设置默认播放器——"
                    "请右键视频文件选「打开方式」指定播放器（如 PotPlayer/VLC）后再播放", code=1002)
    if payload.get("dry_run"):
        return ok({"path": str(f), "dry_run": True}, msg="（测试模式）校验通过，未实际调起播放器")
    try:
        os.startfile(str(f))  # noqa: S606 - 路径已经白名单与越权校验
    except OSError as exc:
        return fail(f"播放器调用失败：{exc}", code=1001)
    audit_service.log("video.play", {"video_id": video_id, "file": f.name},
                      user_id=current_user.id)
    return ok({"path": str(f)}, msg="已调起系统播放器")


@bp.post("/<int:video_id>/reveal")
def reveal(video_id: int):
    """在资源管理器中定位并选中视频文件（0.6d）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    f, err = _locate_local_video(video)
    if err:
        return fail(err, code=1002)
    payload = strict_json_payload()
    if not hasattr(os, "startfile"):
        return fail("当前系统不支持（仅 Windows）", code=1002)
    if payload.get("dry_run"):
        return ok({"path": str(f), "dry_run": True}, msg="（测试模式）校验通过，未实际打开")
    try:
        # explorer /select,<path> 必须逗号后紧跟路径且作为一个参数——
        # 旧写法 ["/select,", path] 拆成两个参数（命令行变成 "/select, C:\..."），
        # explorer 解析失败会回落打开「文档/此电脑」默认窗口（用户投诉的根源）。
        subprocess.Popen(["explorer", f"/select,{f}"])  # noqa: S603
    except OSError as exc:
        return fail(f"资源管理器调用失败：{exc}", code=1001)
    audit_service.log("video.reveal", {"video_id": video_id, "file": f.name},
                      user_id=current_user.id)
    return ok({"path": str(f)}, msg="已在资源管理器中定位")


@bp.post("/<int:video_id>/enrich")
def enrich(video_id: int):
    """单条 AI 增强（处理级别控制：用户手动触发，可对 basic 视频升级）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    try:
        result = ai_enrich.enrich_video(video_id, force=bool(request.args.get("force")))
    except Exception as exc:
        return fail(str(exc)[:80], code=1001)
    db.session.refresh(video)
    return ok({"result": result, "video": video.to_dict()}, msg="AI 增强完成")


@bp.post("/batch-enrich")
def batch_enrich():
    """批量 AI 增强（勾选多条或全部 pending）。"""
    payload = strict_json_payload()
    ids = payload.get("video_ids") or []
    done = 0
    failed_items: list[dict] = []
    if ids:
        for vid in ids:
            try:
                vid_int = int(vid)
                if _owned(vid_int) is None:
                    # P2 修（20261118）：批量口径对齐 batch_set_kb——逐条归属校验
                    raise ValueError("视频不存在或无权操作")
                ai_enrich.enrich_video(vid_int)
                done += 1
            except Exception as exc:
                logger.info("批量 enrich 单条失败：%s：%s", vid, exc)
                failed_items.append({"video_id": vid, "error": str(exc)[:80]})
    else:
        done = ai_enrich.enrich_pending_batch()
    msg = f"已完成 {done} 条 AI 增强" + (f"，{len(failed_items)} 条失败" if failed_items else "")
    return ok({"done": done, "failed_items": failed_items}, msg=msg)


@bp.post("/<int:video_id>/set-knowledge-state")
def set_knowledge_state(video_id: int):
    """1.3 知识生命周期标记：body {"state": "normal|junk|stale"}。

    junk=垃圾（检索跳过）；stale=古早（降权+标注）；normal=恢复。
    标 junk 时同步清理知识向量与图谱（防幽灵片段继续被检索）；
    normal 从 junk 恢复时重建向量。REST 与 MCP 共用 video_service 同一实现。
    """
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    state = ((request.get_json(silent=True) or {}).get("state") or "").strip()
    if state not in video_service.KNOWLEDGE_STATES:
        return fail("state 只能是 normal/junk/stale")
    video = video_service.set_knowledge_state(video_id, state)
    if video is None:
        return fail("视频不存在", code=404)
    audit_service.log("video.knowledge_state",
                      {"video_id": video_id, "state": state}, user_id=current_user.id)
    return ok(video.to_dict(), msg=video_service.KNOWLEDGE_LABELS[state])


@bp.post("/<int:video_id>/toggle-star")
def toggle_star(video_id: int):
    """R4.2 b1：⭐收藏独立标记（幂等切换，返回新状态）。

    与垃圾/古早 knowledge_state 正交：收藏只是用户偏好标记，检索加权 ×1.3。
    """
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    video.starred = not bool(video.starred)
    db.session.commit()
    audit_service.log("video.toggle_star",
                      {"video_id": video_id, "starred": bool(video.starred)},
                      user_id=current_user.id)
    return ok({"video_id": video_id, "starred": bool(video.starred)},
              msg="已收藏" if video.starred else "已取消收藏")


@bp.post("/<int:video_id>/toggle-to-learn")
def toggle_to_learn(video_id: int):
    """R4.3 c1：📚加入/移出待学习复习清单（幂等切换，与⭐收藏互不绑定）。

    状态机：加入 → learn_state=queued；移出 → 回 none（已学完保留 done 标记）。
    """
    from app.services import study_service

    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    result = study_service.toggle_to_learn(video)
    audit_service.log("video.toggle_to_learn",
                      {"video_id": video_id, "to_learn": result["to_learn"],
                       "learn_state": result["learn_state"]},
                      user_id=current_user.id)
    return ok(result, msg=result["msg"])


@bp.post("/<int:video_id>/comment-summary")
def comment_summary(video_id: int):
    """U-9（20261111）：评论观点摘要——争议话题正反方观点聚合（LLM，无评论给提示）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    try:
        import json as _json

        comments = _json.loads(video.comments or "[]")
    except Exception:
        logger.warning("评论解析失败（按无评论处理）id=%s", video_id)
        comments = []
    if not comments:
        return fail("该视频暂无评论（评论开关开启并重采后可用）", code=1002)
    text = "\n".join((c.get("text") or "")[:200] for c in comments[:50])
    try:
        from app.services import llm_client

        prompt = ("以下是某视频的热门评论，请聚合出正反方核心观点（各不超过 3 条，每条一句话）：\n\n" + text[:6000])
        # N13 修复：chat() 收 list[dict] messages——原传 str+max_tokens 恒 TypeError 被吞
        # 复审修（🔴）：chat() 返回 dict——必须取 content，旧版把元数据 dict 当摘要返回（前端渲染 JSON 串）
        result = llm_client.chat([{"role": "user", "content": prompt}], max_tokens=600) or {}
        out = result.get("content") or "（摘要生成失败）"
    except Exception as exc:
        logger.warning("评论观点摘要失败：%s", exc)
        return fail("摘要生成失败（LLM 不可用）", code=1001)
    return ok({"summary": out, "comment_count": len(comments)}, msg="观点摘要已生成")


@bp.post("/<int:video_id>/analysis")
def gen_analysis(video_id: int):
    """2.4 结构化解析（手机端 AI 解析同格式，LLM 生成——技术验证结论走此路径）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    force = bool((request.get_json(silent=True) or {}).get("force"))
    try:
        text = ai_enrich.analysis_for(video_id, force=force)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"解析生成失败：{str(exc)[:120]}", code=1001)
    return ok({"analysis": text}, msg="结构化解析已生成（核心观点/论证结构/关键结论/适用人群）")


@bp.post("/<int:video_id>/chapters")
def gen_chapters(video_id: int):
    """2.5 内容深挖：ASR 全文 → 章节大纲+金句（存 ai_extra，详情展示）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    force = bool((request.get_json(silent=True) or {}).get("force"))
    try:
        result = ai_enrich.chapters_for(video_id, force=force)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"章节生成失败：{str(exc)[:120]}", code=1001)
    db.session.refresh(video)
    return ok(result, msg=f"章节大纲已生成（{len(result['chapters'])} 章 + {len(result['quotes'])} 句金句）")


@bp.post("/<int:video_id>/set-kb")
def set_kb(video_id: int):
    """设置知识库状态（加入/移出，借鉴增强 E 控 token 成本）。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    payload = strict_json_payload()
    # P1-0c（20261111）：参数严格化——此前缺参静默默认 "excluded"（与批量端点语义相反），
    # 传 {"enabled":true}/空 body 也返回「已更新」但状态不变（假成功）；兼容 enabled 布尔写法
    if "kb_status" in payload:
        kb_status = payload.get("kb_status")
    elif "enabled" in payload:
        kb_status = "included" if payload.get("enabled") else "excluded"
    else:
        return fail("缺少 kb_status（included/excluded）或 enabled（true/false）")
    if kb_status not in ("excluded", "pending", "included"):
        return fail("非法知识库状态")
    try:
        updated = video_service.set_kb_status(video_id, kb_status)
    except ValueError as exc:
        return fail(str(exc))
    if updated is None:
        return fail("状态更新失败（请重试）", code=1001)
    # R4.3：入库后按 study_auto_generate 开关自动生成学习卡（钩子全容错不阻断）
    if updated is not None and kb_status == "included":
        from app.services import study_service

        study_service.maybe_auto_generate(video_id, current_user.id)
    return ok(updated.to_dict(), msg="知识库状态已更新")


@bp.post("/batch-set-kb")
def batch_set_kb():
    """批量设置知识库状态（R4.1：全选/多选一键入库，替代前端循环 N 次单条请求）。

    单条失败不阻断后续（逐条独立提交），响应附失败明细。
    """
    payload = strict_json_payload()
    ids = [int_param(i) for i in (payload.get("video_ids") or [])]
    kb_status = payload.get("kb_status") or "included"
    if not ids:
        return fail("缺少 video_ids")
    if kb_status not in ("excluded", "pending", "included"):
        return fail("非法知识库状态")
    done = 0
    failed_items = []
    for vid in ids:
        if _owned(vid) is None:
            failed_items.append({"id": vid, "error": "不存在或无权限"})
            continue
        try:
            updated = video_service.set_kb_status(vid, kb_status)
            if updated is not None:
                done += 1
        except Exception as exc:
            logger.warning("批量 set-kb 单条失败 id=%s：%s", vid, exc)
            failed_items.append({"id": vid, "error": str(exc)[:120]})
    result = {"done": done, "failed": len(failed_items)}
    if failed_items:
        result["failed_items"] = failed_items
    return ok(result, msg=f"已更新 {done} 条知识库状态")


@bp.post("/<int:video_id>/confirm-folder")
def confirm_folder(video_id: int):
    """确认 AI 分类建议（或直接指定 folder_id），AC-5.5-3。"""
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    payload = strict_json_payload()
    folder_id = payload.get("folder_id") or video.folder_suggest_id
    if not folder_id:
        return fail("没有可确认的分类（请直接指定 folder_id）")
    # 复审修（🟡）：int 裸转换+目标分类存在校验（防悬挂引用——SQLite 不强制外键）
    try:
        fid = int(folder_id)
    except (TypeError, ValueError):
        return fail("folder_id 必须是数字")
    from app.models import Folder as _Folder

    if db.session.get(_Folder, fid) is None:
        return fail("目标分类不存在")
    video.folder_id = fid
    video.folder_status = "confirmed"
    db.session.commit()
    # 同步已入库片段的 folder_id
    if video.kb_status == "included":
        from app.services import embedding_service

        embedding_service.update_folder_for_chunks(video.id, video.folder_id)
    # R4.1 修复：确认分类后 .md 镜像跟着搬家（此前漏调，文件滞留旧目录）
    from app.services import library_export

    library_export.schedule_export(video.id)
    return ok(video.to_dict(), msg="分类已确认")


@bp.post("/batch-confirm-folder")
def batch_confirm_folder():
    """批量确认 AI 分类建议（PRD 5.5 支持批量确认）。"""
    payload = strict_json_payload()
    ids = [int_param(i) for i in (payload.get("video_ids") or [])]
    if not ids:
        # 无指定则确认全部「有建议且待确认」的
        pending = VideoCard.query.filter(
            VideoCard.user_id == current_user.id,
            VideoCard.folder_status == "pending",
            VideoCard.folder_suggest_id.isnot(None),
        ).all()
        ids = [v.id for v in pending]
    done = 0
    changed: list[int] = []
    for vid in ids:
        video = _owned(vid)
        if video and video.folder_suggest_id and video.folder_status == "pending":
            video.folder_id = video.folder_suggest_id
            video.folder_status = "confirmed"
            done += 1
            changed.append((video.id, video.kb_status))
    db.session.commit()
    # R4.1 修复：批量版与单条版对齐——切块分类同步 + .md 搬家（此前两者都漏）
    from app.services import embedding_service, library_export

    for vid, kb in changed:
        if kb == "included":
            embedding_service.update_folder_for_chunks(vid, db.session.get(VideoCard, vid).folder_id)
        library_export.schedule_export(vid)
    return ok({"confirmed": done}, msg=f"已批量确认 {done} 条分类")


@bp.post("/<int:video_id>/retranscribe")
def retranscribe_one(video_id: int):
    """单条重转写（v1.7.0 I4）：重新 ASR → 覆盖回填 → AI 重总结 → 重建向量。

    同步执行（单条约 30~60 秒，前端 loading 等待）。
    """
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    from app.services.asr import status as asr_status

    if asr_status().get("asr_mode") == "off":
        return fail("未检测到可用转写引擎——请先在设置安装 SenseVoice 模型或配置云 ASR", code=1002)
    payload = strict_json_payload()
    re_enrich = bool(payload.get("re_enrich", True))
    source = str(payload.get("source") or "auto").strip() or "auto"
    if source not in ("auto", "subtitle", "local", "cloud"):
        return fail("来源仅支持 auto / subtitle / local / cloud", code=1001)
    # 20261126 长视频物理约束：单条同步通道按「30~60 秒短视频」设计（docstring），
    # 98 分钟视频 CPU 本地推理需 30~50 分钟——同步 loading 必超时（实测 300/420/600s
    # 三连超时，请求挂死还占模型）。字幕/云通道秒级不拦；auto/local 走本地 ASR 才拦，
    # 给人话引导：首推云 ASR / GPU 加速（快通道），兜底批量异步（用户拍板 20261126）。
    dur_ms = int(video.duration_ms or 0)
    if source in ("auto", "local") and dur_ms > 10 * 60 * 1000:
        return fail(
            f"该视频时长 {dur_ms // 60000} 分钟，本地 CPU 转写预计需要数十分钟，同步等待会超时。"
            "推荐：① 「设置 → 模型相关」开启云 ASR（阿里 Paraformer / 硅基 SenseVoice，"
            "长视频几分钟出稿）或 GPU 加速（需 NVIDIA 显卡且组件检测通过），保存后回来重试；"
            "② 或改用「批量重转写」后台执行（进度在任务列表查看）",
            code=1002,
            data={"use_batch": True, "suggest_cloud_asr": True, "suggest_gpu": True})
    res = video_service.retranscribe_video(video_id, re_enrich=re_enrich, source=source)
    if not res.get("ok"):
        return fail(res.get("note", "重转写失败"), code=1002)
    audit_service.log("video.retranscribe", {"video_id": video_id},
                      user_id=current_user.id)
    return ok(res, msg=res.get("note", "已重新转写并回填"))


@bp.post("/retranscribe-batch")
def retranscribe_batch():
    """批量重转写（v1.7.0 I4）：body {"video_ids": [...], "re_enrich": true}。

    后台线程逐条处理；进度 GET /api/videos/retranscribe-progress 轮询。
    """
    payload = strict_json_payload()
    ids = payload.get("video_ids") or []
    try:
        ids = [int(x) for x in ids if str(x).strip().lstrip("-").isdigit()]
    except (TypeError, ValueError):
        return fail("video_ids 参数非法")
    if not ids:
        return fail("请先勾选要重转写的视频")
    from app.services.asr import status as asr_status

    if asr_status().get("asr_mode") == "off":
        return fail("未检测到可用转写引擎——请先在设置安装 SenseVoice 模型或配置云 ASR", code=1002)
    source = str(payload.get("source") or "auto").strip() or "auto"
    if source not in ("auto", "subtitle", "local", "cloud"):
        return fail("来源仅支持 auto / subtitle / local / cloud", code=1001)
    res = video_service.retranscribe_batch(ids, re_enrich=bool(payload.get("re_enrich", True)), source=source)
    if not res.get("started"):
        return fail(res.get("msg", "批量重转写启动失败"), code=409)
    audit_service.log("video.retranscribe_batch", {"count": len(ids)},
                      user_id=current_user.id)
    return ok(res, msg=res.get("msg", "批量重转写已开始"))


@bp.get("/retranscribe-progress")
def retranscribe_progress():
    """批量重转写进度（轮询：running/total/done/failed/current/errors）。"""
    return ok(video_service.retranscribe_state())


@bp.post("/<int:video_id>/ai-summary/fetch")
def ai_summary_fetch(video_id: int):
    """抓取抖音官方 AI 总结（章节要点面板）→ 存进知识卡片并重建索引。"""
    v = _owned(video_id)
    if v is None:
        return fail("视频不存在", code=404)
    if (v.platform or "") != "douyin":
        return fail("仅抖音视频支持官方 AI 总结抓取（B站导入时已直接取官方总结；YouTube 无此功能）",
                    code=1002)
    from app.services import douyin_ai_summary as das

    cookie = _active_cookie_or_empty()
    summary = das.fetch_ai_summary(str(v.aweme_id), cookie=cookie, headless=True)
    if not summary:
        summary = das.fetch_ai_summary(str(v.aweme_id), cookie=cookie, headless=False)
    if not summary:
        return fail("官方 AI 总结未取到（页面无「章节要点」面板或被风控拦截）——请稍后重试",
                    code=1002)
    v.platform_ai_summary = summary
    db.session.commit()
    try:
        from app.services import video_service as _vs

        _vs.rebuild_vectors(v.id)  # 总结恒进检索切块（可问答）
    except Exception as exc:
        logger.warning("总结入库后重建索引失败（可稍后重建）：%s", exc)
    try:
        from app.services import library_export

        library_export.schedule_export(v.id)  # 总结更新 → 重写 .md 镜像（异步容错）
    except Exception as exc:
        logger.warning("总结更新后 Markdown 镜像调度失败（不影响主流程）：%s", exc)
    return ok({"summary": summary})


@bp.post("/ai-summary/batch")
def ai_summary_batch():
    """批量补全抖音官方 AI 总结（慢速后台逐条，间隔防风控）。body: {"limit": 20}"""
    payload = strict_json_payload()
    try:
        # 三轮扫漏 P3：补下界（负数绕过上限后 SQLite LIMIT 负值=无限制→全表慢扫）
        limit = max(1, min(int(payload.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    import threading

    from app.services import douyin_ai_summary as das

    targets = [(r.id, str(r.aweme_id)) for r in VideoCard.query.filter_by(platform="douyin")
               .filter((VideoCard.platform_ai_summary.is_(None))
                       | (VideoCard.platform_ai_summary == ""))
               .limit(limit).all()]
    app_instance = current_app._get_current_object()

    def _worker():
        done = 0
        with app_instance.app_context():
            cookie = _active_cookie_or_empty()

        def _on_each(aweme_id: str, summary: str) -> None:
            nonlocal done
            if not summary:
                return
            with app_instance.app_context():
                v = VideoCard.query.filter_by(aweme_id=aweme_id).first()
                if v is None:
                    return
                v.platform_ai_summary = summary
                db.session.commit()
                vid = v.id
                try:
                    from app.services import video_service as _vs

                    _vs.rebuild_vectors(vid)
                except Exception as exc:
                    logger.warning("总结索引重建失败（可稍后重建）video=%s：%s", vid,
                                   str(exc)[:60])
                try:
                    from app.services import library_export

                    library_export.schedule_export(vid)  # 总结更新 → 重写 .md 镜像
                except Exception as exc:
                    logger.warning("Markdown 镜像调度失败（不影响主流程）video=%s：%s",
                                   vid, str(exc)[:60])
                done += 1

        # P1 优化：单浏览器会话逐条（冷启动 20s/条 → 约 5s/条），on_each 逐条落库保进度
        das.fetch_ai_summaries_batch([aweme for _, aweme in targets],
                                     cookie=cookie, on_each=_on_each)
        logger.info("批量补全官方 AI 总结完成：%s/%s", done, len(targets))

    threading.Thread(target=_worker, daemon=True, name="ai-summary-batch").start()
    return ok({"total": len(targets),
               "msg": f"已开始慢速补全 {len(targets)} 条（会话复用约 5 秒/条，可稍后刷新查看）"})


@bp.post("/<int:video_id>/rebuild-vectors")
def rebuild(video_id: int):
    """手动重建向量（编辑后校验用 / 向量失败重试入口）。

    安全修（20261118）：GET→POST——写操作走 GET 会被 <img src>/顶级导航类跨站
    触发（SameSite=Lax 不拦顶级 GET 导航）；前端与测试均未调用过 GET 形态。
    """
    video = _owned(video_id)
    if video is None:
        return fail("视频不存在", code=404)
    import time as _time

    try:
        # P2：库锁冲突退避重试（与全库重建 worker 同款；单条端点此前无重试）
        info = None
        for attempt in range(4):
            try:
                info = video_service.rebuild_vectors(video_id)
                break
            except Exception as exc:
                if "locked" in str(exc).lower() and attempt < 3:
                    _time.sleep(3 * (attempt + 1))
                    continue
                raise
    except Exception as exc:
        return fail(f"重建失败：{str(exc)[:80]}")
    if info["vector_failed"]:
        return ok(info, msg=f"已重建 {info['chunks']} 个片段，但 {info['vector_failed']} 个向量写入失败")
    return ok(info, msg=f"已重建 {info['chunks']} 个知识片段")


# ---- 内部 ----

def _extract_aweme_id(url: str) -> str:
    """从多种分享格式提取 aweme_id（v5 bug2：支持短链与整段分享文案）。

    支持：① 纯数字 ② 长链 /video/xxx /note/xxx ③ query 参数 modal_id=xxx
         ④ v.douyin.com 短链（302 展开后匹配）⑤ 整段分享文案（自动找链接）
    用户实测的两类输入：
      - 精选搜索长链（modal_id 在 & 参数里，URL 本身含空格）
      - 「8.20 C@U.yg ... https://v.douyin.com/sov4vXtYFT8/ 复制此链接...」短链文案
    """
    text = (url or "").strip()
    if text.isdigit():
        return text
    # 1) 直接在整段文本上找 ID 形态（分享文案里 URL 可能被空格/换行截断，
    #    参数部分脱离 URL，先全文匹配最稳）
    m = (
        re.search(r"modal_id=(\d+)", text)
        or re.search(r"/video/(\d+)", text)
        or re.search(r"/note/(\d+)", text)
    )
    if m:
        return m.group(1)
    # 2) 没有显式 ID → 找出文本中的链接，短链则 302 展开再匹配
    m = re.search(r"https?://[^\s\"'<>，。；]+", text)
    target = m.group(0) if m else text
    # host 后缀精确匹配（SSRF 防御：子串判断曾可被 evil.com/?x=v.douyin.com 绕过）
    _host = (urlparse(target).hostname or "").lower()
    if (_host == "v.douyin.com" or _host.endswith(".douyin.com")
            or _host.endswith("iesdouyin.com")):
        try:
            import httpx

            resp = httpx.get(
                target,
                timeout=10,
                follow_redirects=True,
                # trust_env=False：本机常挂 SOCKS 全局代理（v2rayN），httpx trust_env
                # 读到 socks5:// 会因缺 socksio 崩；抖音短链国内直连即可
                trust_env=False,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0"},
            )
            final = str(resp.url)
            # 安全修（20261118）：302 落点 host 校验（与 b23.tv 通道/imports 同款纵深）——
            # 落点不再是抖音系域名则按未识别处理，不继续提取
            _final_host = (urlparse(final).hostname or "").lower()
            if (_final_host.endswith(".douyin.com") or _final_host.endswith(".iesdouyin.com")
                    or _final_host in ("douyin.com", "iesdouyin.com")):
                m = (
                    re.search(r"/video/(\d+)", final)
                    or re.search(r"/note/(\d+)", final)
                    or re.search(r"modal_id=(\d+)", final)
                )
                if m:
                    return m.group(1)
        except Exception:
            pass  # 短链展开失败按未识别处理（外层已给引导文案）
    return ""


def _owned(video_id: int) -> VideoCard | None:
    v = db.session.get(VideoCard, video_id)
    return v if v and v.user_id == current_user.id else None


def _client_or_optional() -> DouyinClient:
    """构造客户端（v4 条1②）：有 Cookie 用之，无 Cookie 用空串公开解析——
    单条公开视频不登录也能取元数据（与 yt-dlp 同原理）；收藏夹接口才强制登录。"""
    from app.config import Config
    from app.models import DouyinAccount
    from app.services import crypto_service

    if Config.MOCK:
        return DouyinClient(mock=True)
    acc = DouyinAccount.query.filter_by(user_id=current_user.id, is_active=1).first()
    cookie = crypto_service.try_decrypt(acc.cookie_cipher) or "" if acc else ""
    return DouyinClient(cookie=cookie)  # 空 Cookie 也继续（公开解析兜底）


