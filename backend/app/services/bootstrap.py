# -*- coding: utf-8 -*-
"""
引导服务（首启种子）

职责：首次运行创建 admin 账号与预置配置默认值；幂等可重复执行。
上下游：create_app / scripts/init_db.py / seed_demo.py 调用。
"""
from __future__ import annotations

import logging

from app.extensions import db
from app.models import AppSetting, User

logger = logging.getLogger(__name__)

# 设置默认值（与 PRD 设置页一致：权重 40/25/20/15、Top N 25、延时 1.5-3.5s、日限 300）
SETTING_DEFAULTS: dict[str, str] = {
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_model": "",
    "llm_temperature": "0.3",
    # v3：知识库问答/知识页编译需要更长输出，默认 4096（模板可覆盖）
    "llm_max_tokens": "4096",
    "llm_profiles": "[]",
    "active_llm_profile": "",
    "model_capabilities": "",
    "deep_think_qa": "0",
    "deep_think_search": "0",
    "knowledge_expand_qa": "0",
    "ui_mode": "demo",  # 默认演示模式（新手先玩演示不动真实数据）
    "security_question": "",
    "security_answer": "",
    "local_auto_login": "0",
    "emb_base_url": "",
    "emb_api_key": "",
    "emb_model": "",
    "emb_dims": "1536",
    "score_weight_intent": "40",
    "score_weight_quality": "25",
    "score_weight_fresh": "20",
    "score_weight_completeness": "15",
    "search_top_n": "25",
    "collect_delay_min": "1.5",
    "collect_delay_max": "3.5",
    "collect_daily_limit": "300",
    "web_search_enabled": "0",  # 通用 Web 搜索开关：默认关（仅开关位）
    "local_embed_enabled": "0",  # 本地 Embedding：本期仅开关位
    "asr_llm_punctuate": "1",  # v1.7.0 I5：转写 LLM 标点提纯默认开
    "default_ai_level": "enriched",  # 默认处理级别：身份证+AI增强（用户可改）
    "consent_accepted_at": "",
    # 条目2：向导当前步骤（0-3，可回退；只记录进度，不清任何已填数据）
    "wizard_step": "0",
}


def ensure_admin() -> User:
    """确保 admin 账号存在（默认 admin/admin123，首次登录后可改密）。

    返回：User 实例
    """
    user = db.session.query(User).filter_by(username="admin").first()
    if user is None:
        user = User(username="admin", nickname="管理员", role="admin")
        user.set_password("admin123")  # 默认密码（部署说明中提示修改）
        db.session.add(user)
        db.session.flush()
        logger.info("已创建默认账号 admin（请尽快修改默认密码）")

    # 补齐缺失的设置默认值（升级兼容：新增键自动补上）
    for key, default in SETTING_DEFAULTS.items():
        exists = (
            db.session.query(AppSetting).filter_by(user_id=user.id, key=key).first()
        )
        if exists is None:
            db.session.add(
                AppSetting(
                    user_id=user.id,
                    key=key,
                    value_text=default,
                    is_secret=1 if key in AppSetting.SECRET_KEYS else 0,
                )
            )
    db.session.commit()
    return user


# ---- 向导步骤状态（条目2：可回退，回退只动进度、绝不碰已填数据） ----

WIZARD_STEP_KEY = "wizard_step"  # 0-3（0=模型 / 1=登录态 / 2=存储 / 3=首次采集）


def get_wizard_step(user_id: int = 1) -> int:
    """读当前向导步骤（非法值一律回落 0）。"""
    row = (
        db.session.query(AppSetting)
        .filter_by(user_id=user_id, key=WIZARD_STEP_KEY)
        .first()
    )
    try:
        return max(0, min(3, int((row.value_text if row else "0") or "0")))
    except (TypeError, ValueError):
        return 0


def save_wizard_step(user_id: int, step: int) -> int:
    """记录向导步骤（允许回退到更小的步骤；只写进度行，不动模型/Cookie/存储等已填数据）。

    注：wizard_step 为内部进度键，暂未进 AppSetting.KEYS 白名单（该文件不在本轮
    清单内），故此处与 ensure_admin 同口径直接读写 AppSetting 行。
    """
    step = max(0, min(3, int(step)))
    row = (
        db.session.query(AppSetting)
        .filter_by(user_id=user_id, key=WIZARD_STEP_KEY)
        .first()
    )
    if row is None:
        row = AppSetting(user_id=user_id, key=WIZARD_STEP_KEY, value_text=str(step))
        db.session.add(row)
    else:
        row.value_text = str(step)
    db.session.commit()
    return step


# ---- 模型自动配置链（v1.6.3 G2：安装勾选/首启动检测默认模型 → 自动写配置 → 自动重建向量） ----

MODEL_AUTO_KEY = "model_auto_configured"  # 幂等标记（内部键，直接读写 AppSetting 行）


def _read_internal_key(key: str) -> str:
    row = db.session.query(AppSetting).filter_by(user_id=1, key=key).first()
    return (row.value_text if row else "") or ""


def _write_internal_key(key: str, value: str) -> None:
    row = db.session.query(AppSetting).filter_by(user_id=1, key=key).first()
    if row is None:
        db.session.add(AppSetting(user_id=1, key=key, value_text=value))
    else:
        row.value_text = value
    db.session.commit()


def auto_configure_models() -> dict:
    """检测安装包自带的默认模型 → 自动写配置 → 需要时自动重建向量（G2 用户拍板链路）。

    口径（grill 定案）：
    - 本地模型优先级最高：检测到自带 Embedding 模型就位 → 即使配置了云 Key 也以
      本地模型为当前生效（emb_model_path 写入后 current_embedding_target 即 local）
    - SenseVoice 就位且当前未选 ASR 模型 → 自动指到 sensevoice
    - 写入后向量表与目标维度/模型不一致（need_rebuild）→ 自动触发全库重建
      （与批次一 _schedule_vectorize 同一后台线程机制，重建完成 pending→included）
    幂等：标记键 model_auto_configured=1 后不再自动改（用户后续手动换模型不被覆盖）；
    全程异常只日志不阻断启动。
    返回：{"configured": bool, "embedding": str, "asr": str, "rebuild_started": bool, "msg": str}
    """
    from app.services import model_scan, settings_service

    out = {"configured": False, "embedding": "", "asr": "", "rebuild_started": False, "msg": ""}
    if _read_internal_key(MODEL_AUTO_KEY) == "1":
        out["msg"] = "已执行过自动配置（幂等跳过）"
        return out

    writes: dict[str, str] = {}
    # 1) 本地 Embedding：自带模型就位 → 本地优先写配置
    try:
        embs = model_scan.list_embedding_models()
    except Exception as exc:
        embs = []
        logger.warning("扫描本地 Embedding 模型失败（自动配置跳过该步）：%s", exc)
    if embs:
        writes["local_embed_enabled"] = "1"
        writes["emb_model_path"] = embs[0]["path"]
        out["embedding"] = embs[0]["name"]
    # 2) ASR：SenseVoice 就位且当前未选模型 → 自动指到 sensevoice
    try:
        asr_list = model_scan.list_asr_models()
    except Exception as exc:
        asr_list = []
        logger.warning("扫描 ASR 模型失败（自动配置跳过该步）：%s", exc)
    sv = next((m for m in asr_list if m.get("name") == "sensevoice" and m.get("ready")), None)
    cur_asr = (settings_service.get("asr_model_path", "") or "").strip()
    if sv and not cur_asr:
        writes["asr_model_path"] = "sensevoice"
        out["asr"] = "sensevoice"
    if not writes:
        _write_internal_key(MODEL_AUTO_KEY, "1")  # 无模型也记标记（不每次启动空转）
        out["msg"] = "未检测到自带模型（可解压安装包 models/ 或自行放置后手动配置）"
        return out
    try:
        settings_service.save(writes)
    except ValueError as exc:
        logger.warning("模型自动配置写入被拒（%s）——下次启动重试", exc)
        return out
    # 3) 需要重建（向量表维度/模型与配置不一致）→ 自动触发全库重建
    try:
        rebuild = model_scan.need_rebuild_info()
        if rebuild.get("need_rebuild"):
            from app.services import rebuild_service

            st = rebuild_service.start_rebuild()
            out["rebuild_started"] = bool(st.get("running") or st.get("started"))
    except Exception:
        logger.warning("自动重建向量触发失败（可在设置手动重建）", exc_info=True)
    _write_internal_key(MODEL_AUTO_KEY, "1")
    out["configured"] = True
    parts = []
    if out["embedding"]:
        parts.append(f"本地向量模型「{out['embedding']}」已自动配置")
    if out["asr"]:
        parts.append("本地转写模型 SenseVoice 已自动配置")
    if out["rebuild_started"]:
        parts.append("全库向量重建已自动开始")
    out["msg"] = "；".join(parts) or "配置已更新"
    from app.services import audit_service

    audit_service.log("bootstrap.auto_configure_models",
                      {"embedding": out["embedding"], "asr": out["asr"],
                       "rebuild": out["rebuild_started"]})
    return out
