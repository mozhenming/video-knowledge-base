"""
问答 API

职责：RAG 问答主接口（三分流）、会话历史、待补清单、未收录三选项动作、
     结论归档、AI 辅助创作（借鉴增强 B/D）（PRD 5.7 / AC-5.7-x）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, request

from app.api.common import strict_json_payload
from app.prompts import prompt_loader
from app.services import export_service, llm_client, qa_service
from app.utils.result import fail, ok

bp = Blueprint("qa", __name__)
logger = logging.getLogger(__name__)


def _strip_demo(result: dict) -> dict:
    """条目7：问答响应兜底过滤演示条目（演示内容不得进问答引用/卡片）。

    qa_service 检索侧已过滤，此处是 API 层双保险（防未来检索路径漏网）。
    """
    from app.extensions import db
    from app.models import VideoCard
    from app.services import mode_service

    if mode_service.want_include_demo():
        return result

    def _demo(vid) -> bool:
        if not vid:
            return False
        v = db.session.get(VideoCard, int(vid))
        return v is not None and mode_service.is_demo_record(v)

    if result.get("videos"):
        result["videos"] = [v for v in result["videos"] if not _demo(v.get("id"))]
    if result.get("sources"):
        result["sources"] = [s for s in result["sources"] if not _demo(s.get("video_id"))]
    return result


@bp.post("/ask")
def ask():
    """提问（三分流：找视频/问知识/闲聊；未收录给三选项；v1.7.0 支持附图 ≤8 张）。

    body: {"question": "...", "folder_id": 123?, "session_id": "...",
           "images": ["data:image/png;base64,...", ...]?}
    """
    payload = strict_json_payload()
    question = (payload.get("question") or "").strip()
    images = payload.get("images") or []
    if not question and not images:
        return fail("请输入问题")
    if question and not question.strip():
        question = ""
    # v1.7.0 多模态：图片 dataURL 校验（≤8 张、单张 ≤3MB base64、仅 image/）
    if images:
        if not isinstance(images, list):
            return fail("images 应为数组")
        images = [u for u in images if isinstance(u, str) and u.startswith("data:image/")]
        if len(images) > 8:
            return fail("图片最多 8 张（以模型支持为准）")
        if any(len(u) > 4 * 1024 * 1024 for u in images):
            return fail("单张图片过大（base64 后 ≤4MB）——请压缩后重试")
        if not question:
            question = "请帮我分析这几张截图的内容"
    folder_id = payload.get("folder_id") or None
    # I1 防重入：同一会话上一问未答完时拒绝新问（深度思考可能 1-3 分钟——180s TTL 兜底）
    from app.services import busy_guard

    guard_key = f"qa:{payload.get('session_id') or 'default'}"
    guard_token = busy_guard.acquire(guard_key)
    if not guard_token:
        wait = busy_guard.remaining(guard_key)
        return fail(
            f"上一条问题还在回答中——答完即可重试（深度思考可能较慢；"
            f"若长时间无响应，约 {wait} 秒后自动解锁）",
            code=409,
        )
    # 复审修（🟡）：非法 folder_id 明确 400（旧版 int 裸转换 500 兜底；isNone=不指定分类）
    if folder_id and not str(folder_id).isdigit():
        return fail("folder_id 必须是数字", code=400)
    try:
        result = qa_service.ask(
            question,
            folder_id=int(folder_id) if folder_id else None,
            session_id=payload.get("session_id"),
            deep_think=payload.get("deep_think"),
            knowledge_expand=payload.get("knowledge_expand"),
            images=images,
        )
    finally:
        busy_guard.release(guard_key, guard_token)
    return ok(_strip_demo(result))


@bp.post("/unanswered-action")
def unanswered_action():
    """未收录三选项后续动作。

    body: {"session_id": "...", "question": "...", "option": "web_search|ai_reason|skip"}
    """
    payload = strict_json_payload()
    option = payload.get("option") or "skip"
    try:
        result = qa_service.unresolved_option(
            payload.get("session_id") or "", payload.get("question") or "", option
        )
    except Exception as exc:
        return fail(str(exc), code=1001)
    # 全量审核 P2（20261120）：service 层内嵌 code=1001 走 ok() 包装后 body.code=0——
    # 拦截器 1001 分支不触发。检测内嵌 code 转 fail() 对齐全仓口径
    if isinstance(result, dict) and result.get("code") == 1001:
        return fail(result.get("answer", ""), code=1001)
    return ok(result)


@bp.get("/sessions")
def sessions():
    """会话历史列表。"""
    return ok(qa_service.list_sessions())


@bp.get("/sessions/<session_id>")
def session_messages(session_id: str):
    """会话消息列表。"""
    return ok(qa_service.list_messages(session_id))


@bp.delete("/sessions/<session_id>")
def delete_session(session_id: str):
    """删除会话数据（v3 建议4：对话数据本地保存但要能清，避免越堆越多）。"""
    from app.extensions import db
    from app.models import QARecord

    count = QARecord.query.filter_by(session_id=session_id).delete()
    db.session.commit()
    return ok({"deleted": count}, msg="会话已删除")


@bp.get("/unanswered")
def unanswered():
    """待补清单（v4 条4：带状态；?include_resolved=1 含已解决）。"""
    include = request.args.get("include_resolved") == "1"
    return ok(qa_service.list_unanswered(include_resolved=include))


@bp.patch("/unanswered/<int:item_id>")
def update_unanswered(item_id: int):
    """编辑待补条目（问题文本/备注）。"""
    payload = strict_json_payload()
    try:
        return ok(qa_service.update_unanswered(item_id, payload.get("question"), payload.get("note")))
    except LookupError as exc:
        return fail(str(exc), code=404)


@bp.delete("/unanswered/<int:item_id>")
def delete_unanswered(item_id: int):
    """删除待补条目。"""
    try:
        qa_service.delete_unanswered(item_id)
    except LookupError as exc:
        return fail(str(exc), code=404)
    return ok(msg="已删除")


@bp.post("/unanswered/<int:item_id>/resolve")
def resolve_unanswered(item_id: int):
    """标记已解决（已收藏/已弄清）。"""
    try:
        return ok(qa_service.resolve_unanswered(item_id), msg="已标记为解决")
    except LookupError as exc:
        return fail(str(exc), code=404)


@bp.post("/answer/<int:record_id>/archive")
def archive(record_id: int):
    """问答结论归档到分类知识页（借鉴增强 B）。"""
    payload = strict_json_payload()
    try:
        wiki = qa_service.archive_answer(record_id, payload.get("folder_id"))
    except (LookupError, ValueError) as exc:
        return fail(str(exc))
    return ok(wiki, msg="已归档到知识页")


@bp.post("/answer/<int:record_id>/create-note")
def create_note(record_id: int):
    """AI 辅助创作：基于回答生成学习笔记/大纲（借鉴增强 D）。

    body: {"type": "笔记|大纲"}
    """
    from app.extensions import db
    from app.models import QARecord

    record = db.session.get(QARecord, record_id)
    if record is None or record.role != "assistant":
        return fail("回答记录不存在", code=404)
    note_type = (request.get_json(silent=True) or {}).get("type", "笔记")

    if not llm_client.is_configured():
        return fail("未配置大模型，请先在设置中配置后再使用 AI 辅助创作", code=1001)
    import json

    try:
        sources = json.loads(record.sources_json or "[]")
    except json.JSONDecodeError:
        logger.warning("回答 %s 的来源 JSON 解析失败（按无引用继续生成）", record_id)
        sources = []
    # C8 大纲融合（用户拍板 A 完全合并）：「生成结构化总结」不再基于回答文本另造大纲，
    # 而是复用详情页三合一总结链（chapters_for：章节大纲+金句）——消除两个「大纲」概念。
    # 回答引用了库内视频 → 对该视频跑三合一；无引用/链路失败 → 回退基于回答文本的 note_draft。
    if note_type == "大纲":
        video_id = next((s.get("video_id") for s in sources if s.get("video_id")), None)
        if video_id:
            try:
                from app.services import ai_enrich

                data = ai_enrich.chapters_for(int(video_id))
                lines = ["# 结构化总结（三合一）", ""]
                for i, ch in enumerate(data.get("chapters") or [], start=1):
                    ts = ch.get("start_ts") or ch.get("start") or ""
                    lines.append(f"{i}. 【{ts}】{ch.get('title', '')}：{ch.get('summary', '')}")
                quotes = data.get("quotes") or []
                if quotes:
                    lines += ["", "金句："] + [f"- {q}" for q in quotes[:5]]
                return ok({"note_type": "结构化总结", "content": "\n".join(lines), "video_id": video_id},
                          msg="已生成（复用三合一总结链，与详情页口径一致）")
            except Exception as exc:
                logger.info("create-note 三合一链回退 note_draft（vid=%s）：%s", video_id, str(exc)[:120])
                # 回退：无转写/链路失败——继续走下方 note_draft（提示语义保留）
    src_titles = "；".join(s.get("title", "") for s in sources if s.get("title"))
    context = f"问题：{record.question}\n回答：{record.answer}\n引用来源：{src_titles}"
    prompt = prompt_loader.render("note_draft", qa_context=context, note_type=note_type)
    try:
        result = llm_client.chat([{"role": "user", "content": prompt}])
    except Exception as exc:
        return fail(f"生成失败：{str(exc)[:80]}", code=1001)
    return ok({"note_type": note_type, "content": result["content"]}, msg="已生成（可导出保存）")


@bp.post("/answer/<int:record_id>/export-note")
def export_note(record_id: int):
    """把生成的学习笔记导出为 Word（复用导出服务）。"""
    payload = strict_json_payload()
    content = payload.get("content") or ""
    if not content:
        return fail("笔记内容为空")
    result = export_service.export_markdown_docx(content, filename_hint="学习笔记")
    return ok(result, msg="导出成功")
