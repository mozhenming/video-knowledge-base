"""agent 通道工具门面（R3）：内嵌懒人助手的工具执行层。

与 mcp_server.tools 的分工：
- 工具实现全部复用 mcp_server.tools（薄封装 service 层，不重复业务逻辑）
- 本层只管 agent 通道策略：
  ① 三档权限模式（v1.8.4，对齐 agent 编程工具交互）：
     strict=改动就问（每步写操作弹人工确认）/ standard=高风险才问（默认，
     日常写自动、危险操作人工确认）/ auto=完全放行（全自动+审计+明示）。
     确认走「request_id → 前端确认框 → REST 放行」——**一次性令牌永不进
     LLM 上下文**（提示注入无从自取，20261118 安全面收口）；MCP 远端通道
     仍走 mcp_dangerous_enabled 开关+令牌（连接令牌即信任边界，见
     mcp_server.tools），两条通道互不干扰
  ② 设置键管控：日常参数按档位放行；账号安全类键归危险档
  ③ 反幻觉缺工具话术：未知名字一律回「我没有这个工具……」，不编造
"""
from __future__ import annotations

import json
import logging
import time
import uuid

logger = logging.getLogger(__name__)

# 列表类条数上限（与 mcp_server.tools 口径一致，成本护栏）
LIST_CAP = 50

TRUNC_MARK = "…已截断"

# 三档权限模式（设置键 agent_permission_mode）
MODE_STRICT = "strict"      # 改动就问：日常写+危险操作都弹人工确认
MODE_STANDARD = "standard"  # 高风险才问（默认）：日常写自动，危险操作弹确认
MODE_AUTO = "auto"          # 完全放行：全自动执行（审计留痕+对话明示）
_MODES = (MODE_STRICT, MODE_STANDARD, MODE_AUTO)

# 操作分级：daily=日常写（采集/归类/入库/普通设置）；dangerous=危险（删除/清库/改密码/安全设置）
TIER_DAILY = "daily"
TIER_DANGEROUS = "dangerous"

# LLM 可调工具封闭白名单（P0 修 20261118）：与 orchestrator TOOL_SCHEMAS 同步。
# 此前 call() 用 globals().get 任意派发公共函数——提示注入可诱导 LLM 自调
# confirm_request(request_id, approve=True) 自我放行危险操作（人工放行被击穿）。
# 现在只有登记在册的 21 个工具可达；confirm_request 仅供 REST /api/agent/confirm 调用。
_LLM_TOOLS = frozenset({
    "search_videos", "ask_knowledge", "get_video", "kb_stats",
    "list_folders", "videos_by_folder", "batch_video_details", "get_settings",
    "collect_video", "classify_video", "enrich_video", "rebuild_video_vectors",
    "list_library_docs", "read_library_doc", "list_index",
    "set_settings", "set_knowledge_state", "delete_video", "clear_library",
    "rebuild_all_vectors", "change_password",
})

# 缺工具/越界话术（反幻觉护栏：严禁编造脚本/路径）
NO_TOOL_REPLY = (
    "我没有这个工具，也不应编造脚本名或文件路径。"
    "若该操作不在工具清单内，请回答「我没有这个工具，请你手动操作 XX 页面」"
    "（XX 换成设置页/视频页等实际页面）并给出手动步骤。")

# ---- 人工放行（request_id 机制：令牌不进 LLM）----

_PENDING: dict[str, dict] = {}  # request_id -> {action, args, args_sig, checklist, expires}
_PENDING_TTL = 600.0            # 确认请求 10 分钟有效


def _mode() -> str:
    """当前权限档位（设置键 agent_permission_mode，默认 standard）。"""
    from app.services import settings_service

    m = (settings_service.get("agent_permission_mode", MODE_STANDARD) or "").strip()
    return m if m in _MODES else MODE_STANDARD


def _need_confirm(tier: str) -> bool:
    """按档位判定是否需要人工确认：strict 全问；standard 只问危险；auto 不问。"""
    mode = _mode()
    return not (mode == MODE_AUTO or (mode == MODE_STANDARD and tier == TIER_DAILY))


def _mask_args(args: dict) -> dict:
    """参数脱敏（回显给 LLM/审计用）：密码/密钥/令牌类字段遮蔽。"""
    def _mask(k: str, v):
        lk = str(k).lower()
        if any(s in lk for s in ("password", "api_key", "apikey", "token", "secret", "cookie")):
            return "***"
        return v

    return {k: _mask(k, v) for k, v in (args or {}).items()}


def _request_confirm(action: str, checklist: list[str],
                     args_echo: dict | None = None) -> dict:
    """写/危险操作第一步：登记待确认请求并返回清单（不执行、不发令牌）。

    幂等：同 action+args 已有未过期待确认请求 → 复用同一 request_id（防重复弹窗）。
    响应与审计里的参数一律脱敏（真实参数只存服务端 _PENDING）。
    """
    args = dict(args_echo or {})
    args_sig = json.dumps(args, sort_keys=True, default=str)
    now = time.time()
    for rid, p in list(_PENDING.items()):
        if now > p["expires"]:
            _PENDING.pop(rid, None)
            continue
        if p["action"] == action and p["args_sig"] == args_sig:
            rid_keep = rid
            break
    else:
        rid_keep = uuid.uuid4().hex[:12]
        _PENDING[rid_keep] = {
            "action": action, "args": args, "args_sig": args_sig,
            "checklist": checklist, "expires": now + _PENDING_TTL,
        }
    from app.services import audit_service

    audit_service.log("agent.confirm_requested",
                      {"request_id": rid_keep, "action": action, "args": _mask_args(args)})
    return {
        "status": "pending_confirm",
        "request_id": rid_keep,
        "action": action,
        "args": _mask_args(args),
        "checklist": checklist,
        "hint": "已提交待确认——请提示用户在界面弹出的确认框中点击「确认执行」。"
                "你无权代替用户确认，也不需要重试调用本工具（确认后由用户界面直接放行执行）。",
    }


def confirm_request(request_id: str, approve: bool = True) -> dict:
    """人工放行入口（REST /api/agent/confirm 调用）：执行或取消待确认请求。

    一次性：取出即焚；过期/不存在给中文错误。approve=False=用户点「取消」。
    """
    p = _PENDING.pop((request_id or "").strip(), None)
    if p is None:
        return {"status": "error",
                "message": "确认请求不存在或已处理过（一次性）——请重新发起操作"}
    if time.time() > p["expires"]:
        return {"status": "error",
                "message": "确认请求已过期（10 分钟）——请重新发起操作"}
    from app.services import audit_service

    action = p["action"]
    if not approve:
        audit_service.log("agent.confirm_cancelled", {"request_id": request_id, "action": action})
        return {"status": "cancelled", "action": action,
                "msg": "已取消，未执行任何操作"}
    try:
        result = _EXEC_ACTIONS[action](p["args"])
    except Exception as exc:
        logger.warning("确认放行执行失败 %s：%s", action, exc)
        return {"status": "error", "action": action,
                "message": f"执行失败：{str(exc)[:200]}"}
    audit_service.log("agent.confirm_approved",
                      {"request_id": request_id, "action": action, "args": _mask_args(p["args"])})
    return {"status": "ok", "action": action,
            "result": result, "msg": "已确认执行"}


def _gate_exec(action: str, tier: str, args: dict, checklist: list[str]) -> dict:
    """统一放行闸门：按档位直接执行或登记人工确认。

    - 无需确认 → 执行体直跑；auto 档危险操作结果附加明示+审计
    - 需要确认 → 返回 pending_confirm（request_id 机制）
    """
    if _need_confirm(tier):
        return _request_confirm(action, checklist, args)
    try:
        result = _EXEC_ACTIONS[action](args)
    except Exception as exc:
        logger.warning("工具执行失败 %s：%s", action, exc)
        return {"status": "error", "message": f"工具执行失败：{str(exc)[:200]}"}
    if tier == TIER_DANGEROUS and _mode() == MODE_AUTO:
        result = dict(result or {})
        result["notice"] = "⚠️ 已自动执行（完全放行模式）——操作留有审计记录"
        from app.services import audit_service

        audit_service.log("agent.auto_executed",
                          {"action": action, "args": _mask_args(args)})
    return result


def _video_title(video_id: int) -> str:
    """查标题用于确认清单（查不到返回占位，不阻断流程）。"""
    from app.extensions import db
    from app.models import VideoCard

    v = db.session.get(VideoCard, int(video_id))
    return (v.title or "")[:40] if v is not None else ""


# ---- 危险动作执行体（复用 service 层）----


def _exec_delete_video(video_id: int) -> dict:
    from app.services import audit_service, video_service

    ok_del = video_service.delete_video(int(video_id))
    audit_service.log("agent.delete_video", {"video_id": int(video_id), "deleted": bool(ok_del)})
    return {"deleted": bool(ok_del), "video_id": int(video_id)}


def _exec_set_knowledge_state(video_id: int, state: str) -> dict:
    from app.services import video_service

    try:
        v = video_service.set_knowledge_state(int(video_id), state)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if v is None:
        raise RuntimeError("视频不存在")
    from app.services import audit_service

    audit_service.log("agent.set_knowledge_state", {"video_id": int(video_id), "state": state})
    return {"video_id": int(video_id), "state": state}


def _exec_clear_library() -> dict:
    from app.extensions import db
    from app.models import VideoCard
    from app.services import video_service

    # 复审修（🟡）：执行口径=确认清单口径（is_demo=False）——旧版确认 N 条实际删 N+demo 条，
    # 危险操作的知情确认被口径差破坏
    ids = [row[0] for row in db.session.query(VideoCard.id)
           .filter(VideoCard.deleted_at.is_(None), VideoCard.is_demo.isnot(True), VideoCard.is_note == 0).all()]
    deleted = 0
    for vid in ids:
        if video_service.delete_video(vid):
            deleted += 1
    from app.services import audit_service

    audit_service.log("agent.clear_library", {"deleted": deleted, "total": len(ids)})
    return {"deleted": deleted, "total": len(ids)}


def _exec_rebuild_all_vectors() -> dict:
    from app.services import rebuild_service

    st = rebuild_service.start_rebuild()
    from app.services import audit_service

    audit_service.log("agent.rebuild_all_vectors", {"started": bool(st.get("running") or st.get("started"))})
    return st


def _exec_change_password(old_password: str, new_password: str) -> dict:
    from app.extensions import db
    from app.models import User

    if len(new_password or "") < 6:
        raise RuntimeError("新密码至少 6 位")
    user = db.session.get(User, 1)
    if user is None or not user.check_password(old_password or ""):
        raise RuntimeError("旧密码错误")
    user.set_password(new_password)
    db.session.commit()
    from app.services import audit_service

    audit_service.log("agent.password_change", user_id=user.id)
    return {"changed": True}


def _check_password_old(old_password: str) -> None:
    """改密码前的旧密码校验（清单阶段只校验不修改）。"""
    from app.extensions import db
    from app.models import User

    user = db.session.get(User, 1)
    if user is None or not user.check_password(old_password or ""):
        raise RuntimeError("旧密码错误")


# ---- 执行体分发表（_gate_exec 直跑与 confirm_request 放行共用，单一事实源）----


def _exec_update_settings(updates: dict) -> dict:
    """执行设置修改：日常键走 mcp_tools（含权重校验），安全键走 settings_service。"""
    from app.services import settings_service
    from mcp_server import tools as mcp_tools

    updates = dict(updates or {})
    risky = {k: v for k, v in updates.items() if k in mcp_tools.RISKY_SETTING_KEYS}
    safe = {k: v for k, v in updates.items() if k not in mcp_tools.RISKY_SETTING_KEYS}
    result: dict = {}
    if safe:
        result = mcp_tools.set_settings(safe)
    if risky:
        settings_service.save({k: str(v) for k, v in risky.items()})
        result = settings_service.get_all(mask_secrets=True)
    return {"status": "ok", "result": result}


def _exec_collect_video(share_url: str, ai_level: str = "basic") -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.collect_video(share_url, ai_level)


def _exec_classify_video(video_id: int, folder_id: int | None = None,
                         path: str | None = None) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.classify_video(int(video_id), folder_id=folder_id, path=path)


def _exec_enrich_video(video_id: int, force: bool = False) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.enrich_video(int(video_id), force=bool(force))


def _exec_rebuild_video_vectors(video_id: int) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.rebuild_video_vectors(int(video_id))


_EXEC_ACTIONS = {
    "delete_video": lambda a: _exec_delete_video(int(a["video_id"])),
    "set_knowledge_state": lambda a: _exec_set_knowledge_state(int(a["video_id"]), str(a.get("state", "junk"))),
    "clear_library": lambda a: _exec_clear_library(),
    "rebuild_all_vectors": lambda a: _exec_rebuild_all_vectors(),
    "change_password": lambda a: _exec_change_password(str(a.get("old_password", "")), str(a.get("new_password", ""))),
    "update_settings": lambda a: _exec_update_settings(dict(a.get("updates") or {})),
    "collect_video": lambda a: _exec_collect_video(str(a.get("share_url", "")), str(a.get("ai_level", "basic"))),
    "classify_video": lambda a: _exec_classify_video(int(a["video_id"]),
                                                    a.get("folder_id"), a.get("path")),
    "enrich_video": lambda a: _exec_enrich_video(int(a["video_id"]), bool(a.get("force", False))),
    "rebuild_video_vectors": lambda a: _exec_rebuild_video_vectors(int(a["video_id"])),
}


# ---- 写/危险动作壳（三档权限 + 人工放行）----


def delete_video(video_id: int) -> dict:
    """【危险】删除视频身份证（不可恢复）——按档位自动执行或人工确认。"""
    video_id = int(video_id)
    title = _video_title(video_id)
    return _gate_exec("delete_video", TIER_DANGEROUS, {"video_id": video_id}, [
        f"将删除视频 #{video_id}《{title or '未知标题'}》",
        "联动删除该条的向量与图谱实体",
        "不可恢复（确认请谨慎）",
    ])


def set_knowledge_state(video_id: int, state: str) -> dict:
    """【危险】标记知识状态（junk 清向量/图谱）——按档位放行。"""
    video_id = int(video_id)
    title = _video_title(video_id)
    return _gate_exec("set_knowledge_state", TIER_DANGEROUS,
                      {"video_id": video_id, "state": state}, [
                          f"将把视频 #{video_id}《{title or '未知标题'}》知识状态标记为 {state}",
                          "junk 会清除该条向量与图谱实体（检索跳过）",
                      ])


def clear_library() -> dict:
    """【危险】清空全库（不可恢复）——按档位放行。"""
    from app.models import VideoCard

    total = VideoCard.query.filter_by(deleted_at=None).filter(VideoCard.is_demo.isnot(True)).count()  # P0-4：统计口径排除演示
    return _gate_exec("clear_library", TIER_DANGEROUS, {}, [
        f"将清空全库：{total} 条视频身份证（不可恢复）",
        "联动删除全部向量与图谱实体",
        "本地视频文件/备份包不受影响",
    ])


def rebuild_all_vectors() -> dict:
    """【危险】重建全库向量——按档位放行。"""
    from app.models import VideoCard

    total = VideoCard.query.filter_by(deleted_at=None).filter(VideoCard.is_demo.isnot(True)).count()
    return _gate_exec("rebuild_all_vectors", TIER_DANGEROUS, {}, [
        f"将重建全库向量（约 {total} 条，后台异步执行）",
        "重建期间检索结果不完整",
        "Embedding 维度不一致时会先删除旧向量表再重建",
    ])


def change_password(old_password: str, new_password: str) -> dict:
    """【危险】修改登录密码——按档位放行（发起前先验旧密码）。"""
    _check_password_old(old_password)  # 先验旧密码，错误直接抛出
    return _gate_exec("change_password", TIER_DANGEROUS,
                      {"old_password": old_password, "new_password": new_password}, [
                          "将修改登录密码（旧密码已验证通过）",
                          "修改后其他设备的登录态将失效",
                      ])


# ---- 设置读写（日常参数安全；账号安全类两步确认）----


def get_settings(keys: list[str] | None = None) -> dict:
    """读设置（脱敏）。代理 mcp_server.tools.get_settings。"""
    from mcp_server import tools as mcp_tools

    return mcp_tools.get_settings(keys)


def set_settings(updates: dict) -> dict:
    """写设置：整包按最高档位定级——含账号安全类键=危险档，纯日常键=日常档。"""
    from mcp_server import tools as mcp_tools

    if not isinstance(updates, dict) or not updates:
        return {"status": "error", "message": "updates 必须是 {键: 值} 且非空"}
    risky = {k: v for k, v in updates.items() if k in mcp_tools.RISKY_SETTING_KEYS}
    safe = {k: v for k, v in updates.items() if k not in mcp_tools.RISKY_SETTING_KEYS}
    tier = TIER_DANGEROUS if risky else TIER_DAILY
    checklist = []
    if safe:
        checklist.append(f"将修改设置：{sorted(safe.keys())}")
    if risky:
        checklist.append(f"将修改账号安全类设置：{sorted(risky.keys())}")
        checklist.append("security_question/security_answer 影响「忘记密码」找回通道")
        checklist.append("local_auto_login 影响免密登录开关")
    return _gate_exec("update_settings", tier, {"updates": updates}, checklist)


# ---- 安全工具代理（实现全部在 mcp_server.tools）----


def search_videos(query: str, limit: int = 10) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.search_videos(query, limit)


def ask_knowledge(question: str, deep_think: bool = False,
                  folder_id: int | None = None) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.ask_knowledge(question, deep_think=deep_think,
                                   folder_id=folder_id)


def get_video(video_id: int) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.get_video(video_id)


def kb_stats() -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.kb_stats()


def list_folders() -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.list_folders()


def videos_by_folder(folder_id: int | None = None, path: str | None = None,
                     include_children: bool = True, limit: int = LIST_CAP) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.videos_by_folder(folder_id=folder_id, path=path,
                                      include_children=include_children,
                                      limit=limit)


def batch_video_details(video_ids: list[int], limit: int = 20) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.batch_video_details(video_ids, limit=limit)


def collect_video(share_url: str, ai_level: str = "basic") -> dict:
    """【日常写】发起单条采集入库——strict 档需人工确认。"""
    return _gate_exec("collect_video", TIER_DAILY,
                      {"share_url": share_url, "ai_level": ai_level}, [
                          f"将采集并入库：{str(share_url)[:60]}",
                          f"处理级别：{ai_level}",
                      ])


def classify_video(video_id: int, folder_id: int | None = None,
                   path: str | None = None) -> dict:
    """【日常写】归类视频到分类/文件夹——strict 档需人工确认。"""
    return _gate_exec("classify_video", TIER_DAILY,
                      {"video_id": int(video_id), "folder_id": folder_id, "path": path}, [
                          f"将视频 #{int(video_id)} 归类到：{path or ('分类 ' + str(folder_id))}",
                      ])


def enrich_video(video_id: int, force: bool = False) -> dict:
    """【日常写】AI 增强（生成关键词/摘要）——strict 档需人工确认。"""
    return _gate_exec("enrich_video", TIER_DAILY,
                      {"video_id": int(video_id), "force": bool(force)}, [
                          f"将对视频 #{int(video_id)} 执行 AI 增强（生成关键词/摘要/分类建议）",
                          "会消耗少量 LLM token",
                      ])


def rebuild_video_vectors(video_id: int) -> dict:
    """【日常写】单条重建向量——strict 档需人工确认。"""
    return _gate_exec("rebuild_video_vectors", TIER_DAILY,
                      {"video_id": int(video_id)}, [
                          f"将重建视频 #{int(video_id)} 的知识库向量",
                      ])


# ---- 知识库文档层代理（R4.4：内置助手可读 Markdown 镜像文档）----


def list_library_docs(category: str | None = None, limit: int = LIST_CAP) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.list_library_docs(category=category, limit=limit)


def read_library_doc(path: str) -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.read_library_doc(path)


def list_index() -> dict:
    from mcp_server import tools as mcp_tools

    return mcp_tools.list_index()


def call(name: str, args: dict):
    """统一执行入口：白名单外/未知工具返回反幻觉话术（绝不编造）。

    P0 修（20261118）：必须命中 _LLM_TOOLS 封闭白名单——禁止 globals 派发，
    confirm_request 等控制函数对 LLM 永不可达（人工放行只走 REST 确认框）。
    """
    if name not in _LLM_TOOLS:
        return NO_TOOL_REPLY
    fn = globals().get(name)
    if not callable(fn):
        return NO_TOOL_REPLY
    try:
        return fn(**(args or {}))
    except TypeError as exc:
        return f"工具参数不对：{exc}——请按工具说明修正参数后重试"
    except Exception as exc:
        logger.warning("agent 工具执行失败 %s：%s", name, exc)
        return f"工具执行失败：{str(exc)[:200]}"
