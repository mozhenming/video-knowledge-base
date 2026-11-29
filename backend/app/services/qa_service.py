# -*- coding: utf-8 -*-
"""
RAG 问答服务

职责：意图三分流执行——找视频（卡片列表）/ 问知识（片段生成答案+引用）/
     闲聊；未收录处理（三选项 + 待补清单）（PRD 5.7 / AC-5.7-1~8）。
来源标注核心原则：**citation 映射权在后端**——模型只输出片段编号 [n]，
     后端把 [n] 映射回视频卡片/时间戳并打 [知识库] 标注，模型无权自创来源。
"""
from __future__ import annotations

import json
import logging
import time
import uuid


from app.extensions import db
from app.models import QARecord, UnansweredItem, WikiPage
from app.prompts import prompt_loader
from app.services import folder_service, llm_client, rag_intent, rag_retriever

logger = logging.getLogger(__name__)


# ---- 条目7：演示数据强制排除（演示内容不得混进问答引用） ----


def _filter_demo_hits(hits: list[rag_retriever.Hit]) -> list[rag_retriever.Hit]:
    """过滤演示条目的检索命中（is_demo=1 或 demo*/mock* 前缀双保险识别）。

    演示模式放行（演示视图本来就是看演示资料）；正式模式强制排除——
    不提供 include_demo 旁路，演示内容不得进问答引用。
    """
    from app.services import mode_service

    if mode_service.want_include_demo():
        return hits
    return [
        h for h in hits
        if h.video is None or not mode_service.is_demo_record(h.video)
    ]


def _filter_demo_sources(sources: list[dict]) -> list[dict]:
    """来源明细兜底过滤（citation 映射后二次把关，演示条目不得进问答引用）。"""
    from app.models import VideoCard
    from app.services import mode_service

    if mode_service.want_include_demo():
        return sources

    def _demo(vid) -> bool:
        if not vid:
            return False
        v = db.session.get(VideoCard, int(vid))
        return v is not None and mode_service.is_demo_record(v)

    return [s for s in sources if not _demo(s.get("video_id"))]


def _kg_hits(docs: list[dict], limit: int = 4) -> list[rag_retriever.Hit]:
    """把 LightRAG 的 DC 片段映射回本地 chunk（图谱命中必须可引用）。

    doc_id 约定 `platform:aweme_id`；junk 跳过、stale 降权（与 RRF 通道一致）。
    映射不到本地视频/chunk 的条目直接丢弃——不把无源文本当证据。
    """
    from app.models import KnowledgeChunk, VideoCard

    out: list[rag_retriever.Hit] = []
    seen: set[int] = set()
    for rank, doc in enumerate(docs or [], start=1):
        platform, _, aweme_id = (doc.get("doc_id") or "").partition(":")
        if not platform or not aweme_id:
            continue
        video = VideoCard.query.filter_by(platform=platform, aweme_id=aweme_id).first()
        if video is None or video.deleted_at is not None:
            continue
        state = video.knowledge_state or "normal"
        if state == "junk":
            continue
        chunk = (
            KnowledgeChunk.query.filter_by(video_id=video.id)
            .order_by(KnowledgeChunk.chunk_index)
            .first()
        )
        if chunk is None or chunk.id in seen:
            continue
        seen.add(chunk.id)
        score = rag_retriever.W_KG / (rag_retriever.RRF_K + rank)
        if state == "stale":
            score *= 0.5
        out.append(rag_retriever.Hit(
            chunk=chunk, score=score, video=video, stale=state == "stale"
        ))
        if len(out) >= limit:
            break
    return out


def ask(
    question: str,
    folder_id: int | None = None,
    session_id: str | None = None,
    deep_think: bool | None = None,
    knowledge_expand: bool | None = None,
    images: list[str] | None = None,
    zero_token: bool | None = None,
) -> dict:
    """问答主入口。

    参数：question — 用户问题
          folder_id — 界面限定分类（可空）
          session_id — 会话 id（空则新建）
          deep_think — 深度思考开关（None 时用设置默认 deep_think_qa）
          knowledge_expand — 知识扩展开关（v4 条4）：关=严格仅知识库；
              开=知识库为主+模型为辅，回答分段标注 [知识库]/[AI补充]
          zero_token — 0token 直出开关（BUG-13 修 20261129）：开=完全跳过 LLM
              （片段直出+身份证命中+寒暄），未收录只给「转搜索/记录待补」；
              关（默认）=LLM 为主 0token 为辅。None 时读设置默认 zero_token_qa
    返回：{"intent", "answer", "videos", "sources", "options", "session_id", "reasoning",
           "generated_by": "llm"|"zero_token"——生成方式标注（气泡角标用）}
    """
    started = time.time()
    session_id = session_id or uuid.uuid4().hex
    intent_result = rag_intent.classify(question, folder_id)
    # 开关类参数：请求指定优先，否则读设置默认（与 deep_think 同构）
    from app.services import settings_service

    if deep_think is None:
        deep_think = settings_service.get("deep_think_qa", "0") == "1"
    if knowledge_expand is None:
        knowledge_expand = settings_service.get("knowledge_expand_qa", "0") == "1"
    if zero_token is None:
        zero_token = settings_service.get("zero_token_qa", "0") == "1"
    if zero_token:
        deep_think = False  # 0token 与深度思考互斥（深度思考必走 LLM）

    # 会话历史落库（user 轮）——图片附注（多模态二期：图片不落库，仅计数留痕）
    images = [u for u in (images or []) if isinstance(u, str)][:8]
    if images:
        question = f"{question}\n（附 {len(images)} 张截图）"
        _save(session_id, "user", question=question)
    else:
        _save(session_id, "user", question=question)

    if intent_result.intent == "chitchat":
        answer = (
            "你好，我是你的视频知识库助手。可以问我：\n"
            "· 「我收藏过 XX 吗」——帮你找回收藏过的视频\n"
            "· 「XX 怎么实现」——基于知识库内容回答\n"
            "也可以直接去「智能搜索」找新教程。"
        )
        _save(session_id, "assistant", answer=answer, intent="chitchat",
              generated_by="zero_token")
        return {
            "intent": "chitchat",
            "answer": answer,
            "videos": [],
            "sources": [],
            "options": [],
            "session_id": session_id,
            "reasoning": "",  # 统一契约：所有路径都返回 reasoning
            "generated_by": "zero_token",  # BUG-13：寒暄本就零 LLM
        }

    if intent_result.intent == "inventory":
        return _inventory(question, intent_result, session_id, started)

    if intent_result.intent == "find_video":
        return _find_video(question, intent_result, session_id, started,
                           zero_token=bool(zero_token))

    return _ask_knowledge(
        question,
        intent_result,
        session_id,
        started,
        deep_think=bool(deep_think),
        knowledge_expand=bool(knowledge_expand),
        images=images,
        zero_token=bool(zero_token),
    )


def _verify_hits(question: str, pairs: list[tuple[dict, dict]]) -> list[tuple[dict, dict]] | None:
    """LLM 相关性校验：过滤只字面撞词、主题无关的弱命中（v11 修「问 Claude 答 GPT」错配）。

    参数：pairs — (video_dict, source_dict) 同序对
    返回：过滤后的 pairs；LLM 不可用/解析失败返回 None（维持规则结果，不阻断）
    """
    if not pairs or not llm_client.is_configured():
        return None
    try:
        cand_lines = []
        for v, _ in pairs[:5]:
            kws = v.get("ai_keywords") if isinstance(v.get("ai_keywords"), list) else []
            cand_lines.append(
                f"- id={v['id']} 标题：《{(v.get('title') or '')[:50]}》｜"
                f"关键词：{'、'.join(str(k) for k in kws[:8])}｜"
                f"摘要：{(v.get('ai_summary') or v.get('desc_text') or '')[:90]}"
            )
        prompt = prompt_loader.render(
            "qa_verify_hits", question=question, candidates="\n".join(cand_lines)
        )
        data = llm_client.chat_json([{"role": "user", "content": prompt}])
        related = {int(x) for x in (data.get("related_ids") or []) if str(x).isdigit()}
        # 语义区分（对账实锤 20261120 + 审核 P2 两轮）：
        #   related_ids == []（显式空列表）= 模型明确判「全部不相关」→ 过滤全部（诚实未收录）
        #   related_ids == null / 缺失 / 全非数字 = 模型输出异常 → 回落规则结果（防误杀）
        #   related_ids 全越界（编号不在候选内）= 模型幻觉编号 → 回落规则结果（对齐 _filter_hits_by_llm）
        if not related:
            if isinstance(data.get("related_ids"), list) and len(data["related_ids"]) == 0:
                logger.info("命中相关性校验：模型判全部不相关，过滤全部（问题：%s）",
                            question[:30])
                return []
            logger.info("命中相关性校验：模型输出异常（related_ids 缺失/null/全非数字/全越界），维持规则结果（问题：%s）",
                        question[:30])
            return None
        return [(v, s) for v, s in pairs if v["id"] in related]
    except Exception as exc:
        logger.info("命中相关性校验失败（维持规则结果）：%s", exc)
        return None


def _find_video(question: str, intent: rag_intent.IntentResult, session_id: str,
                started: float, zero_token: bool = False) -> dict:
    """找视频：混合检索命中 → 相关性校验 → 返回身份证卡片 [知识库]；未命中 → 未收录三选项。"""
    hits = _filter_demo_hits(rag_retriever.hybrid_search(  # 条目7：演示条目不进问答引用
        " ".join(intent.keywords) or question, folder_id=intent.folder_id, top_k=5
    ))
    if not hits:
        return _unanswered(question, intent, session_id, started, zero_token=zero_token)

    pairs = []
    seen = set()
    for hit in hits:
        v = hit.video
        if v is None or v.id in seen:
            continue
        seen.add(v.id)
        pairs.append((v.to_dict(), {
            "type": "知识库",
            "video_id": v.id,
            "chunk_id": hit.chunk.id,
            "ts_ms": hit.chunk.start_ts_ms,
            "title": v.title,
            "video_url": v.video_url,
            "stale": hit.stale,  # 1.3：古早来源标记
        }))

    # LLM 相关性校验：字面撞词的弱命中不算「找到了」（无 LLM 时跳过，维持规则结果）
    # BUG-13：0token 模式跳过（校验走 LLM，与零直出互斥）
    verified = None if zero_token else _verify_hits(question, pairs)
    if verified is not None:
        pairs = verified
        if not pairs:
            return _unanswered(question, intent, session_id, started, zero_token=zero_token)

    videos = [v for v, _ in pairs]
    sources = _filter_demo_sources([s for _, s in pairs])  # 条目7：引用来源兜底过滤
    titles = "、".join(f"《{v['title'][:30]}》" for v in videos[:3])
    # 1.3 三种回答口径：全古早（单独标注可展开）/ 混有古早（注明）/ 正常命中
    n_stale = sum(1 for _, s in pairs if s.get("stale"))
    if n_stale == len(pairs) and pairs:
        answer = (f"仅在被标记「古早」的 {len(videos)} 个视频中找到相关内容：{titles}。"
                  f"内容可能已过时——点击卡片可展开查看，确认有用可在详情里改回「正常」。[知识库·古早]")
    else:
        answer = f"在知识库中找到 {len(videos)} 个相关视频：{titles}。点击卡片可跳转原视频。"
        if n_stale:
            answer += f"（其中 {n_stale} 条来自古早内容，可能已过时）"
        answer += "[知识库]"
    elapsed = int((time.time() - started) * 1000)
    _save(
        session_id,
        "assistant",
        answer=answer,
        intent="find_video",
        sources=sources,
        stats={"hits": len(videos), "elapsed_ms": elapsed},
        videos=videos,  # P2 修（20261118）：回放持久化——切页回来视频卡片不再消失
        generated_by="zero_token" if zero_token else "llm",
    )
    return {
        "intent": "find_video",
        "answer": answer,
        "videos": videos,
        "sources": sources,
        "options": [],
        "session_id": session_id,
        "reasoning": "",  # 统一契约
        "generated_by": "zero_token" if zero_token else "llm",
    }


def _filter_hits_by_llm(question: str, hits: list):
    """召回片段 LLM 相关性二次确认（双层确认②）：相关分 ≥6 保留，重排返回。

    单次 chat_json 摘要式打分；结果裁剪超长片段防 token 爆炸（每条 ≤300 字）。
    失败抛异常由调用方捕获降级（原样保留 hits）。
    """
    import json as _json

    from app.prompts.prompt_loader import render

    items = []
    for i, h in enumerate(hits, start=1):
        v = h.video
        items.append({
            "no": i,
            "source": (v.title if v else "未知")[:40],
            "content": h.chunk.content[:300],
        })
    prompt = render("qa_hit_filter", question=question[:300],
                    hits_json=_json.dumps(items, ensure_ascii=False))
    res = llm_client.chat_json([{"role": "user", "content": prompt}])
    # 审核修（🔴）：chat_json 返回解析后的裸 JSON（顶层 {"keep": [...]}）——旧代码取 .get("content")
    # 恒 None→keep 恒空→永远走降级保留=二次确认 100% 静默失效（表象正常极难发现）
    data = res if isinstance(res, dict) else {}
    keep_nos = set()
    for k in data.get("keep") or []:
        try:
            no = int(k.get("no"))
        except (TypeError, ValueError, AttributeError):
            continue
        if no >= 1:
            keep_nos.add(no)
    if not keep_nos:
        # N27：keep 全空=模型拿不准（候选来自检索 top，全灭不合理）——降级保留原 hits
        logger.info("召回二次确认全部不合格——降级保留原 %d 条", len(hits))
        return hits
    kept = [h for i, h in enumerate(hits, start=1) if i in keep_nos]
    if not kept:
        # 审核修（🟢）：keep_nos 全越界（编号超范围）时 kept 为空——同样降级防「未收录」误杀
        logger.info("召回二次确认保留集为空（编号越界）——降级保留原 %d 条", len(hits))
        return hits
    logger.info("召回二次确认：%d/%d 保留", len(kept), len(hits))
    return kept


def _ask_knowledge(
    question: str,
    intent: rag_intent.IntentResult,
    session_id: str,
    started: float,
    deep_think: bool = False,
    knowledge_expand: bool = False,
    images: list[str] | None = None,
    zero_token: bool = False,
) -> dict:
    """问知识：Top-K 片段 → LLM 生成答案（引用 [n]）→ 后端映射来源。

    BUG-10：max_per_video=2——分节子块可同视频多节命中，限流防刷屏挤占 top-k。
    BUG-13：zero_token=True 完全跳过 LLM——命中片段直出（标注 0token 直出）；
            未收录只给「转搜索/记录待补」两选项（AI 扩展重答置灰）。
    """
    hits = _filter_demo_hits(rag_retriever.hybrid_search(  # 条目7：演示条目不进问答引用
        " ".join(intent.keywords) or question, folder_id=intent.folder_id, top_k=6,
        max_per_video=2,
    ))
    # 2.1 知识图谱双通道：只取 DC 片段（不生成答案），映射回本地 chunk 参与融合
    kg_docs: list[dict] = []
    try:
        from app.services.knowledge_graph import kg_context

        kg_docs = kg_context(question)
    except Exception:
        logger.warning("图谱上下文获取失败（RRF 降级继续）", exc_info=True)
    if kg_docs:
        have = {h.chunk.id for h in hits}
        extra = [h for h in _filter_demo_hits(_kg_hits(kg_docs)) if h.chunk.id not in have]  # 条目7
        if extra:
            hits = _filter_demo_hits(sorted(hits + extra, key=lambda h: h.score, reverse=True)[:8])
    kg_ctx = "\n\n".join(d["content"][:400] for d in kg_docs)[:1200]
    # 评测轮双层确认②：召回后 LLM 相关性二次确认（qa_hit_filter 开关，默认开）——
    # 逐条相关分 ≥6 才保留；无 LLM/调用失败/开关关 → 原样保留（降级不影响可用性）
    # BUG-13：0token 模式跳过（二次确认走 LLM，与零直出互斥）
    try:
        from app.services import settings_service as _ss

        if _ss.get("qa_hit_filter", "1") == "1" and hits and llm_client.is_configured() \
                and not zero_token:
            hits = _filter_hits_by_llm(question, hits)
    except Exception:
        logger.warning("召回二次确认失败（原样保留）", exc_info=True)
    if not hits and not knowledge_expand:
        # 严格模式（扩展关）：无本地可引用片段 → 未收录三选项（诚实不编造）
        # BUG-13：0token 模式 AI 扩展重答置灰（重答必走 LLM）
        return _unanswered(question, intent, session_id, started, zero_token=zero_token)

    # 组装片段上下文（编号 + 来源视频标题 + 时间戳）
    lines = []
    for i, hit in enumerate(hits, start=1):
        v = hit.video
        ts = ""
        if hit.chunk.start_ts_ms:
            s = hit.chunk.start_ts_ms // 1000
            ts = f"（{s // 60:02d}:{s % 60:02d}）"
        # C7-3：笔记 chunk 标注 [笔记]（前端 tag-note 渲染；与 [知识库] 角标同体系）
        if hit.chunk.source_type == "note":
            lines.append(f"[{i}] 来源：手写笔记《{(v.title if v else '未知')[:40]}》 | 内容：{hit.chunk.content[:400]}")
        else:
            lines.append(f"[{i}] 来源视频：《{(v.title if v else '未知')[:40]}》{ts} | 内容：{hit.chunk.content[:400]}")
    snippets = "\n".join(lines)

    # BUG-10 父子块回喂：检索命中=子块（分节要点）——喂 LLM 前追加父块
    # （命中视频的 ai_summary 整篇 + 平台总结），防分节断章取义。
    # 父块段不编号（[n] 契约仍是子块级，前端 sources 映射不动）；最多回喂 3 个视频。
    parent_blocks: list[str] = []
    seen_parent: set[int] = set()
    for hit in hits:
        v = hit.video
        if v is None or v.id in seen_parent:
            continue
        if len(seen_parent) >= 3:
            break
        seen_parent.add(v.id)
        pv: list[str] = []
        if (v.ai_summary or "").strip():
            pv.append(f"完整摘要：{v.ai_summary.strip()[:800]}")
        if (v.platform_ai_summary or "").strip():
            pv.append(f"平台总结：{v.platform_ai_summary.strip()[:400]}")
        if pv:
            parent_blocks.append(
                f"《{(v.title or '未知')[:40]}》完整参考（背景，引用仍用上方 [n] 编号）：\n"
                + "\n".join(pv)
            )
    if parent_blocks:
        snippets += "\n\n== 相关视频完整参考（父块背景） ==\n" + "\n\n".join(parent_blocks)

    # 优先结合知识页（借鉴增强 A：预编译综述）
    wiki_context = ""
    if kg_ctx:
        wiki_context += f"\n\n（知识图谱关联内容）\n{kg_ctx[:1200]}"
    if intent.folder_id:
        wiki = WikiPage.query.filter_by(folder_id=intent.folder_id).first()
        if wiki and wiki.content_md:
            # 复审修（🟡）：= 覆盖 kg_ctx（图谱上下文被静默丢弃=白跑 8s 预算）——必须 +=
            wiki_context += f"\n\n（该分类已有预编译知识页，可作为背景综合参考）\n{wiki.content_md[:1500]}"

    if not llm_client.is_configured() or zero_token:
        # 无 LLM 或 0token 直出（BUG-13）：直接给片段列表（标注 [知识库]），不编造答案
        if not hits:
            return _unanswered(question, intent, session_id, started, zero_token=zero_token)
        head = ("根据已收录内容，找到以下相关片段（0token 直出，未调用大模型）：\n" if zero_token
                else "根据已收录内容，找到以下相关片段（未配置大模型，直接展示原始片段）：\n")
        answer_parts = [head]
        for i, hit in enumerate(hits[:3], start=1):
            answer_parts.append(f"[{i}] {hit.chunk.content[:150]}…")
        answer = "\n".join(answer_parts) + ("\n\n[知识库]"
                                            if zero_token
                                            else "\n\n[知识库]（配置大模型后可获得整合回答）")
        # 1.3 全古早命中：降级口径同样标注
        if hits and all(h.stale for h in hits):
            answer = "【以下内容仅来自被标记「古早」的视频，可能已过时】\n" + answer
        sources = _filter_demo_sources([  # 条目7：降级路径同样不进演示条目
            {
                "type": "知识库",
                "video_id": h.video.id if h.video else None,
                "chunk_id": h.chunk.id,
                "ts_ms": h.chunk.start_ts_ms,
                "title": h.video.title if h.video else "",
                "video_url": h.video.video_url if h.video else "",
                "stale": h.stale,
            }
            for h in hits[:3]
        ])
        elapsed = int((time.time() - started) * 1000)
        _save(session_id, "assistant", answer=answer, intent="knowledge", sources=sources,
              stats={"hits": len(hits), "elapsed_ms": elapsed, "degraded": True},
              generated_by="zero_token" if zero_token else "llm")
        return {
            "intent": "knowledge",
            "answer": answer,
            "videos": [],
            "sources": sources,
            "options": [],
            "session_id": session_id,
            "reasoning": "",  # 统一契约
            "generated_by": "zero_token" if zero_token else "llm",  # BUG-13 生成方式标注
            "degraded": True,
        }

    # 历史上下文（v3 建议4：切换模型后也能延续对话——带上本会话最近 5 轮）
    history_text = ""
    recent = (
        QARecord.query.filter_by(session_id=session_id)
        .order_by(QARecord.id.desc())
        .limit(10)
        .all()
    )
    turns = []
    for r in reversed(recent):
        if r.role == "user" and r.question:
            turns.append(f"用户问：{r.question}")
        elif r.role == "assistant" and r.answer:
            turns.append(f"助手答：{r.answer[:150]}")
    if turns:
        history_text = "\n\n（以下是本会话历史对话，供理解上下文）\n" + "\n".join(turns[-8:])

    # 知识扩展（v4 条4）：开=qa_answer_expand 模板（知识库为主模型为辅，分段标注）；
    # 关=qa_answer 模板（严格仅知识库，维持现状契约）
    template_name = "qa_answer_expand" if knowledge_expand else "qa_answer"
    snippets_block = (snippets or "（知识库暂无相关片段）") + wiki_context
    prompt = prompt_loader.render(
        template_name, question=question, snippets=snippets_block + history_text
    )
    reasoning_text = ""
    try:
        from app.services import settings_service  # N14：温度分键（默认 0.3 稳定优先）

        # v1.7.0 多模态二期：带图提问走 vision content（dataURL ≤8 张，模型不支持时报错降级）
        content = llm_client.build_vision_content(prompt, images)
        result = llm_client.chat([{"role": "user", "content": content}], thinking=deep_think,
                                 temperature=settings_service.get_float("qa_temperature", 0.3))
        answer = result["content"]
        reasoning_text = result.get("reasoning") or ""
        # 审核 P2 修（20261120）：mimo 类思考模型 content 空时 llm_client 回填
        # content=reasoning 全文——answer 与 reasoning 同源导致前端双显同一长文，
        # 且 reasoning 中 [n] 被 _map_citations 误映射为引用。去重：同源时清 reasoning
        if answer.strip() and answer.strip() == reasoning_text.strip():
            reasoning_text = ""
    except Exception as exc:
        logger.warning("问答 LLM 失败降级片段展示：%s", exc)
        result = {}  # P0 修复：失败路径 result 未绑定，下面 stats 取 total_tokens 会 UnboundLocalError -> 500
        answer = f"生成回答时模型暂时不可用，以下为检索到的片段：\n{snippets[:600]}"
        if images:
            answer += "\n\n（附图问答需要全模态模型支持——当前模型可能不支持图片输入，已降级为纯文本回答）"

    # 后端 citation 映射：把 [n] 转为来源明细（前端渲染可点击引用）
    sources = _filter_demo_sources(_map_citations(answer, hits))  # 条目7：演示条目不进问答引用
    # 1.3 全古早命中：答案前标注（诚实口径，不隐瞒来源时效）
    if hits and all(h.stale for h in hits):
        answer = "【以下内容仅来自被标记「古早」的视频，可能已过时】\n" + answer
    # 给答案打来源大标注（引用部分 [知识库]）
    if "[知识库]" not in answer:
        answer += "\n\n[知识库]"
    elapsed = int((time.time() - started) * 1000)
    _save(
        session_id,
        "assistant",
        answer=answer,
        intent="knowledge",
        sources=sources,
        reasoning=reasoning_text,  # 三轮扫漏 P2：深度思考过程入 hit_stats 供回放
        generated_by="llm",  # BUG-13：走到这里=LLM 主链生成（0token 直出在上分支已 return）
        stats={
            "hits": len(hits),
            "elapsed_ms": elapsed,
            "total_tokens": result.get("total_tokens", 0) if llm_client.is_configured() else 0,
        },
    )
    return {
        "intent": "knowledge",
        "answer": answer,
        "videos": [],
        "sources": sources,
        "options": [],
        "session_id": session_id,
        "reasoning": reasoning_text,  # 深度思考过程（空=未开启/模型不支持）
        "generated_by": "llm",  # BUG-13：走到这里=LLM 主链生成
    }


def _map_citations(answer: str, hits: list[rag_retriever.Hit]) -> list[dict]:
    """把答案中的 [n] 引用映射回视频与时间戳（映射权在后端，模型无权自创来源）。"""
    import re

    used = {int(m) for m in re.findall(r"\[(\d+)\]", answer)}
    sources = []
    for n in sorted(used):
        if 1 <= n <= len(hits):
            hit = hits[n - 1]
            v = hit.video
            sources.append(
                {
                    "type": "知识库",
                    "ref": f"[{n}]",
                    "video_id": v.id if v else None,
                    "chunk_id": hit.chunk.id,
                    "ts_ms": hit.chunk.start_ts_ms,
                    "title": v.title if v else "",
                    "video_url": v.video_url if v else "",
                    "stale": hit.stale,  # 1.3：古早来源标记（前端可标注）
                }
            )
    return sources


def _inventory(question: str, intent: rag_intent.IntentResult, session_id: str, started: float) -> dict:
    """盘点直答（K2/AQ-1）：库存类问题走 SQL 统计，不走向量检索。

    防九批 K2 实证的「检索命中当全库」误导——全库清单/统计语义必须直答。
    """
    from sqlalchemy import func

    from app.models import Folder, VideoCard

    v_base = VideoCard.query.filter_by(user_id=1, deleted_at=None).filter(VideoCard.is_demo.isnot(True))
    total = v_base.count()
    in_kb = v_base.filter(VideoCard.kb_status == "included").count()
    pending = v_base.filter(VideoCard.kb_status == "pending").count()
    uncategorized = v_base.filter(VideoCard.folder_id.is_(None)).count()
    rows = (
        db.session.query(Folder.name, func.count(VideoCard.id))
        .join(VideoCard, VideoCard.folder_id == Folder.id)
        .filter(VideoCard.user_id == 1, VideoCard.deleted_at.is_(None),
                VideoCard.is_demo.isnot(True),
                Folder.is_deleted == 0)  # 审计修复（X2）：软删分类不再进分类分布
        .group_by(Folder.name)
        .order_by(func.count(VideoCard.id).desc())
        .limit(8)
        .all()
    )
    dist = "、".join(f"{name} {n} 条" for name, n in rows) or "各分类计数均为 0（视频未归档分类）"
    answer = (
        f"当前库存：共 {total} 条视频身份证。\n"
        f"- 已入知识库（可被问答检索）：{in_kb} 条\n"
        f"- 待向量化：{pending} 条\n"
        f"- 未入库（不参与检索）：{total - in_kb - pending} 条\n"
        f"- 分类分布：{dist}\n"
        f"- 未归档分类（待确认）：{uncategorized} 条\n\n"
        f"未入库的视频不会出现在检索结果里——可在详情抽屉升级为「入知识库」，"
        f"或整夹采集时勾选「+入知识库」自动向量化。"
    )
    elapsed = int((time.time() - started) * 1000)
    _save(
        session_id,
        "assistant",
        answer=answer,
        intent="inventory",
        sources=[],
        stats={"hits": 0, "elapsed_ms": elapsed},
        generated_by="zero_token",  # 盘点=规则直答零 LLM
    )
    return {
        "intent": "inventory",
        "answer": answer,
        "videos": [],
        "sources": [],
        "stats": {"hits": 0, "elapsed_ms": elapsed},
        "session_id": session_id,
        "reasoning": "",  # 统一契约
        "generated_by": "zero_token",  # BUG-13：盘点=规则直答零 LLM
    }


def _unanswered(question: str, intent: rag_intent.IntentResult, session_id: str,
                started: float, zero_token: bool = False) -> dict:
    """未收录处理（PRD 5.7.3）：明确告知 + 三选项，绝不编造。

    v4 条4 语义修正：不再在此写待补清单——只有用户显式选「记录待补」才进清单
    （否则转搜索/知识扩展的提问也会污染待补列表）。
    BUG-13（20261129 拍板）：0token 模式未收录只给两选项——「AI 扩展重答」置灰
    （重答必走 LLM，与 0token 直出互斥）。
    """
    answer = (
        "未在知识库中收录与该问题相关的内容，我不会编造收藏事实。\n"
        "你可以选择下面的方式继续："
    )
    # EM-6：附库存口径——区分「没入库」与「库里没有」，引导归档（K2 配套）
    try:
        from app.models import VideoCard

        v_base = VideoCard.query.filter_by(user_id=1, deleted_at=None).filter(VideoCard.is_demo.isnot(True))
        total_n = v_base.count()
        in_kb = v_base.filter(VideoCard.kb_status == "included").count()
        if total_n:
            answer += (
                f"\n\n当前库存口径：共 {total_n} 条视频身份证，其中已入知识库 {in_kb} 条"
                f"（未入库的 {total_n - in_kb} 条不参与检索——可在详情抽屉升级为入知识库）。"
            )
    except Exception:
        pass  # 口径统计失败不阻断未收录主流程
    options = [
        {"key": "web_search", "label": "转智能搜索（去抖音站内找，结果标注 [网络搜索]）"},
        {"key": "ai_reason", "label": "开启知识扩展重答（知识库无内容时用模型知识，标注 [AI补充]）",
         "disabled": bool(zero_token),
         "disabled_reason": "0token 直出模式下不可用（该选项需调用大模型）——关闭 0token 开关后可用" if zero_token else ""},
        {"key": "skip", "label": "记录到待补清单（后续补收藏）"},
    ]
    elapsed = int((time.time() - started) * 1000)
    _save(
        session_id,
        "assistant",
        answer=answer,
        intent=intent.intent,
        sources=[],
        stats={"hits": 0, "elapsed_ms": elapsed},
        unanswered=False,  # v4：待补清单仅由用户选「记录待补」时写入 UnansweredItem
        options=options,  # P2 修（20261118）：回放持久化——三选项切页回来不再消失
        generated_by="zero_token" if zero_token else "llm",
    )
    return {
        "intent": intent.intent,
        "answer": answer,
        "videos": [],
        "sources": [],
        "options": options,
        "session_id": session_id,
        "reasoning": "",  # 统一契约
        "unanswered": True,
        "generated_by": "zero_token" if zero_token else "llm",
    }


def unresolved_option(session_id: str, question: str, option: str) -> dict:
    """处理未收录三选项的后续动作（v4 条4 语义收口）。

    option: web_search（跳转搜索）/ ai_reason（知识扩展重答）/ skip（记录待补）
    """
    if option == "web_search":
        return {
            "answer": "已为你准备好跳转：请打开「智能搜索」页粘贴该需求，搜索结果将标注 [网络搜索] 并支持一键入库。",
            "goto": "search",
            "prefill_query": question,
        }
    if option == "ai_reason":
        # 知识扩展重答（v4 条4⑤：修「称以下是片段却没注入片段」的 prompt 谎言）
        if not llm_client.is_configured():
            return {"answer": "未配置大模型，请先在设置中配置后再使用知识扩展回答。", "code": 1001}
        # 先真实检索一次（有片段就注入、没有就明示）
        intent_result = rag_intent.classify(question)
        hits = _filter_demo_hits(rag_retriever.hybrid_search(  # 条目7：演示条目不进问答引用
            " ".join(intent_result.keywords) or question,
            folder_id=intent_result.folder_id,
            top_k=3,
        ))
        if hits:
            lines_list = []
            for i, hit in enumerate(hits, start=1):
                v = hit.video
                lines_list.append(
                    f"[{i}] 来源视频：《{(v.title if v else '未知')[:40]}》 | 内容：{hit.chunk.content[:300]}"
                )
            snippets = "\n".join(lines_list)
        else:
            snippets = "（知识库暂无相关片段，请主要依据你的通用知识回答，并全部标注 [AI补充]）"
        prompt = prompt_loader.render("qa_answer_expand", question=question, snippets=snippets)
        try:
            result = llm_client.chat([{"role": "user", "content": prompt}])
            sources = _filter_demo_sources([  # 条目7
                {
                    "type": "知识库",
                    "video_id": h.video.id if h.video else None,
                    "chunk_id": h.chunk.id,
                    "title": h.video.title if h.video else "",
                    "video_url": h.video.video_url if h.video else "",
                    # 报告#20微：知识扩展路径补时间戳，引用跳转才能定位到片段（对齐 _map_citations）
                    "ts_ms": h.chunk.start_ts_ms,
                }
                for h in hits
            ])
            return {"answer": result["content"], "sources": sources}
        except Exception as exc:
            return {"answer": f"知识扩展回答失败：{exc}", "code": 1001}
    if option == "skip":
        # 仅此处写入待补清单（v4 条4④：转搜索/知识扩展不再污染清单）
        item = UnansweredItem(
            user_id=1, question=question, session_id=session_id or None, status="pending"
        )
        db.session.add(item)
        db.session.commit()
        return {"answer": "已记录到待补清单，建议后续为该主题补充收藏。", "unanswered_id": item.id}
    return {"answer": "已忽略。"}


def list_unanswered(include_resolved: bool = False) -> list[dict]:
    """待补清单（PRD 5.7.3 / v4 条4：支持状态与增删改查）。"""
    q = UnansweredItem.query.filter_by(user_id=1)
    if not include_resolved:
        q = q.filter_by(status="pending")
    items = q.order_by(UnansweredItem.id.desc()).limit(100).all()
    return [i.to_dict() for i in items]


def update_unanswered(item_id: int, question: str | None = None, note: str | None = None) -> dict:
    """编辑待补条目（问题文本/备注）。"""
    item = db.session.get(UnansweredItem, item_id)
    if item is None:
        raise LookupError("条目不存在")
    if question is not None and question.strip():
        item.question = question.strip()
    if note is not None:
        item.answered_note = note
    db.session.commit()
    return item.to_dict()


def delete_unanswered(item_id: int) -> None:
    """删除待补条目。"""
    item = db.session.get(UnansweredItem, item_id)
    if item is None:
        raise LookupError("条目不存在")
    db.session.delete(item)
    db.session.commit()


def resolve_unanswered(item_id: int) -> dict:
    """标记待补条目已解决（已收藏/已弄清）。"""
    item = db.session.get(UnansweredItem, item_id)
    if item is None:
        raise LookupError("条目不存在")
    from datetime import datetime

    item.status = "resolved"
    item.resolved_at = datetime.now()
    db.session.commit()
    return item.to_dict()


def list_sessions() -> list[dict]:
    """会话历史列表（前端侧栏）。"""
    from app.services import mode_service

    q = (
        db.session.query(
            QARecord.session_id,
            db.func.min(QARecord.created_at).label("first_at"),
            db.func.max(QARecord.created_at).label("last_at"),
        )
        .filter(QARecord.role == "user", QARecord.user_id == 1)
    )
    # P0-4（20261111）：正式模式隐藏演示样例会话（demo- 前缀——seed 灌的历史污染 bugv5-①）
    if not mode_service.is_demo_mode():
        q = q.filter(QARecord.session_id.notlike("demo-%"))
    # 报告#17：文档页「AI 摘要」走 docsum- 前缀独立会话——工具型提问任何模式都不混入问答历史
    q = q.filter(QARecord.session_id.notlike("docsum-%"))
    rows = (
        q.group_by(QARecord.session_id)
        .order_by(db.desc("last_at"))
        .limit(50)
        .all()
    )
    result = []
    for r in rows:
        first_q = QARecord.query.filter_by(session_id=r.session_id, role="user").first()
        result.append(
            {
                "session_id": r.session_id,
                "title": (first_q.question or "未命名会话")[:40],
                "last_at": r.last_at.isoformat() if r.last_at else None,
            }
        )
    return result


def list_messages(session_id: str) -> list[dict]:
    """会话消息列表。"""
    records = (
        QARecord.query.filter_by(session_id=session_id)
        .order_by(QARecord.id)
        .all()
    )
    return [r.to_dict() for r in records]


def _save(
    session_id: str,
    role: str,
    question: str = "",
    answer: str = "",
    intent: str = "",
    sources: list | None = None,
    stats: dict | None = None,
    unanswered: bool = False,
    videos: list | None = None,
    options: list | None = None,
    reasoning: str = "",
    generated_by: str = "",
) -> None:
    """问答记录落库（失败不阻断回答）。

    P2 修（20261118）：videos/options 一并入 hit_stats——会话回放此前丢失
    视频卡片与「未收录三选项」（QARecord 只存 question/answer/sources）。
    三轮扫漏 P2（20261120）：reasoning 同样入 hit_stats——深度思考过程回放不丢失。
    BUG-13（20261129）：generated_by 入 hit_stats——回放时角标恢复。
    """
    try:
        from app.utils.context import current_uid

        uid = current_uid()
        stats = dict(stats or {})
        if generated_by:
            stats["generated_by"] = generated_by
        if videos:
            stats["videos"] = videos
        if options:
            stats["options"] = options
        if reasoning:
            stats["reasoning"] = reasoning
        record = QARecord(
            user_id=uid,
            session_id=session_id,
            role=role,
            question=question or None,
            answer=answer or None,
            intent=intent or None,
            sources_json=json.dumps(sources or [], ensure_ascii=False),
            hit_stats=json.dumps(stats or {}, ensure_ascii=False),
            unanswered_flag=1 if unanswered else 0,
        )
        db.session.add(record)
        db.session.commit()
    except Exception:
        logger.exception("问答记录落库失败")
        db.session.rollback()


def archive_answer(record_id: int, folder_id: int | None = None) -> dict:
    """问答结论归档（借鉴增强 B）：把回答追加到对应分类知识页归档区。"""
    record = db.session.get(QARecord, record_id)
    if record is None or record.role != "assistant":
        raise LookupError("回答记录不存在")
    # 确定归属分类：优先显式指定，其次第一个引用来源的视频分类
    if folder_id is None:
        try:
            sources = json.loads(record.sources_json or "[]")
        except json.JSONDecodeError:
            logger.warning("回答 %s 的来源 JSON 解析失败（按无引用确定分类）", record_id)
            sources = []
        for s in sources:
            if s.get("video_id"):
                from app.models import VideoCard

                video = db.session.get(VideoCard, s["video_id"])
                if video and video.folder_id:
                    folder_id = video.folder_id
                    break
    if folder_id is None:
        raise ValueError("无法确定归档分类：该回答没有引用来源视频，请手动选择分类")

    from app.services import wiki_service

    wiki = wiki_service.append_archive(folder_id, record.question or "", record.answer or "")
    return wiki.to_dict()
