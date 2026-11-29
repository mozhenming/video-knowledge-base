"""
设置 API

职责：模型/打分权重/采集参数的读写、LLM 与 Embedding 连接测试、
     Prompt 模板管理（借鉴：在线编辑可修改 skill，保存即生效）。
"""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, jsonify, request
from flask_login import current_user

from app.extensions import db
from app.prompts.prompt_loader import (
    get_template,
    list_templates,
    reset_template,
    save_template,
    validate_template,
)
from app.services import audit_service, llm_client, settings_service
from app.utils.result import fail, ok

bp = Blueprint("settings", __name__)
logger = logging.getLogger(__name__)


@bp.get("")
def get_settings():
    """读取全部设置（秘密键脱敏回显）。"""
    return ok(settings_service.get_all(mask_secrets=True))


def _json_payload() -> dict:
    """严格 JSON 请求体（R5）：有 body 但不是合法 JSON → 400 中文提示。

    此前 get_json(silent=True) or {} 把坏 JSON 静默按空处理返回成功——
    用户以为保存了实际没存（2026-11-09 回归轮实测）。空 body 仍按 {} 兼容。
    """
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        return {}
    data = request.get_json(silent=True)
    if data is None or not isinstance(data, dict):
        # P2 修（20261118）：非对象 JSON（数组/字符串）曾静默按 {} 处理——
        # 返回「已保存」但什么都没存（假成功）；对齐 common.strict_json_payload 口径
        from app.utils.result import ApiError

        raise ApiError("请求体必须是 JSON 对象，请检查格式后重试", code=400)
    return data


def _auto_clear_emb_path(payload: dict) -> None:
    """P2-3 修（20261124）：切云 Embedding 一步到位——PUT emb_model 且值非本地路径时
    自动清 emb_model_path（三档解析 local 优先，路径不清则云配置不生效，曾要用户手动清）。"""
    model = str(payload.get("emb_model") or "").strip()
    if not model or "emb_model_path" in payload:
        return
    # 本地目录特征：./ 开头 / 盘符路径（C:\ 或 C:/）/ UNC——命中则保留不动；
    # 其余（如云端模型名 BAAI/bge-m3）视为切云→自动清本地路径让云配置生效
    is_local_path = (
        model.startswith((".", "/", "\\\\") )
        or (":" in model and ("\\" in model or "/" in model))
    )
    if not is_local_path:
        payload["emb_model_path"] = ""


_MODEL_SWITCH_KEYS = {"emb_model_path", "emb_model", "asr_model_path",
                       "emb_dims", "local_embed_enabled"}


@bp.put("")
def update_settings():
    # R3：重建进行中禁止切换模型——中途换模型会致进行中重建维度错乱连锁崩溃
    #（2026-11-09 实测整轮作废）；等重建完成再切换（数据无损）
    _probe = request.get_data(cache=True)
    if _probe and _probe.strip() and _MODEL_SWITCH_KEYS & set(
            (request.get_json(silent=True) or {}).keys()):
        from app.services import rebuild_service as _rb

        if _rb.get_progress().get("running"):
            return fail("全库向量重建进行中，请等待完成后再切换模型"
                        "（中途切换会导致本轮重建作废）", code=400)
    """批量保存设置（权重和=100 校验；保存后即时生效）。"""
    payload = _json_payload()
    _auto_clear_emb_path(payload)  # P2-3：切云 Embedding 自动清本地路径（一步生效）
    try:
        saved = settings_service.save(payload)
    except ValueError as exc:
        return fail(str(exc))
    # v1.6.3 向导批：LLM 配置保存顺带建 profile 兜底（「多套配置」下拉不再空）
    profile_note = ""
    if any(k in payload for k in ("llm_base_url", "llm_model", "llm_api_key")):
        try:
            made = settings_service.ensure_profile_from_current()
            profile_note = f"；已自动存为配置「{made}」" if made else ""
        except Exception:
            logger.warning("profile 兜底失败（不影响保存）", exc_info=True)
    # P2-13：mcp_token 变更时自动记签发时间（30 天过期校验用）
    if "mcp_token" in payload:
        from datetime import datetime
        payload["mcp_token_issued_at"] = datetime.now().isoformat()
        try:
            settings_service.save({"mcp_token_issued_at": payload["mcp_token_issued_at"]})
        except Exception:
            logger.warning("mcp_token 签发时间记录失败", exc_info=True)
    audit_service.log("settings.save", {"keys": list(payload.keys())}, user_id=current_user.id)
    return ok(saved, msg="已保存，即时生效" + profile_note)


@bp.post("/test-external")
def test_external():
    """P1-0d（20261111）：外网连通性体检——常见外网服务逐个测连通（GET 5s 超时），
    让用户可见 VPN/代理是否生效。目标按用户需求：YouTube/AnySearch/GitHub/Google 等。

    返回：[{name, url, ok, latency_ms, hint}]，整体 vpn_ok=任一境外源可达。
    """
    import concurrent.futures
    import time as _time
    import urllib.request

    targets = [
        ("YouTube", "https://www.youtube.com"),
        ("Google", "https://www.google.com"),
        ("GitHub", "https://github.com"),
        ("AnySearch", (settings_service.get("anysearch_base_url", "") or "https://api.anysearch.com").rstrip("/") + "/"),
        ("Tavily", "https://api.tavily.com"),
    ]
    proxy = (settings_service.get("network_proxy", "") or "").strip()
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers) if handlers else urllib.request.build_opener()

    def _probe(item):
        name, url = item
        t0 = _time.time()
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "vkb-health/1.0"})
            opener.open(req, timeout=5)
            return {"name": name, "url": url, "ok": True,
                    "latency_ms": int((_time.time() - t0) * 1000), "hint": "可达"}
        except Exception as exc:
            # 4xx=服务器有响应（网络通，如 AnySearch 根路径 404）——也算可达
            if exc.__class__.__name__ == "HTTPError" and 400 <= getattr(exc, "code", 0) < 500:
                return {"name": name, "url": url, "ok": True,
                        "latency_ms": int((_time.time() - t0) * 1000),
                        "hint": f"可达（HTTP {exc.code}，服务有响应）"}
            return {"name": name, "url": url, "ok": False,
                    "latency_ms": int((_time.time() - t0) * 1000),
                    "hint": f"不可达：{str(exc)[:60]}"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_probe, targets))
    vpn_ok = any(r["ok"] for r in results if r["name"] in ("YouTube", "Google", "GitHub"))
    return ok({"results": results, "vpn_ok": vpn_ok,
               "proxy": "已配置" if proxy else "未配置（走环境变量/直连）"},
              msg=("外网连通正常" if vpn_ok else "外网均不可达——请检查 VPN/代理后重试"))


@bp.post("/test-llm")
def test_llm():
    """测试 LLM 连接：最小请求验证，返回成功/失败原因与延迟。

    body 可选传 {"base_url","api_key","model"}：用表单值试连（不落库），
    支撑前端「先测试成功再保存」（防错 Key 覆盖已存配置）。
    """
    payload = _json_payload()
    override = payload if any(payload.get(k) for k in ("base_url", "api_key", "model")) else None
    result = llm_client.test_connection(override=override)
    return jsonify({"code": 0 if result.get("ok") else 1001, "data": result, "msg": result.get("message", "")})


@bp.post("/test-embedding")
def test_embedding():
    """测试 Embedding 连接：返回维度与延迟。

    body 可选传 {"model"|"model_path": "本地模型名或路径"} 试本地模型形态（不落库），
    或 {"base_url","api_key","model"} 云端试连；缺省按已存配置自动判断。
    失败分类中文：Key 错 / 网络不通 / 模型未安装。
    """
    payload = _json_payload()
    # 收轮协调：前端按 model_path 传参（C 组契约），后端 override 认 model——双向兼容
    if payload.get("model_path") and not payload.get("model"):
        payload["model"] = payload["model_path"]
    override = payload if any(payload.get(k) for k in ("base_url", "api_key", "model")) else None
    result = llm_client.test_embedding(override=override)
    return jsonify({"code": 0 if result.get("ok") else 1001, "data": result, "msg": result.get("message", "")})


# ---- 内置模型扫描与全库重建（第一轮 B 组：双模型内置 + 配置链路）----

@bp.get("/models")
def models_scan():
    """模型扫描（C 组下拉框数据源）：asr/embedding 模型清单 + 检索档位 + 需重建提示。

    契约见 services/model_scan.py 模块 docstring（字段勿单方改动）。
    """
    from app.services import model_scan

    return ok(model_scan.scan_models())


@bp.post("/rebuild-vectors")
def rebuild_vectors_start():
    """一键重建全库向量（后台线程；同时间只允许一个任务——重复调用返回进行中状态）。

    v1.8.0 条 5：body 可选 scope=kb（默认）/project + project_id（单项目重建）。
    换模型/改维度后先自动做向量表维度迁移再逐条重建（跳过移出知识库/junk 视频）。
    """
    from app.services import rebuild_service

    payload = request.get_json(silent=True) or {}
    scope = payload.get("scope") or "kb"
    project_id = payload.get("project_id")
    # 审核修（🟡）：scope 白名单+project_id≥1——非法 scope 静默走全库/0 号项目静默变全库
    # BUG-6（20261129）：scope 增加 all=身份证+知识库全量（重建弹窗单选两档）
    if scope not in ("kb", "all", "project"):
        return fail("scope 仅支持 kb（仅知识库）/ all（身份证+知识库全量）/ project（单项目）")
    if scope == "project":
        try:
            project_id = int(project_id)
        except (TypeError, ValueError):
            return fail("项目重建需提供合法 project_id")
        if project_id < 1:
            return fail("project_id 必须 ≥1")
    st = rebuild_service.start_rebuild(scope=scope, project_id=project_id)
    audit_service.log("settings.rebuild_vectors",
                      {"scope": scope, "project_id": project_id}, user_id=current_user.id)
    return ok(st, msg=st.get("msg", "重建已开始"))


@bp.get("/rebuild-progress")
def rebuild_vectors_progress():
    """全库向量重建进度（轮询：running/total/done/failed/skipped/message/errors）。"""
    from app.services import rebuild_service

    return ok(rebuild_service.get_progress())


# ---- 多套模型配置（bug5：保存后可下拉切换，不再只有一套）----

@bp.get("/profiles")
def profiles_list():
    """已保存的模型配置列表（Key 脱敏）。"""
    return ok(settings_service.list_profiles())


# 内置模型参数模板（v3 建议5：不同厂商参数兼容性不同，一键套用免踩坑）
# capabilities：json_mode=是否发 response_format；thinking_fields=发哪些思考开关字段
BUILTIN_TEMPLATES = [
    {
        "name": "小米 MiMo",
        "base_url": "https://api.xiaomimimo.com/v1",
        "model": "mimo-v2.6-flash",
        "temperature": "0.3",
        "max_tokens": "4096",
        "capabilities": {"json_mode": False, "thinking_fields": []},  # 严格兼容：不发可选字段
    },
    {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "temperature": "0.3",
        "max_tokens": "4096",
        "capabilities": {"json_mode": True, "thinking_fields": []},
    },
    {
        "name": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "temperature": "0.3",
        "max_tokens": "4096",
        "capabilities": {"json_mode": True, "thinking_fields": []},
    },
    {
        "name": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "temperature": "0.3",
        "max_tokens": "4096",
        "capabilities": {"json_mode": True, "thinking_fields": ["enable_thinking"]},
    },
    {
        "name": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen3",
        "temperature": "0.3",
        "max_tokens": "4096",
        "capabilities": {"json_mode": False, "thinking_fields": ["enable_thinking"]},
    },
]


def _custom_templates() -> list:
    import json as _j

    try:
        return _j.loads(settings_service.get("custom_model_templates", "[]") or "[]")
    except Exception:
        return []


@bp.get("/model-templates")
def model_templates():
    """模型参数模板列表 = 内置 + 用户自定义（v11：客户可自选任意 URL/模型存为模板）。"""
    customs = [dict(t, custom=True) for t in _custom_templates()]
    return ok([dict(t, custom=False) for t in BUILTIN_TEMPLATES] + customs)


@bp.post("/model-templates/save")
def save_model_template():
    """把传入配置存为自定义模板（同名覆盖）。"""
    import json as _j

    payload = _json_payload()
    name = (payload.get("name") or "").strip()
    if not name:
        return fail("请输入模板名称")
    tpl = {
        "name": name,
        "base_url": (payload.get("base_url") or "").strip(),
        "model": (payload.get("model") or "").strip(),
        "temperature": str(payload.get("temperature") or "0.3"),
        "max_tokens": str(payload.get("max_tokens") or "4096"),
        "capabilities": payload.get("capabilities")
        or {"json_mode": True, "thinking_fields": []},
    }
    if not tpl["base_url"] or not tpl["model"]:
        return fail("Base URL 与模型名不能为空")
    customs = [t for t in _custom_templates() if t.get("name") != name]
    customs.append(tpl)
    settings_service.save({"custom_model_templates": _j.dumps(customs, ensure_ascii=False)})
    audit_service.log("settings.template_save", {"name": name}, user_id=current_user.id)
    return ok(tpl, msg=f"模板「{name}」已保存")


@bp.delete("/model-templates/<name>")
def delete_model_template(name: str):
    """删除自定义模板（内置模板不可删）。"""
    customs = [t for t in _custom_templates() if t.get("name") != name]
    before = len(_custom_templates())
    if len(customs) == before:
        return fail(f"自定义模板不存在：{name}（内置模板不可删除）")
    import json as _j

    settings_service.save({"custom_model_templates": _j.dumps(customs, ensure_ascii=False)})
    return ok({}, msg=f"模板「{name}」已删除")


@bp.post("/model-templates/apply")
def apply_model_template():
    """套用模板：一键填入 Base URL/模型/温度/max_tokens/兼容能力，保存即生效。"""
    payload = _json_payload()
    name = payload.get("name")
    tpl = next((t for t in BUILTIN_TEMPLATES if t["name"] == name), None)         or next((t for t in _custom_templates() if t["name"] == name), None)
    if tpl is None:
        return fail(f"模板不存在：{name}")
    import json as _json

    settings_service.save(
        {
            "llm_base_url": tpl["base_url"],
            "llm_model": tpl["model"],
            "llm_temperature": tpl["temperature"],
            "llm_max_tokens": tpl["max_tokens"],
            "model_capabilities": _json.dumps(tpl["capabilities"], ensure_ascii=False),
        }
    )
    audit_service.log("settings.apply_template", {"name": name}, user_id=current_user.id)
    return ok(settings_service.get_all(mask_secrets=True), msg=f"已套用「{name}」参数模板（请补填 API Key 后测试连接）")


@bp.post("/profiles")
def profiles_save():
    """保存/更新一套模型配置并立即生效。

    body: {"name": "DeepSeek", "base_url": "...", "api_key": "...", "model": "..."}
    """
    payload = _json_payload()
    try:
        profiles = settings_service.save_profile(
            payload.get("name"),
            payload.get("base_url"),
            payload.get("api_key"),
            payload.get("model"),
        )
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.profile_save", {"name": payload.get("name")}, user_id=current_user.id)
    return ok(profiles, msg="配置已保存并生效")


@bp.post("/profiles/switch")
def profiles_switch():
    """切换当前生效的模型配置。"""
    payload = _json_payload()
    try:
        result = settings_service.activate_profile(payload.get("name") or "")
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.profile_switch", {"name": payload.get("name")}, user_id=current_user.id)
    return ok(result, msg="已切换模型配置")


@bp.delete("/profiles/<name>")
def profiles_delete(name: str):
    """删除一套模型配置。"""
    profiles = settings_service.delete_profile(name)
    audit_service.log("settings.profile_delete", {"name": name}, user_id=current_user.id)
    return ok(profiles, msg="配置已删除")


# ---- 自定义存储路径（建议4：数据敏感客户可改数据目录）----

@bp.get("/data-root")
def get_data_root():
    """查询当前数据目录（数据库/封面/导出/日志所在位置）。"""
    from app.config import DATA_DIR, DATA_ROOT_CONFIG

    custom = ""
    try:
        import json as _json

        if DATA_ROOT_CONFIG.exists():
            custom = ((_json.loads(DATA_ROOT_CONFIG.read_text(encoding="utf-8")) or {}).get("data_root") or "").strip()
    except Exception as exc:
        logger.debug("读取数据根配置失败（按默认处理）：%s", exc)
    return ok(
        {
            "data_dir": str(DATA_DIR),
            "custom_root": custom,
            "is_custom": bool(custom),
        }
    )


@bp.get("/video-dirs")
def get_video_dirs():
    """查询三平台视频文件目录（自定义值 + 实际生效路径 + 默认路径）。"""
    from app.services.video_store import (
        PLATFORM_DIR_KEYS,
        platform_dir,
        video_root_default,
    )

    out = {}
    for platform, key in PLATFORM_DIR_KEYS.items():
        custom = settings_service.get(key) or ""
        out[platform] = {
            "key": key,
            "custom_dir": custom,
            "effective_dir": str(platform_dir(platform)),
            "default_dir": str(video_root_default() / platform),
        }
    from app.services.video_store import POLICY_DEFAULT, POLICY_VALUES

    policy = settings_service.get("video_download_policy", POLICY_DEFAULT)
    from app.services.video_downloader import QUALITY_DEFAULT, QUALITY_KEY, QUALITY_VALUES

    quality = (settings_service.get(QUALITY_KEY, QUALITY_DEFAULT) or "").strip().lower()
    return ok({"dirs": out,
               "policy": policy if policy in POLICY_VALUES else POLICY_DEFAULT,
               "quality": quality if quality in QUALITY_VALUES else QUALITY_DEFAULT})


@bp.post("/video-dirs")
def set_video_dirs():
    """保存三平台视频文件目录。body {"douyin": "...", "bilibili": "...", "youtube": "..."}，
    空串=恢复默认。校验失败（与 data 重合/三平台重复/不可创建）返回 400 明确提示。
    """
    payload = _json_payload()
    updates = {}
    for platform in ("douyin", "bilibili", "youtube"):
        if platform in payload:
            updates[f"video_dir_{platform}"] = str(payload.get(platform) or "").strip()
    if not updates:
        return fail("没有需要保存的目录设置")
    try:
        settings_service.save(updates)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.video_dirs", updates, user_id=current_user.id)
    from app.services.video_store import PLATFORMS, platform_dir

    # 注意按平台名迭代（updates 的键是 video_dir_* 设置键，不是平台名）
    result = {p: str(platform_dir(p)) for p in PLATFORMS if f"video_dir_{p}" in updates}
    return ok({"effective": result}, msg="视频目录已保存（即时生效）")


@bp.post("/migrate-videos")
def migrate_videos():
    """一键迁移 v8 历史视频文件（data/videos、data/library 下的 mp4）到新平台目录。

    只移动不删除原目录；同名去重不覆盖；识别不了平台的文件跳过并说明。
    """
    from app.services.video_store import migrate_legacy_videos

    report = migrate_legacy_videos()
    audit_service.log("settings.migrate_videos",
                      {"scanned": report["scanned"], "moved": len(report["moved"])},
                      user_id=current_user.id)
    return ok(report,
              msg=f"迁移完成：扫描 {report['scanned']} 个视频文件，"
                  f"移动 {len(report['moved'])} 个，跳过 {len(report['skipped'])} 个")


@bp.post("/mcp/issue-confirm")
def mcp_issue_confirm():
    """3.4 签发一次性危险操作确认令牌（MCP/内嵌 agent 两通道共用）。"""
    from mcp_server.tools import issue_confirm_token

    token = issue_confirm_token()
    audit_service.log("mcp.issue_confirm", {}, user_id=current_user.id)
    return ok({"confirm_token": token}, msg="一次性确认令牌已签发（用后即焚）")


@bp.post("/mcp/gen-token")
def mcp_gen_token():
    """生成 MCP 连接令牌（20261111 安全修复）。

    原「生成新令牌」借用 issue-confirm 端点，导致 mcp_confirm_token 与 mcp_token
    同值——危险工具开启时 agent 可拿连接令牌（配置文件里明文就有）冒充一次性
    确认令牌，两步确认被击穿。本端点独立生成随机连接令牌，绝不触碰
    mcp_confirm_token，两令牌生命周期彻底隔离。"""
    import uuid
    from datetime import datetime

    token = uuid.uuid4().hex  # 32 位随机连接令牌
    settings_service.save({"mcp_token": token,
                           "mcp_token_issued_at": datetime.now().isoformat()})
    audit_service.log("mcp.gen_token", {}, user_id=current_user.id)
    return ok({"token": token}, msg="MCP 连接令牌已生成并保存")


@bp.get("/mcp/status")
def mcp_status():
    """MCP 状态（设置页展示：通道/令牌/危险开关）。

    token 为完整令牌（20261111）：「一键复制 MCP 配置/复制令牌」需要可粘贴的
    真实令牌——原先只给脱敏值，复制配置里的占位符永远无法替换（死链）。
    本机单用户应用、登录保护，与 PUT /settings 可写 mcp_token 同级，不扩大攻击面。"""
    token = settings_service.get("mcp_token", "") or ""
    return ok({
        "enabled": settings_service.get("mcp_enabled", "0") == "1",
        "token_set": bool(token),
        "token": token,
        "token_masked": (token[:4] + "****") if token else "",
        "dangerous_enabled": settings_service.get("mcp_dangerous_enabled", "0") == "1",
    })


@bp.get("/kg/graph")
def kg_graph():
    """2.1 知识图谱轻展示：节点/边数量 + top 实体（分类页/设置页）。"""
    from app.services.knowledge_graph import graph_stats

    return ok(graph_stats())


@bp.get("/kg/view")
def kg_view():
    """知识图谱可视化数据（v1.8.0 建议 2：实体+关联边——状态页渲染关联表）。

    审核修（🟡）：?limit= 透传（前端 Top 40/80/150 切换用）——旧版恒默认 80 选择器静默无效。
    """
    from app.services.knowledge_graph import graph_view

    try:
        limit = int(request.args.get("limit") or 80)
    except (TypeError, ValueError):
        limit = 80
    return ok(graph_view(limit=max(20, min(300, limit))))


@bp.get("/asr/status")
def asr_status():
    """ASR 引擎状态（1.1：设置页引擎/模型/云 key 在位与提示）。"""
    from app.services.asr import status

    return ok(status())


@bp.get("/gpu/status")
def gpu_status():
    """GPU 检测报告（v1.8.0 建议 1：显卡/显存/前置校验/开关现状——设置页展示）。"""
    from app.services import gpu_info, settings_service

    ok_gpu, msg = gpu_info.gpu_ready_for_local()
    # BUG-3 修（20261129）：开关重定义为「Embedding 模型 GPU 加速（DirectML）」默认开
    # （DirectML 随包内置任意 DX12 显卡可用；不再关联 ASR——转写恒 CPU）
    enabled = (settings_service.get("local_gpu_enabled", "1") or "1") == "1"
    return ok({
        "gpus": gpu_info.get_gpus(),
        "ready": ok_gpu, "msg": msg, "enabled": enabled,
        "runtime_dml": _dml_available(),
        "runtime_cuda": _cuda_available(),
    })


def _dml_available() -> bool:
    """onnxruntime 是否带 DirectML（安装器 GPU 组件装的是 directml 版）。"""
    try:
        import onnxruntime as ort

        return "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def _cuda_available() -> bool:
    """CUDA 运行时粗检（faster-whisper/sherpa GPU 版需要）。"""
    try:
        import onnxruntime as ort

        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


@bp.post("/asr/download-model")
def asr_download_model():
    """下载 SenseVoice 模型包（1.1，约 254MB）到 models/sensevoice/（后台线程）。

    可重复调用：下载中返回进行中状态；完成后引擎即时可用。
    """
    from app.services import asr_installer

    st = asr_installer.start_download()
    return ok(st, msg=st.get("msg", "下载已开始"))


@bp.get("/asr/download-status")
def asr_download_status():
    """模型下载进度查询（bug#1：进度/总量/来源可见）。

    与 GET /api/stats/asr-download-status 同源（asr_installer.get_state），
    按设置页轮询契约就近放在 settings 蓝图（2026-11-10 收口桥接）。
    """
    from app.services import asr_installer

    return ok(asr_installer.get_state())


@bp.get("/asr-templates")
def asr_templates():
    """云 ASR 厂商模板（v1.7.0 J1）：多厂商预制+一句话定位说明。"""
    from app.services.asr import CLOUD_TEMPLATES

    return ok(CLOUD_TEMPLATES)


@bp.post("/asr/cloud-config")
def asr_cloud_config():
    """云 ASR 配置（1.1 + v1.7.0 J1 多厂商）：body {enabled, provider, model, api_key, base_url, privacy_ack}。

    provider：aliyun（dashscope 专用协议）/ openai_compat（硅基流动/Groq/OpenAI 等兼容族）。
    开启云 ASR 必须 privacy_ack=True（首次开启隐私告知：音频将发送到云端）——
    后端强制校验，前端弹确认后才能带上；审计记录告知确认。
    """
    payload = _json_payload()
    enabled = bool(payload.get("enabled"))
    if enabled and not payload.get("privacy_ack"):
        # v1.8.0 补丁条9：文案去参数名（人话）——前端已改为保存前自动弹确认框，
        # 此兜底正常流程不再触达
        return fail("开启云 ASR 前请先确认隐私告知：音频数据将发送到云服务商处理。"
                    "请在弹出的确认框中选择「我已知悉，开启」后再保存", code=1003)
    provider = str(payload.get("provider") or "aliyun").strip()
    if provider not in ("aliyun", "openai_compat"):
        return fail("provider 仅支持 aliyun / openai_compat")
    updates = {
        "asr_cloud_enabled": "1" if enabled else "0",
        "asr_cloud_provider": provider,
    }
    # v1.7.1 B1 修复：model/base_url 空值=保留已存（与 api_key 同语义）——
    # 此前空串直接写库，转写方式切档等开关动作会静默清空模型名（active_model 退化「云 ASR」）
    model = str(payload.get("model") or "").strip()
    if model:
        updates["asr_cloud_model"] = model
    base_url = str(payload.get("base_url") or "").strip()
    if base_url:
        updates["asr_cloud_base_url"] = base_url
    key = str(payload.get("api_key") or "").strip()
    if key:  # 空=保留已存 key（脱敏回显不可还原）
        updates["asr_cloud_api_key"] = key
    try:
        settings_service.save(updates)
    except ValueError as exc:
        return fail(str(exc))
    if enabled:
        audit_service.log("settings.asr_cloud_enabled",
                          {"provider": updates["asr_cloud_provider"]},
                          user_id=current_user.id)
    from app.services.asr import status

    return ok(status(), msg="云 ASR 配置已保存" + ("（隐私告知已确认）" if enabled else ""))


# ---- 云 ASR 多配置库（v1.8.0 补丁条5：快切版）+ 测试连接（条6）----

@bp.get("/asr/cloud-profiles")
def asr_cloud_profiles_list():
    """云 ASR 配置库列表（api_key 脱敏）+ 当前生效名。"""
    return ok(settings_service.list_asr_cloud_profiles())


@bp.post("/asr/cloud-profiles")
def asr_cloud_profiles_save():
    """新增/更新一套云 ASR 配置（默认立即生效）。body {name, provider, base_url, model, api_key}。

    api_key 传脱敏串=保留旧值；api_key 为空且是新增=无 Key 配置（激活后转写走本地降级）。
    """
    payload = _json_payload()
    provider = str(payload.get("provider") or "aliyun").strip()
    if provider not in ("aliyun", "openai_compat"):
        return fail("provider 仅支持 aliyun / openai_compat")
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("配置名不能为空")
    try:
        data = settings_service.save_asr_cloud_profile(
            name, provider,
            str(payload.get("base_url") or "").strip(),
            str(payload.get("model") or "").strip(),
            str(payload.get("api_key") or "").strip(),
            activate=bool(payload.get("activate", True)))
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.asr_cloud_profile_save",
                      {"name": name, "provider": provider}, user_id=current_user.id)
    return ok(data, msg=f"云 ASR 配置「{name}」已保存并设为当前生效")


@bp.post("/asr/cloud-profiles/activate")
def asr_cloud_profiles_activate():
    """快速切换当前生效的云 ASR 配置。body {name}。"""
    payload = _json_payload()
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("缺少配置名")
    try:
        data = settings_service.activate_asr_cloud_profile(name)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.asr_cloud_profile_activate", {"name": name},
                      user_id=current_user.id)
    return ok(data, msg=f"已切换生效：{name}")


@bp.delete("/asr/cloud-profiles")
def asr_cloud_profiles_delete():
    """删除一套云 ASR 配置。query ?name=。"""
    name = (request.args.get("name") or "").strip()
    if not name:
        return fail("缺少配置名")
    # 审核修（🟡）：敏感凭证配置删除补审计留痕（save/activate 均有）
    audit_service.log("settings.asr_cloud_profile_delete", {"name": name}, user_id=current_user.id)
    return ok(settings_service.delete_asr_cloud_profile(name), msg=f"已删除：{name}")


# ---- Embedding 云配置库（BUG-2/5 修 20261129：照抄云 ASR 多配置库形态）----

@bp.get("/emb/cloud-profiles")
def emb_cloud_profiles_list():
    """Embedding 云配置库列表（api_key 脱敏）+ 当前生效名。"""
    return ok(settings_service.list_emb_profiles())


@bp.post("/emb/cloud-profiles")
def emb_cloud_profiles_save():
    """新增/更新一套 Embedding 云配置（默认立即生效）。body {name, base_url, model, api_key, dims}。

    api_key 传脱敏串=保留旧值；api_key 为空且是新增=无 Key 配置。
    """
    payload = _json_payload()
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("配置名不能为空")
    try:
        data = settings_service.save_emb_profile(
            name,
            str(payload.get("base_url") or "").strip(),
            str(payload.get("model") or "").strip(),
            str(payload.get("api_key") or "").strip(),
            str(payload.get("dims") or "").strip(),
            activate=bool(payload.get("activate", True)))
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.emb_profile_save", {"name": name}, user_id=current_user.id)
    return ok(data, msg=f"Embedding 配置「{name}」已保存并设为当前生效")


@bp.post("/emb/cloud-profiles/activate")
def emb_cloud_profiles_activate():
    """快速切换当前生效的 Embedding 云配置。body {name, apply_dims}。

    apply_dims=true 时同步写 emb_dims（该套配置的维度）——维度与当前向量库
    不同需重建，前端在响应后引导确认（拍板 BUG-5：维度不同切换弹重建确认）。
    """
    payload = _json_payload()
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("缺少配置名")
    try:
        data = settings_service.activate_emb_profile(name)
    except ValueError as exc:
        return fail(str(exc))
    # 维度联动（显式 opt-in：维度切换必须经重建确认）
    if payload.get("apply_dims"):
        target = next((p for p in data.get("profiles", [])
                       if p.get("name") == name), None)
        dims = str((target or {}).get("dims") or "").strip()
        if dims:
            settings_service.save({"emb_dims": dims})
    audit_service.log("settings.emb_profile_activate", {"name": name},
                      user_id=current_user.id)
    return ok(data, msg=f"已切换生效：{name}")


@bp.delete("/emb/cloud-profiles")
def emb_cloud_profiles_delete():
    """删除一套 Embedding 云配置。query ?name=。"""
    name = (request.args.get("name") or "").strip()
    if not name:
        return fail("缺少配置名")
    audit_service.log("settings.emb_profile_delete", {"name": name}, user_id=current_user.id)
    return ok(settings_service.delete_emb_profile(name), msg=f"已删除：{name}")


@bp.post("/asr/test-cloud")
def asr_test_cloud():
    """云 ASR 测试连接（条6）：1 秒测试音频真转写一次，验证 Key/模型/URL 真实可用。

    O1：body 可带 {"profile_name": "xxx"}——测配置库里的候选配置（切之前验证 key 好坏）；
    不带则测当前生效配置。
    """
    from app.services import crypto_service
    from app.services.asr import test_cloud_connection

    payload = _json_payload()
    profile = None
    name = str(payload.get("profile_name") or "").strip()
    if name:
        # 审核修（🟡）：复用 _asr_profiles 容错读取（裸 _json.loads 在库中 JSON 损坏时 500）
        target = None
        for p in settings_service._asr_profiles():
            if p.get("name") == name:
                target = p
                break
        if not target:
            return fail(f"配置库里没有名为「{name}」的配置")
        profile = {"provider": target.get("provider") or "aliyun",
                   "base_url": target.get("base_url") or "",
                   "model": target.get("model") or "",
                   "api_key": crypto_service.try_decrypt(target.get("api_key") or "") or ""}
    return ok(test_cloud_connection(profile))


@bp.post("/asr/test-local")
def asr_test_local():
    """本地 ASR 就绪检查（条6·本地侧）：不发音频零费用。"""
    from app.services.asr import test_local_ready

    return ok(test_local_ready())


@bp.get("/storage-paths")
def get_storage_paths():
    """全部产物路径清单（0.1 起持续扩充，现 10 项——当前路径/默认值/大小/网盘提示）。"""
    from app.services.storage_service import list_storage_paths

    return ok({"items": list_storage_paths()})


@bp.post("/clear-cache")
def clear_cache():
    """清理可再生缓存（yt-dlp/jieba 等）——设置页「清理缓存」按钮。

    只清 cache/ 目录（删了自动重建的加速数据），不碰用户数据/模型/密钥。
    """
    from app.services.storage_service import clear_cache as _clear

    result = _clear()
    audit_service.log("settings.clear_cache", result, user_id=current_user.id)
    return ok(result, msg=f"缓存已清理（释放 {result['freed_bytes'] // 1024} KB，"
                          f"{result['freed_files']} 个文件）")


@bp.post("/backup/export")
def backup_export():
    """导出数据包 zip（0.6b：身份证+设置+字幕+密钥；视频可选）。"""
    from app.services.backup_service import export_backup

    payload = _json_payload()
    include_videos = bool(payload.get("include_videos"))
    try:
        result = export_backup(include_videos=include_videos)
    except Exception as exc:
        return fail(f"导出失败：{str(exc)[:80]}", code=1001)
    audit_service.log("settings.backup_export", {"include_videos": include_videos},
                      user_id=current_user.id)
    return ok(result, msg=f"已导出 {result['filename']}（{result['size'] // 1024} KB）——"
                          f"包含加密密钥，请妥善保管")


@bp.get("/backup/check")
def backup_check():
    """U-7（20261111）：备份完整性自检——扫 exports/ 备份包列清单（缺什么补什么）。

    返回：[{filename, size, has_db, has_secret, has_manifest, has_videos, ok, issues[]}]
    """
    import zipfile as _zipf

    from app.services.storage_service import exports_dir

    out = []
    exp = exports_dir()
    for zp in sorted(exp.glob("vkb_backup_*.zip"), reverse=True)[:5]:
        issues = []
        has_db = has_secret = has_manifest = has_videos = False
        try:
            with _zipf.ZipFile(zp) as z:
                names = set(z.namelist())
            has_db = "vkb.db" in names
            has_secret = "secret.key" in names
            has_manifest = "manifest.json" in names
            has_videos = any(n.startswith("video/") for n in names)
            if not has_db:
                issues.append("缺数据库 vkb.db（恢复后无数据）")
            if not has_secret:
                issues.append("缺 secret.key（加密设置/密文无法解密）")
            if not has_manifest:
                issues.append("缺 manifest（恢复校验无法执行）")
        except Exception as exc:
            logger.warning("备份包读取失败 %s：%s", zp.name, exc)
            issues.append(f"包损坏无法读取：{str(exc)[:40]}")
        out.append({
            "filename": zp.name, "size": zp.stat().st_size,
            "has_db": has_db, "has_secret": has_secret,
            "has_manifest": has_manifest, "has_videos": has_videos,
            "ok": not issues, "issues": issues,
        })
    return ok({"backups": out, "dir": str(exp)},
              msg="自检完成" if out else "暂无备份包——先「导出 zip 数据包」")


@bp.post("/backup/import")
def backup_import():
    """导入数据包（0.6b 两段式）：上传 zip → 暂存 → 提示重启生效。

    运行中的 SQLite/密钥文件不可直接覆盖——重启时 run_pending_restore 统一恢复
    并自动全量重建向量（换机后 embedding 配置可能不同）。
    """
    import tempfile

    from app.services.backup_service import stage_restore

    f = request.files.get("file")
    if not f:
        return fail("请上传备份 zip 文件")
    # 路径穿越防御：f.filename 用户可控（可带 ../../），只取纯文件名再落盘
    orig = (f.filename or "").strip().replace("\\", "/").split("/")[-1]
    name = orig if orig not in ("", ".", "..") and ":" not in orig else "backup.zip"
    if not name.lower().endswith(".zip"):
        return fail("请上传 .zip 格式的备份包")
    tmp = Path(tempfile.mkdtemp(prefix="vkb_restore_in_")) / name
    try:
        f.save(str(tmp))
        result = stage_restore(tmp)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        logger.exception("备份包导入失败")
        return fail(f"导入失败：{str(exc)[:80]}", code=1001)
    finally:
        import shutil

        shutil.rmtree(tmp.parent, ignore_errors=True)
    audit_service.log("settings.backup_import", {"items": len(result["items"])},
                      user_id=current_user.id)
    return ok(result, msg="数据包已就位——**重启服务后自动完成恢复并重建向量索引**")


@bp.get("/gpu-check")
def gpu_check():
    """4.3 GPU 检测（模型包分发推荐用）：显存 ≥3GB 才推荐 GPU 包。"""
    import subprocess

    vram_mb = 0
    try:
        out = subprocess.run(
            ["wmic", "path", "win32_VideoController", "get", "AdapterRAM"],
            capture_output=True, text=True, timeout=8,
            creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
        ).stdout
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                vram_mb = max(vram_mb, int(line) // 1048576)
    except Exception as exc:
        logger.debug("GPU 显存探测失败（按 0 处理）：%s", exc)
    return ok({"vram_mb": vram_mb, "gpu_recommended": vram_mb >= 3072,
               "hint": (f"检测到显存约 {vram_mb}MB——推荐 GPU 包（Fun-ASR-Nano）"
                        if vram_mb >= 3072 else
                        f"显存不足 3GB（{vram_mb}MB）或未检测到独显——推荐 CPU 包（SenseVoice）")})


@bp.get("/browser-check")
def browser_check():
    """检测本机 Edge/Chrome（0.2：抖音采集走浏览器通道，缺浏览器要提前提示）。

    探测 App Paths 注册表 + 常见安装目录。返回 {"edge", "chrome", "ok", "tip"}。
    """
    import shutil

    edge = chrome = False
    try:
        import winreg  # Windows 单机应用

        for name, flag in (("msedge.exe", "edge"), ("chrome.exe", "chrome")):
            try:
                with winreg.OpenKey(
                        winreg.HKEY_LOCAL_MACHINE,
                        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}") as k:
                    if winreg.QueryValue(k, None):
                        if flag == "edge":
                            edge = True
                        else:
                            chrome = True
            except OSError as exc:
                logger.debug("注册表探测浏览器失败（回退常见路径）：%s", exc)
    except ImportError as exc:
        logger.debug("winreg 不可用（回退常见路径探测）：%s", exc)
    # 常见安装路径兜底 + PATH 兜底
    import os

    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            edge = True
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(p):
            chrome = True
    if shutil.which("msedge"):
        edge = True
    if shutil.which("chrome"):
        chrome = True
    ok_flag = edge or chrome
    tip = ("检测到可用浏览器：" + "、".join([n for n, f in (("Edge", edge), ("Chrome", chrome)) if f])
           if ok_flag else
           "本机未检测到 Edge/Chrome——抖音采集的浏览器通道不可用（B站/YouTube 不受影响）。"
           "请安装 Microsoft Edge 或 Google Chrome 后再采集抖音")
    return ok({"edge": edge, "chrome": chrome, "ok": ok_flag, "tip": tip})


@bp.post("/storage-paths")
def set_storage_paths():
    """保存产物路径自定义值（0.1）。body {"exports": "D:/x", "temp": "", ...}，空串=恢复默认。

    校验失败 400；网盘同步区不拦截但响应附 warnings（前端二次确认文案）。
    """
    from app.services.storage_service import PATH_KEYS, save_path_settings

    payload = _json_payload()
    updates = {}
    for kind in PATH_KEYS:
        if kind in payload:
            updates[kind] = str(payload.get(kind) or "").strip()
    if not updates:
        return fail("没有需要保存的路径设置")
    try:
        result = save_path_settings(updates)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("settings.storage_paths", updates, user_id=current_user.id)
    msg = "路径已保存（即时生效）"
    if result["warnings"]:
        msg += "；注意：" + result["warnings"][0]
    return ok({"applied": result["applied"], "warnings": result["warnings"]}, msg=msg)


@bp.get("/browse-dir")
def browse_dir():
    """可视化目录浏览（建议3：路径输入旁「浏览」按钮的数据源）。

    浏览器安全限制下无法弹系统原生目录框且拿到绝对路径——
    改为服务端列目录 + 前端弹窗逐级选择（单机应用最佳可行方案）。
    query: ?path= 列该路径下的子目录（空=列磁盘根）
    返回：{"parent", "current", "dirs": ["名称"...]}
    """
    import string

    requested = (request.args.get("path") or "").strip()
    # 无参数：列磁盘根（C:\ D:\ ...）
    if not requested:
        drives = [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
        return ok({"current": "", "parent": None, "dirs": drives})

    p = Path(requested).expanduser()
    # 兼容反斜杠 Windows 路径
    if not p.exists() or not p.is_dir():
        return fail("目录不存在或不是文件夹", code=404)
    try:
        # 返回完整路径（v3 bug1：此前只返回文件夹名，前端点击后再查就 404）
        dirs = sorted(
            [str(d) for d in p.iterdir() if d.is_dir() and not d.name.startswith("$")],
            key=str.lower,
        )
    except PermissionError:
        return fail("没有权限访问该目录", code=403)
    parent = str(p.parent) if p.parent != p else None
    return ok({"current": str(p), "parent": parent, "dirs": dirs[:500]})  # 上限500防爆


@bp.post("/browse-native")
def browse_native():
    """Windows 系统文件夹选择器（v3 建议1：官方资源管理器选择框）。

    本机应用：浏览器与服务在同一台电脑，由服务端弹系统选择框最直观。
    用 PowerShell + WinForms FolderBrowserDialog（无第三方依赖）；
    用户取消返回 chosen=false；超时（60s 未点）也按取消处理。
    """
    import subprocess

    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description = '请选择数据存储文件夹'; "
        "$d.ShowNewFolderButton = $true; "
        "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath } "
        "else { Write-Output '' }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            capture_output=True, text=True, timeout=60, creationflags=0x08000000,  # CREATE_NO_WINDOW 防黑框闪
        )
        chosen = (proc.stdout or "").strip()
        if chosen:
            return ok({"chosen": True, "path": chosen})
        return ok({"chosen": False, "path": ""}, msg="未选择目录")
    except subprocess.TimeoutExpired:
        return ok({"chosen": False, "path": ""}, msg="选择超时，已取消")
    except Exception as exc:
        # 系统选择器不可用时回退网页版浏览（已修复）
        return fail(f"无法打开系统选择框（{exc}），请使用网页版目录浏览", code=500)


@bp.post("/clear-demo")
def clear_demo():
    """一键清除演示资料（v4 条3：删演示视频/项目+级联向量；分类树默认不动）。

    body: {"also_empty_folders": bool} — 可选清理「空且非预置」分类
    """
    from app.models import Project, VideoCard
    from app.services import video_service

    payload = _json_payload()
    demo_videos = VideoCard.query.filter(
        db.or_(VideoCard.is_demo == 1, VideoCard.aweme_id.like("demo%"), VideoCard.aweme_id.like("mock%"))
    ).all()
    deleted_videos = 0
    for v in demo_videos:
        video_service.delete_video(v.id)  # 级联删向量/FTS
        deleted_videos += 1
    deleted_projects = (
        Project.query.filter(db.or_(Project.is_demo == 1, Project.source_collects_id.like("demo%")))
        .delete(synchronize_session=False)
    )
    deleted_folders = 0
    if payload.get("also_empty_folders"):
        from app.models import Folder

        # 复审修（🟡）：先收集演示分类路径集合——壳清理只删演示残留（旧版 rglob 全删
        # 无 md 目录会误删用户正式分类空目录）
        demo_folder_paths = {
            f.path for f in Folder.query.filter_by(
                user_id=1, is_deleted=0, is_preset=0, view_scope="demo"
            ).all()
        }
        # v5 bug1：只清演示树的空的非预置分类（正式树不碰）
        for f in Folder.query.filter_by(
            user_id=1, is_deleted=0, is_preset=0, view_scope="demo"
        ).all():
            has_videos = VideoCard.query.filter_by(folder_id=f.id).count()
            has_children = Folder.query.filter_by(parent_id=f.id, is_deleted=0).count()
            if not has_videos and not has_children:
                f.is_deleted = 1
                deleted_folders += 1
    else:
        from app.models import Folder

        demo_folder_paths = {
            f.path for f in Folder.query.filter_by(
                user_id=1, is_deleted=0, is_preset=0, view_scope="demo"
            ).all()
        }
    db.session.commit()
    # P0-4（20261111）：清 library/ 演示残留目录壳（演示 md 删除后空目录/INDEX 残留，
    # 正式磁盘视图被「社交/公司应酬」等演示结构污染——bugv5-① 核心残留）
    # 复审修（🟡）：只删演示分类路径集合内的壳——不碰用户正式分类空目录
    try:
        from app.services import library_export

        root = library_export.export_root(None)
        removed_shells = 0
        demo_rel_roots = {p.replace("\\", "/") for p in demo_folder_paths if p}
        for d in sorted(root.rglob("*"), key=lambda p: -len(p.parts)):
            if d.is_dir() and d != root:
                rel = str(d.relative_to(root)).replace("\\", "/")
                if not any(rel == dr or rel.startswith(dr + "/") for dr in demo_rel_roots):
                    continue  # 非演示路径的目录不删
                has_md = any(f.suffix == ".md" and f.name != "INDEX.md" for f in d.iterdir() if f.is_file())
                if not has_md:
                    import shutil

                    shutil.rmtree(d, ignore_errors=True)
                    removed_shells += 1
        try:
            # 全量重建索引层（删壳后 INDEX/llms.txt 同步，防死链）
            remaining = {
                str(d.relative_to(root)).replace("\\", "/")
                for d in root.rglob("*")
                if d.is_dir()
            }
            library_export._refresh_index_safely(root, remaining)
        except Exception:
            logger.warning("清除演示后索引重建失败（不阻断清除结果）", exc_info=True)
    except Exception:
        removed_shells = 0
        logger.exception("清理 library/ 演示残留目录壳失败（不影响清除结果）")
    audit_service.log(
        "data.clear_demo",
        {"videos": deleted_videos, "projects": deleted_projects, "folders": deleted_folders},
        user_id=current_user.id,
    )
    return ok(
        {"videos": deleted_videos, "projects": deleted_projects, "folders": deleted_folders},
        msg=f"已清除演示资料：{deleted_videos} 个视频、{deleted_projects} 个项目",
    )


@bp.post("/data-root")
def set_data_root():
    """设置自定义数据目录（重启后生效；传空串恢复项目内默认）。

    body: {"data_root": "D:/vkb-data"} 或 {"data_root": ""}
    """
    import json as _json

    from app.config import DATA_ROOT_CONFIG

    payload = _json_payload()
    custom = (payload.get("data_root") or "").strip()
    if custom:
        p = Path(custom).expanduser()
        if not p.exists():
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                return fail(f"无法创建目录：{str(exc)[:80]}")
        if not p.is_dir():
            return fail("路径必须是文件夹")
    cfg = {"data_root": custom}
    DATA_ROOT_CONFIG.write_text(_json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    audit_service.log("settings.data_root", {"custom": bool(custom)}, user_id=current_user.id)
    return ok(
        {"data_root": custom},
        msg="已保存。请重启服务（重新双击 start.bat）后生效；旧数据可手动复制到新目录",
    )


# ---- Prompt 模板（可修改 skill）----

@bp.get("/prompts")
def prompts_list():
    """列出全部 Prompt 模板（名称+摘要，不含全文防误改）。"""
    return ok(list_templates())


@bp.get("/prompts/<name>")
def prompts_get(name: str):
    """查看单个模板全文（含默认内容对比）。"""
    tpl = get_template(name)
    if tpl is None:
        return fail("模板不存在", code=404)
    return ok(tpl)


@bp.put("/prompts/<name>")
def prompts_save(name: str):
    """保存模板（校验变量完整性后写入，下次 AI 调用即时生效）。"""
    payload = _json_payload()
    content = payload.get("content") or ""
    error = validate_template(name, content)
    if error:
        return fail(f"模板校验失败：{error}")
    save_template(name, content)
    audit_service.log("settings.prompt_save", {"template": name}, user_id=current_user.id)
    return ok(msg="模板已保存，下次调用生效")


@bp.post("/prompts/<name>/reset")
def prompts_reset(name: str):
    """恢复模板默认内容（防改坏兜底）。"""
    if not reset_template(name):
        return fail("模板不存在或无默认内容", code=404)
    audit_service.log("settings.prompt_reset", {"template": name}, user_id=current_user.id)
    return ok(msg="已恢复默认")
