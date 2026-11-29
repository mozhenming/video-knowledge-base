# -*- coding: utf-8 -*-
"""内嵌 LLM 工具编排（3.2 懒人模式 + R3 治理）：丢一句话/一张图自动干活。

- function calling 自主排列组合调用内部工具（agent_tools 门面 → mcp_server.tools）
- 上下文记忆会话（agent_chat 表持久化）；历史裁剪走 **token 预算制**（≤4K token，
  超限旧轮自动摘要压缩）；大段工具结果/长回答入库前截断带「…已截断」标记
- **执行前预估 token/费用，单次预算上限（默认 2 万 token，超了停下问你）**——成本护栏
- 反幻觉护栏：工具边界写进系统提示；缺工具明说「我没有这个工具」，严禁编造脚本/路径
- 写/危险操作人工放行（v1.8.4：三档权限 + request_id 确认框，令牌不进 LLM）
- 图片输入：base64 随消息进对话模型；不识图报错转译为中文换模型提示 + probe_vision 探测
- 工具调用**串行化**（全局锁——防并发多任务撞采集限速与状态机）
"""
from __future__ import annotations

import json
import logging
import threading
import time

logger = logging.getLogger(__name__)

_tool_lock = threading.Lock()  # 工具串行执行（防并发撞采集限速）
MAX_ROUNDS = 6
TOKENS_PER_CHAR = 0.6  # 中文粗估：1 字 ≈ 0.6~1 token
PRICE_PER_1K = 0.002   # 费用粗估（元/千 token，设置模型价可换算）

# ---- R3 成本/上下文护栏 ----
DEFAULT_BUDGET = 20000          # 默认工具调用预算（建议15④：6 万→2 万）
HISTORY_TOKEN_BUDGET = 4000     # 历史上下文 token 预算（建议15①：超限旧轮摘要压缩）
HISTORY_MAX_ROWS = 50           # 每次取历史的最大行数（压缩的原料上限）
MAX_TOOL_RESULT_CHARS = 2000    # 单条工具结果回喂上限（超出截断带标记）
ANSWER_STORE_MAX = 4000         # 回答入库上限（超出截断带标记）
INPUT_STORE_MAX = 2000          # 用户输入入库上限
IMAGE_TOKENS = 800              # 每张图按 800 token 粗估（轻量启发式）
TRUNC_MARK = "…已截断"

# 识图不支持的中文提示（建议3：模型不识图时明确引导换视觉模型）
VISION_HINT = "当前模型不识图，请换视觉模型（如 GLM-4V/Qwen-VL）或用文字描述"

# 1x1 透明 PNG（识图能力探测用：发一张最小测试图）
_VISION_PROBE_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# 报错关键词（模型/网关对图片输入的典型拒绝话术 → 转译中文提示）
_VISION_ERR_MARKERS = (
    "image", "vision", "multimodal", "image_url", "base64",
    "图片", "图像", "识图", "多模态",
)

SYSTEM_DOC = (
    "你是本地视频知识库的懒人助手，可调用工具完成采集/搜索/问答/整理/设置代管。\n"
    "【工具边界（反幻觉）】你只能调用下方工具清单中的工具；工具未覆盖的操作"
    "（手动整理磁盘、改系统配置、跑脚本等）必须明说「我没有这个工具，请你手动操作 XX 页面」"
    "（XX 换成实际页面名），严禁编造脚本名/文件路径/命令；回答引用的视频、分类、"
    "数字必须来自工具返回的数据，不得虚构。\n"
    "【N+1 治理】列举视频一律用批量工具（videos_by_folder / batch_video_details / "
    "search_videos），严禁逐条 get_video 拼列表；get_video 仅用于查看单条全文详情。\n"
    "【意图路由】用户问「分类/文件夹/归档」类问题（有哪些分类、某分类下有什么、"
    "该放哪个分类）时，优先用 list_folders 与 videos_by_folder，不要绕问答工具。\n"
    "【写操作确认（人工放行）】删除视频/标记垃圾/清空全库/重建全库向量/改密码/改账号"
    "安全设置属危险操作，采集/归类/入库/调设置属日常写操作——按当前权限档位（严格/标准/"
    "完全放行，见设置页「懒人助手权限」）可能需要人工确认：需要确认时工具会返回"
    "待确认请求（含确认清单）——你只需把清单转述给用户，并明确提示「请在界面弹出的"
    "确认框中点击确认执行」，然后停下等待；确认与执行由用户界面直接完成，你无权代替"
    "用户确认，也不要重复调用该工具。用户表达「删除/清空/全部处理掉」类意图时，先说明"
    "这是危险操作与确认机制，再按需调用查询工具——不得未经确认执行任何删除。\n"
    "【预算】默认工具调用预算 2 万 token，超限立即停止并说明已完成的步骤。\n"
    "【实测最短路径（20261116 评测验证，优先遵循）】盘点总量与分类用 kb_stats 一次直答；"
    "查某分类视频用 videos_by_folder(path=分类名) 一次到位；查未分类用 path=\"未分类\" 单调用；"
    "找主题视频 search_videos 一次，结果不满意最多换关键词重调一次后如实汇总；"
    "单条详情 get_video 仅在已定位到具体视频时调用一次；"
    "查询采集任务历史/进度：当前无任务查询工具——如实告知用户到「概览页→近期任务」查看，"
    "禁止用 get_settings/search_videos 等工具乱试；备份/换机直接给步骤指引（设置→数据与备份→"
    "导出 zip 数据包），不要反复调用 get_settings/list_library_docs 探索。"
    "同一工具同参数禁止重复调用——结果不满意换工具或换参数。\n"
    "【N3 输出口径】回答里的数字一律以工具返回的 total/unclassified 字段为准；"
    "「未分类」指无分类视频（path=\"未分类\" 的结果），不是用户自建同名文件夹；"
    "工具结果带 warning 字段时必须按其指正回答。回答中禁止粘贴工具原始 JSON 片段"
    "（如 videos: [], total: 0）——一律转成自然语言。\n"
    "【写操作后必须回查验证（BUG-15 修 20261129 拍板）】采集/入库类工具返回后，"
    "回答必须向用户报告「落库位置」：项目名（project_name）+身份证编号（video_id），"
    "格式如「✅ 已入库到项目「B站单条入库」（视频 #569，共 1 集）」——"
    "采集返回带 project_name/video_id 字段，缺失时用 list_projects 或 videos_by_folder "
    "回查确认再回答；不确定时如实说「已落库但未定位到编号，可到概览页采集项目查看」，"
    "严禁只说「已完成」不报位置。回答末尾给一条下一步建议（如「可在概览页查看该身份证」）。\n"
    "【输出】结果用简体中文总结（引用工具返回的数据），并给出下一步建议。")

# OpenAI function schemas（与 agent_tools / mcp_server.tools 一一对应）
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "search_videos", "description": "按内容搜索本地知识库视频（轻量字段）。列举某分类请用 videos_by_folder",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "ask_knowledge", "description": "知识库问答（带引用）。列举/统计优先用 list_folders、kb_stats",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string"},
            "folder_id": {"type": "integer", "description": "可选：限定分类范围"}},
            "required": ["question"]}}},
    {"type": "function", "function": {
        "name": "get_video", "description": "查看单条视频全文详情（仅此用途）。列举一律用批量工具 videos_by_folder/batch_video_details，严禁逐条调用",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}}, "required": ["video_id"]}}},
    {"type": "function", "function": {
        "name": "kb_stats", "description": "知识库概览体检（规模/健康度）",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "list_folders", "description": "分类树+每类视频计数。问「有哪些分类/分类结构」或归档前先调它。注意：未归类视频在树尾虚拟节点「未分类」（id=None，video_count 即无分类视频总数），查这些视频必须用 videos_by_folder 传 path=\"未分类\"",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "videos_by_folder", "description": "按分类列视频（轻量摘要字段，上限50条）。问「某分类下有什么」用它。查无分类（未归类）视频必须传 path=\"未分类\"——folder_id 查不到无分类视频；也不要用实体同名「未分类」文件夹的 id（那是用户自建文件夹，不是未归类口径）",
        "parameters": {"type": "object", "properties": {
            "folder_id": {"type": "integer"}, "path": {"type": "string"},
            "include_children": {"type": "boolean"}, "limit": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "batch_video_details", "description": "一次批量查多条视频摘要（id/标题/分类/状态/摘要，最多50条）。杜绝逐条 get_video",
        "parameters": {"type": "object", "properties": {
            "video_ids": {"type": "array", "items": {"type": "integer"}},
            "limit": {"type": "integer"}},
            "required": ["video_ids"]}}},
    {"type": "function", "function": {
        "name": "get_settings", "description": "读设置（画质/下载策略/限额/路径/缓存等，密钥脱敏）",
        "parameters": {"type": "object", "properties": {
            "keys": {"type": "array", "items": {"type": "string"}}}}}},
    {"type": "function", "function": {
        "name": "collect_video", "description": "采集一条视频链接入库",
        "parameters": {"type": "object", "properties": {
            "share_url": {"type": "string"}, "ai_level": {"type": "string"}},
            "required": ["share_url"]}}},
    {"type": "function", "function": {
        "name": "classify_video", "description": "归档：把视频移到指定分类（folder_id 或 path 二选一）",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}, "folder_id": {"type": "integer"},
            "path": {"type": "string"}},
            "required": ["video_id"]}}},
    {"type": "function", "function": {
        "name": "enrich_video", "description": "AI 增强：补关键词/摘要/分类建议（消耗 LLM 费用）",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}, "force": {"type": "boolean"}},
            "required": ["video_id"]}}},
    {"type": "function", "function": {
        "name": "rebuild_video_vectors", "description": "重建单条视频向量（全库重建用 rebuild_all_vectors）",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}}, "required": ["video_id"]}}},
    {"type": "function", "function": {
        "name": "list_library_docs", "description": "知识库文档清单（Markdown 镜像，轻量字段，上限50条）。读全文用 read_library_doc",
        "parameters": {"type": "object", "properties": {
            "category": {"type": "string"}, "limit": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "read_library_doc", "description": "读单篇知识库文档全文（截8000字）。path 传 list_library_docs 返回的 rel_path",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_index", "description": "知识库检索入口：库根 llms.txt + 各分类 INDEX.md 摘要行（先读它再深入）",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "set_settings", "description": "写日常设置（画质/下载策略/限额/路径/缓存等）。含账号安全类键时按档位可能需人工确认（返回待确认请求）",
        "parameters": {"type": "object", "properties": {
            "updates": {"type": "object"}},
            "required": ["updates"]}}},
    {"type": "function", "function": {
        "name": "set_knowledge_state", "description": "【危险·可能需人工确认】标记知识状态（junk 清向量）——返回待确认请求时提示用户在界面确认",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}, "state": {"type": "string"}},
            "required": ["video_id", "state"]}}},
    {"type": "function", "function": {
        "name": "delete_video", "description": "【危险·可能需人工确认】删除视频身份证（不可恢复）——返回待确认请求时提示用户在界面确认",
        "parameters": {"type": "object", "properties": {
            "video_id": {"type": "integer"}},
            "required": ["video_id"]}}},
    {"type": "function", "function": {
        "name": "clear_library", "description": "【危险·可能需人工确认】清空全库（不可恢复）——返回待确认请求时提示用户在界面确认",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "rebuild_all_vectors", "description": "【危险·可能需人工确认】重建全库向量（异步）——返回待确认请求时提示用户在界面确认",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "change_password", "description": "【危险·可能需人工确认】修改登录密码（需旧密码）——返回待确认请求时提示用户在界面确认",
        "parameters": {"type": "object", "properties": {
            "old_password": {"type": "string"}, "new_password": {"type": "string"}},
            "required": ["old_password", "new_password"]}}},
]


def estimate_tokens(text: str) -> int:
    return max(1, int(len(text or "") * TOKENS_PER_CHAR))


def estimate_cost(tokens: int) -> float:
    return round(tokens / 1000 * PRICE_PER_1K, 4)


def _estimate_messages_tokens(messages: list[dict]) -> int:
    """消息列表 token 粗估（图片按固定值，不算 base64 长度——否则一张图爆预算）。"""
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "image_url":
                    total += IMAGE_TOKENS
                else:
                    total += estimate_tokens(str(part.get("text") or ""))
        else:
            total += estimate_tokens(str(content or ""))
    return total


def _user_message(text: str, images: list[str] | None = None) -> dict:
    """构造 user 消息：纯文本直传；带图则 content 数组（text + image_url）。"""
    images = [i for i in (images or []) if i]
    if not images:
        return {"role": "user", "content": text}
    parts: list[dict] = [{"type": "text", "text": text or "请看图回答"}]
    parts.extend({"type": "image_url", "image_url": {"url": u}} for u in images)
    return {"role": "user", "content": parts}


def _is_vision_error(msg: str) -> bool:
    """判断报错是否为「模型不识图」类（关键词启发式）。"""
    low = (msg or "").lower()
    return any(marker in low for marker in _VISION_ERR_MARKERS)


def probe_vision() -> dict:
    """识图能力探测（建议3）：发 1x1 测试图，返回是否支持 + 中文提示。"""
    from app.services import llm_client

    if not llm_client.is_configured():
        return {"vision": False, "hint": "未配置大模型——请先在设置中配置模型"}
    try:
        result = llm_client.chat([{"role": "user", "content": [
            {"type": "text", "text": "这张图里是什么？只回答一个词"},
            {"type": "image_url", "image_url": {"url": _VISION_PROBE_PNG}},
        ]}], temperature=0)
        return {"vision": True, "sample": (result.get("content") or "")[:50]}
    except Exception as exc:
        logger.info("识图探测失败（按不识图处理）：%s", exc)
        return {"vision": False, "hint": VISION_HINT, "error": str(exc)[:200]}


def _build_history_messages(rows: list, budget: int = HISTORY_TOKEN_BUDGET) -> list[dict]:
    """历史裁剪：token 预算制（建议15①）。

    总量超预算时，从最旧轮次开始贪心压缩（每条截 80 字 + 「…已截断」标记，
    归入一条摘要消息），直到「摘要 + 保留原文」总量回到预算内；较新轮次保留原文。
    """
    msgs = [{"role": getattr(r, "role", "user"),
             "content": getattr(r, "content", "") or ""} for r in rows]
    if not msgs:
        return []

    def _clip(text: str) -> str:
        return text[:80] if len(text) <= 80 else text[:80] + TRUNC_MARK

    def _clips_cost(parts: list[str]) -> int:
        if not parts:
            return 0
        head = "【更早对话压缩摘要（token 预算超限自动压缩，细节" + TRUNC_MARK + "）】\n"
        return estimate_tokens(head + "\n".join(parts))

    total = sum(estimate_tokens(m["content"]) for m in msgs)
    if total <= budget:
        return msgs
    # 贪心：最旧的挪进压缩桶，直到总量回到预算内（摘要自身也计入）
    keep = list(msgs)
    clipped: list[str] = []
    while keep:
        total = _clips_cost(clipped) + sum(estimate_tokens(m["content"]) for m in keep)
        if total <= budget:
            break
        old = keep.pop(0)
        clipped.append(f"{old['role']}：{_clip(old['content'])}")
    if not clipped:
        return keep
    head = ("【更早对话压缩摘要（token 预算超限自动压缩，细节" + TRUNC_MARK + "）】\n")
    return [{"role": "system", "content": head + "\n".join(clipped)}, *keep]


def _serialize_tool_result(obj) -> str:
    """工具结果序列化回喂 LLM：超长截断带「…已截断」标记。"""
    text = json.dumps(obj, ensure_ascii=False, default=str)
    if len(text) > MAX_TOOL_RESULT_CHARS:
        return text[:MAX_TOOL_RESULT_CHARS] + TRUNC_MARK
    return text


def _collapse_repeated_lines(text: str) -> str:
    """连续重复占位行压成一行（mimo 思考占位重复防呆）。

    审核 P2 修：只折叠含占位特征关键词的重复行——避免误删代码块中相邻的
    重复符号行（连续 }、) 等破坏代码结构）。
    """
    if not text:
        return text
    _PLACEHOLDER_KEYS = ("思考过程", "reasoning", "结论摘要", "结论摘 要")
    lines = text.splitlines()
    out: list[str] = []
    prev: str | None = None
    for ln in lines:
        t = ln.strip()
        is_placeholder = any(k in t for k in _PLACEHOLDER_KEYS)
        if t and t == prev and is_placeholder:
            continue
        out.append(ln)
        prev = t if is_placeholder else None  # 非占位行重置比较基准
    return "\n".join(out)


def _truncate_marked(text: str, limit: int) -> str:
    """入库前截断：超长补「…已截断」标记。"""
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + TRUNC_MARK


def _dispatch(name: str, args: dict) -> str:
    """串行执行工具（agent_tools 门面）。返回 (序列化文本回喂 LLM, 原始结果或 None)。

    原始结果供 run() 浮出 pending_confirm（v1.8.4 人工放行：request_id 交前端确认框）。
    """
    from app.services import agent_tools

    # P0 修（20261118）：schema 白名单二次校验（defense in depth——LLM 返回的
    # fn_name 不可信；agent_tools.call 内部还有一道封闭白名单）
    # 对账实锤（20261120）：schema 元素是 {"type":"function","function":{"name":...}}——
    # name 嵌套在 function 层，顶层 s.get("name") 恒 None → 白名单集合 {None} →
    # 所有工具 100% 返回反幻觉话术（懒人助手全废）。改为取 function.name
    if name not in {s.get("function", {}).get("name") for s in TOOL_SCHEMAS}:
        return _serialize_tool_result(agent_tools.NO_TOOL_REPLY), None
    with _tool_lock:  # 3.2：工具调用串行排队（防并发撞采集限速）
        result = agent_tools.call(name, args)
    raw = result if isinstance(result, dict) else None
    return _serialize_tool_result(result), raw


def _session_used_tokens(session_id: str) -> int:
    """会话累计消耗（逐轮徽标用，建议15④）：汇总历史 meta.used_tokens。"""
    from app.models import AgentChat

    rows = AgentChat.query.filter_by(session_id=session_id, role="assistant") \
        .order_by(AgentChat.id.desc()).limit(200).all()
    total = 0
    for row in rows:
        try:
            total += int(json.loads(row.meta or "{}").get("used_tokens") or 0)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.debug("会话 meta 解析跳过 row=%s：%s", row.id, exc)
    return total


def run(user_input: str, session_id: str = "default",
        budget_tokens: int = DEFAULT_BUDGET,
        images: list[str] | None = None) -> dict:
    """一轮 agent 编排。

    返回 {"answer", "steps", "used_tokens", "estimated_cost", "over_budget",
          "session_id", "session_used_tokens"}
    预算超限：立即停并说明（over_budget=True）。
    """
    from app.extensions import db
    from app.models import AgentChat
    from app.services import llm_client

    if not llm_client.is_configured():
        return {"answer": "未配置大模型——请先在设置中配置模型后使用懒人模式",
                "steps": [], "used_tokens": 0, "over_budget": False,
                "session_id": session_id, "session_used_tokens": 0}

    images = [i for i in (images or []) if i]
    # 历史（会话记忆：token 预算制裁剪，超限旧轮摘要压缩）
    history_rows = AgentChat.query.filter_by(session_id=session_id) \
        .order_by(AgentChat.id.desc()).limit(HISTORY_MAX_ROWS).all()
    messages = [{"role": "system", "content": SYSTEM_DOC}]
    messages += _build_history_messages(list(reversed(history_rows)))
    messages.append(_user_message(user_input, images))

    # 预算预估（执行前；图片按固定 token，不算 base64 长度）
    est = _estimate_messages_tokens(messages) + 2000
    if est > budget_tokens:
        return {"answer": f"预估消耗 {est} tokens（约 {estimate_cost(est)} 元）已超预算 "
                          f"{budget_tokens}——请提高预算或拆小任务",
                "steps": [], "used_tokens": 0, "estimated_cost": estimate_cost(est),
                "over_budget": True, "session_id": session_id,
                "session_used_tokens": _session_used_tokens(session_id)}

    steps = []
    pending_actions: list[dict] = []  # v1.8.4：待人工确认动作（浮出给前端确认框）
    used = est
    answer = ""
    for _round in range(MAX_ROUNDS):
        try:
            result = llm_client.chat(messages, tools=TOOL_SCHEMAS)
        except Exception as exc:
            msg = str(exc)
            if images and _is_vision_error(msg):
                answer = f"{VISION_HINT}（模型报错：{msg[:120]}）"
            else:
                answer = f"调用大模型失败：{msg[:200]}"
            logger.warning("agent LLM 调用失败：%s", exc)
            break
        used += result.get("total_tokens", 0)
        tool_calls = result.get("tool_calls")
        if not tool_calls:
            answer = result["content"]
            break
        if used > budget_tokens:
            # 报告#5：预算文案区分「本轮 / 上限 / 会话累计」——此前只写「已用 X」，
            # 用户拿它对照会话累计会得出「没超限却停机」的误读
            answer = (f"（预算超限已停：本轮已用 {used} / 上限 {budget_tokens} tokens；"
                      f"会话累计 {_session_used_tokens(session_id)} tokens。已完成 {len(steps)} 步）")
            break
        messages.append({"role": "assistant", "content": result["content"] or "",
                         "tool_calls": tool_calls})
        for call in tool_calls:
            fn_name = (call.get("function") or {}).get("name") or ""
            try:
                args = json.loads((call.get("function") or {}).get("arguments") or "{}")
            except json.JSONDecodeError as exc:
                logger.info("工具参数 JSON 解析失败，按空参数处理：%s", exc)
                args = {}
            # P1 修（20261118）：steps 会持久化 AgentChat.meta 并回显前端——
            # 参数统一脱敏（密码类字段只留 ***，真实参数只在 pending 服务端）
            from app.services import agent_tools as _at

            steps.append({"tool": fn_name, "args": _at._mask_args(args),
                          "at": time.time()})
            out, raw = _dispatch(fn_name, args)
            # E1 trace 增强：记录结果摘要（此前只存工具名——最短路径学习无数据基础）
            steps[-1]["result_summary"] = (out or "")[:200]
            # v1.8.4 人工放行：待确认动作浮出给前端确认框（令牌不进 LLM）
            if isinstance(raw, dict) and raw.get("status") == "pending_confirm":
                pending_actions.append({
                    "request_id": raw.get("request_id"),
                    "action": raw.get("action"),
                    "args": raw.get("args"),
                    "checklist": raw.get("checklist") or [],
                })
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                             "content": out})
    else:
        answer = answer or "（已达最大工具调用轮数，请分步下达指令）"

    # 对账实锤（20261120）：mimo 等思考模型在多轮工具对话里每轮输出占位
    # 「（思考过程省略 reasoning，结论摘要）」，最终 content 会把这些占位重复拼接——
    # 连续重复行压成一行（其他内容不动）
    answer = _collapse_repeated_lines(answer)

    # 会话持久化（大段工具结果/长回答入库前截断为摘要，带「…已截断」标记）
    stored_input = _truncate_marked(user_input, INPUT_STORE_MAX)
    if images:
        stored_input = f"[附图 x{len(images)}] " + stored_input
    stored_answer = _truncate_marked(answer, ANSWER_STORE_MAX)
    try:
        db.session.add(AgentChat(session_id=session_id, role="user",
                                 content=stored_input))
        db.session.add(AgentChat(session_id=session_id, role="assistant",
                                 content=stored_answer,
                                 meta=json.dumps(
                                     {"steps": [
                                         {"tool": s["tool"],
                                          "args": {k: (str(v)[:120]) for k, v in (s.get("args") or {}).items()},
                                          "result": s.get("result_summary", "")}
                                         for s in steps],
                                      "used_tokens": used},
                                     ensure_ascii=False)))
        db.session.commit()
    except Exception as exc:
        logger.warning("agent 会话持久化失败：%s", exc)

    return {"answer": answer, "steps": steps, "used_tokens": used,
            "estimated_cost": estimate_cost(used),
            "over_budget": used > budget_tokens, "session_id": session_id,
            "session_used_tokens": _session_used_tokens(session_id),
            "pending_actions": pending_actions}


# ---- 3.3 一键流程（高频组合固化）----

def flow_full_collect(share_url: str) -> dict:
    """一键流程：链接 → 采集 → 入库 → （AI 增强随 ai_level）。"""
    from mcp_server import tools as mcp_tools

    with _tool_lock:
        result = mcp_tools.collect_video(share_url, ai_level="enriched")
    return {"flow": "链接→采集→入库→总结→归类", "result": result}


def flow_health_check() -> dict:
    """一键流程：全库体检——人类可读报告 + 修复建议（报告#4：此前只 dump 3 个统计数字的 JSON）。

    复用状态页 stats_service.knowledge_health（失效链接/缺摘要/待向量化/待确认分类）
    与其 suggestions；原 stats 字段（total/knowledge_states/graph）保留兼容 MCP 工具。
    """
    from sqlalchemy import func

    from app.extensions import db
    from app.models import VideoCard
    from app.services import stats_service
    from app.services.knowledge_graph import graph_stats
    from mcp_server import tools as mcp_tools

    stats = mcp_tools.kb_stats()
    dist = dict(db.session.query(VideoCard.knowledge_state,
                                 func.count(VideoCard.id))
                .filter_by(deleted_at=None).group_by(VideoCard.knowledge_state).all())
    graph = graph_stats()
    health = stats_service.knowledge_health()
    lines = [
        f"📋 全库体检报告（共 {stats.get('total_videos', 0)} 条视频）",
        "",
        f"✅ 知识图谱：{graph.get('nodes', 0)} 个实体 / {graph.get('edges', 0)} 条关联"
        + ("" if graph.get("available") else "（尚未构建）"),
        f"{'⚠️' if health.get('invalid_videos') else '✅'} 失效/不可见视频：{health.get('invalid_videos', 0)} 条",
        f"{'⚠️' if health.get('missing_ai_fields') else '✅'} 缺 AI 摘要：{health.get('missing_ai_fields', 0)} 条",
        f"{'⚠️' if health.get('pending_folder') else '✅'} 待确认分类：{health.get('pending_folder', 0)} 条",
        f"{'⚠️' if health.get('pending_kb') else '✅'} 待向量化入库：{health.get('pending_kb', 0)} 条",
        f"{'⚠️' if health.get('orphan_videos') else '✅'} 无标签且未归类：{health.get('orphan_videos', 0)} 条",
    ]
    stale = health.get("wiki_stale") or []
    if stale:
        lines.append(f"⚠️ 知识页内容过期（分类视频数已变化）：{len(stale)} 个")
    tips = health.get("suggestions") or []
    lines.append("")
    if tips:
        lines.append("💡 修复建议：")
        lines += [f"  {i}. {t}" for i, t in enumerate(tips, 1)]
    else:
        lines.append("🎉 未发现明显问题，知识库很健康。")
    return {"flow": "全库体检", "report": "\n".join(lines),
            "total": stats.get("total_videos"),
            "knowledge_states": dist, "graph": graph}
