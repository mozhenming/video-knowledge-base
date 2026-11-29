# -*- coding: utf-8 -*-
"""
设置服务

职责：读写 app_setting（模型配置/打分权重/采集参数），秘密键 Fernet 加密与脱敏回显，
     权重总和校验（PRD：所有权重总和=100）。
保存即生效：每次读库，无进程缓存。
"""
from __future__ import annotations

from flask import current_app

from app.extensions import db
from app.models import AppSetting
from app.services import crypto_service
from app.utils.context import current_uid

DEFAULT_USER_ID = 1  # 单用户模式

# 安全修（20261118）：令牌类键在脱敏口径（get_all(mask_secrets=True)）下一律不回明文——
# mcp_token 有专端点回显（GET /settings/mcp/status），inbox_token/mcp_confirm_token
# 经 get_all 泄给 MCP agent/前端消费方=无谓的横向面扩大
_TOKEN_MASK_KEYS = frozenset({"mcp_token", "inbox_token", "mcp_confirm_token"})


def get_all(mask_secrets: bool = True) -> dict:
    """读取全部设置。

    参数：mask_secrets — True 时 API Key 返回脱敏串（前端展示）；False 返回明文（内部使用）
    返回：{key: value}
    """
    user_id = current_uid()
    rows = db.session.query(AppSetting).filter_by(user_id=user_id).all()
    result: dict[str, str] = {}
    for row in rows:
        value = row.value_text or ""
        if row.is_secret and value:
            if mask_secrets:
                value = crypto_service.mask_api_key(crypto_service.try_decrypt(value) or "")
            else:
                value = crypto_service.try_decrypt(value) or ""
        if mask_secrets and row.key in _TOKEN_MASK_KEYS and value:
            value = ("…" + value[-4:]) if len(value) > 8 else "******"
        result[row.key] = value
    return result


def get(key: str, default: str = "") -> str:
    """读取单个设置值（内部使用，秘密键返回**明文**——仅供服务层调用）。"""
    user_id = current_uid()
    row = db.session.query(AppSetting).filter_by(user_id=user_id, key=key).first()
    if row is None:
        return default
    if row.is_secret and row.value_text:
        return crypto_service.try_decrypt(row.value_text) or ""
    return row.value_text or default


def get_float(key: str, default: float) -> float:
    """读取数值设置（N14 温度分键等）：非法/空值回默认——配置容错不崩链路。"""
    try:
        return float(get(key, "") or default)
    except (TypeError, ValueError):
        return default


def _profiles_key() -> str:
    """多套模型配置存储键（JSON 数组，key 加密存其中）。"""
    return "llm_profiles"


def list_profiles() -> list[dict]:
    """读取已保存的模型配置列表（脱敏回显，供前端下拉切换——bug5 附带需求）。

    返回：[{"name": "...", "base_url": "...", "model": "...", "api_key_masked": "sk-***1234"}]
    """
    import json as _json

    raw = get(_profiles_key(), "[]")
    try:
        profiles = _json.loads(raw or "[]")
    except _json.JSONDecodeError:
        profiles = []
    result = []
    for p in profiles:
        if not isinstance(p, dict):
            continue
        stored = p.get("api_key") or ""
        # 存量为密文（安全修复后），解密后脱敏；旧数据是明文则解密失败原样回退
        key_plain = crypto_service.try_decrypt(stored) or stored
        result.append(
            {
                "name": p.get("name") or "",
                "base_url": p.get("base_url") or "",
                "model": p.get("model") or "",
                "api_key_masked": crypto_service.mask_api_key(key_plain),
            }
        )
    return result


def save_profile(name: str, base_url: str, api_key: str, model: str, activate: bool = True) -> list:
    """保存（新增或更新）一套模型配置；默认立即切换为当前生效配置。

    参数：name — 配置名（如「DeepSeek」「本地 Ollama」）
          api_key — 明文；若传脱敏串（含 ***）则保留原值
    """
    import json as _json

    name = (name or "").strip() or "默认配置"
    raw = get(_profiles_key(), "[]")
    try:
        profiles = _json.loads(raw or "[]")
    except _json.JSONDecodeError:
        profiles = []
    # 更新或追加
    existing = next((p for p in profiles if isinstance(p, dict) and p.get("name") == name), None)
    if existing is None:
        existing = {"name": name}
        profiles.append(existing)
    existing["base_url"] = (base_url or "").strip()
    existing["model"] = (model or "").strip()
    if "***" not in str(api_key or ""):  # 脱敏串视为未修改，保留旧 key
        key_raw = (api_key or "").strip()
        # llm_profiles 是普通键（整串不加密），Key 必须先 Fernet 加密再入 JSON——
        # 否则密钥随库文件明文可读，违反 PRD「API Key 加密存储」红线
        if key_raw:
            existing["api_key"] = crypto_service.encrypt(key_raw)
        # 复审修（🟡 对称漏）：更新传空=保留旧 Key（同 ASR 版——防清空输入框保存即丢 Key）
        elif "api_key" not in existing:
            existing["api_key"] = ""
    elif "api_key" not in existing:
        existing["api_key"] = ""
    save({_profiles_key(): _json.dumps(profiles, ensure_ascii=False)})
    if activate:
        activate_profile(name)
    return list_profiles()


def activate_profile(name: str) -> dict:
    """把某套配置切换为当前生效（写入 llm_base_url/llm_api_key/llm_model）。"""
    import json as _json

    raw = get(_profiles_key(), "[]")
    try:
        profiles = _json.loads(raw or "[]")
    except _json.JSONDecodeError:
        profiles = []
    target = next((p for p in profiles if isinstance(p, dict) and p.get("name") == name), None)
    if target is None:
        raise ValueError(f"配置不存在：{name}")
    stored_key = target.get("api_key") or ""
    # profiles 里存的是密文（安全修复后）；旧数据为明文时解密失败原样回退，
    # 交给 save() 按 SECRET_KEYS 流程加密落库
    key_plain = crypto_service.try_decrypt(stored_key)
    if key_plain is None and stored_key.startswith("gAAAAA"):
        # 复审修（🟡 对称漏）：解密失败的密文不得当明文回退（双重加密→401 极难排查）——同 ASR 版
        raise ValueError("密钥文件不匹配（secret.key 换机未迁移）——请重新填写该配置的 API Key")
    key_plain = key_plain or stored_key
    save(
        {
            "llm_base_url": target.get("base_url") or "",
            "llm_model": target.get("model") or "",
            "llm_api_key": key_plain,
            "active_llm_profile": name,
        }
    )
    if not key_plain:
        # 复审修（🔴 对称漏）：激活「无 Key 配置」显式清空旧 llm_api_key——
        # save() 空值跳过会残留上一套 Key=跨服务商串档误发凭证（同 ASR 版）
        _row = db.session.query(AppSetting).filter_by(
            user_id=current_uid(), key="llm_api_key").first()
        if _row:
            _row.value_text = ""
            db.session.commit()
    return get_all(mask_secrets=True)


def delete_profile(name: str) -> list:
    """删除一套模型配置（当前生效配置被删则停用）。"""
    import json as _json

    raw = get(_profiles_key(), "[]")
    try:
        profiles = _json.loads(raw or "[]")
    except _json.JSONDecodeError:
        profiles = []
    profiles = [p for p in profiles if isinstance(p, dict) and p.get("name") != name]
    updates = {_profiles_key(): _json.dumps(profiles, ensure_ascii=False)}
    if get("active_llm_profile") == name:
        updates["active_llm_profile"] = ""
    save(updates)
    return list_profiles()


def ensure_profile_from_current() -> str:
    """LLM 保存顺带建 profile 兜底（v1.6.3 向导批）：当前 llm_* 配置无同名 profile 时自动入册。

    动机：向导/设置页直接保存 llm_base_url+llm_model 后「多套配置下拉」是空的——
    用户找不到刚填的配置可切换。本兜底按模型名自动建一条（同名已存在=用户手动
    管理过，不覆盖）；api_key 取当前生效明文（profiles 内部按红线 Fernet 加密）。
    返回：新建的 profile 名（空串=未建）。
    """
    import json as _json

    base_url = (get("llm_base_url", "") or "").strip()
    model = (get("llm_model", "") or "").strip()
    if not base_url or not model:
        return ""
    try:
        profiles = _json.loads(get(_profiles_key(), "[]") or "[]")
    except _json.JSONDecodeError:
        profiles = []
    if any(isinstance(p, dict) and p.get("name") == model for p in profiles):
        return ""  # 同名 profile 已存在（手动管理过）——绝不覆盖
    key_plain = get("llm_api_key", "") or ""
    save_profile(model, base_url, key_plain, model, activate=False)
    return model


# ---- 云 ASR 多配置库（v1.8.0 补丁条5：快切版——多套保存+单配置生效+快速切换）----

_ASR_PROFILES_KEY = "asr_cloud_profiles"        # JSON 数组（api_key 内部 Fernet 密文）
_ASR_ACTIVE_KEY = "asr_cloud_active_profile"    # 当前生效配置名


def _asr_profiles() -> list[dict]:
    import json as _json

    try:
        return [p for p in _json.loads(get(_ASR_PROFILES_KEY, "[]") or "[]")
                if isinstance(p, dict)]
    except _json.JSONDecodeError:
        return []


def list_asr_cloud_profiles() -> dict:
    """云 ASR 配置列表（api_key 脱敏；附当前生效名与生效键快照）。"""
    result = []
    for p in _asr_profiles():
        key_cipher = p.get("api_key") or ""
        key_plain = crypto_service.try_decrypt(key_cipher) or ""
        result.append({
            "name": p.get("name") or "",
            "provider": p.get("provider") or "aliyun",
            "base_url": p.get("base_url") or "",
            "model": p.get("model") or "",
            "has_key": bool(key_plain),
            "api_key_masked": crypto_service.mask_api_key(key_plain) if key_plain else "",
        })
    return {"profiles": result, "active": get(_ASR_ACTIVE_KEY, "")}


def save_asr_cloud_profile(name: str, provider: str, base_url: str, model: str,
                           api_key: str = "", activate: bool = True) -> dict:
    """新增/更新一套云 ASR 配置；默认立即切换为当前生效。

    api_key 传脱敏串（含 ***）=未修改保留旧值；明文则 Fernet 加密入 JSON
    （红线：整串 JSON 是普通键不加密，Key 必须先密文再入库）。
    """
    name = (name or "").strip() or "云 ASR 配置"
    import json as _json  # N31：本函数原缺导入致 NameError（保存配置 500 全断）

    profiles = _asr_profiles()
    existing = next((p for p in profiles if p.get("name") == name), None)
    if existing is None:
        existing = {"name": name}
        profiles.append(existing)
    existing["provider"] = (provider or "aliyun").strip()
    existing["base_url"] = (base_url or "").strip()
    existing["model"] = (model or "").strip()
    if "***" not in str(api_key or ""):
        key_raw = (api_key or "").strip()
        if key_raw:
            existing["api_key"] = crypto_service.encrypt(key_raw)
        # 审核修（🟡）：更新已有配置传空=保留旧 Key（与 save() SECRET_KEYS 空值不清空同语义）；
        # 仅新增配置允许空=无 Key（防清空输入框保存即丢 Key）
        elif "api_key" not in existing:
            existing["api_key"] = ""
    elif "api_key" not in existing:
        existing["api_key"] = ""
    save({_ASR_PROFILES_KEY: _json.dumps(profiles, ensure_ascii=False)})
    if activate:
        activate_asr_cloud_profile(name)
    return list_asr_cloud_profiles()


def activate_asr_cloud_profile(name: str) -> dict:
    """把某套云 ASR 配置切换为当前生效（写 provider/base_url/model/api_key 四键）。

    不动 asr_cloud_enabled 总开关——开启云 ASR 的隐私告知仍由保存链把关
    （激活后前端提示：如云 ASR 未开启，保存时需过隐私告知）。
    """
    target = next((p for p in _asr_profiles() if p.get("name") == name), None)
    if target is None:
        raise ValueError(f"云 ASR 配置不存在：{name}")
    stored_key = target.get("api_key") or ""
    key_plain = crypto_service.try_decrypt(stored_key)
    if key_plain is None and stored_key.startswith("gAAAAA"):
        # 审核修（🟡）：解密失败的密文不得当明文回退（否则双重加密→云调用 401 极难排查）
        raise ValueError("密钥文件不匹配（secret.key 换机未迁移）——请重新填写该配置的 API Key")
    key_plain = key_plain or stored_key  # 旧明文数据回退（非密文形态）
    save({
        "asr_cloud_provider": target.get("provider") or "aliyun",
        "asr_cloud_base_url": target.get("base_url") or "",
        "asr_cloud_model": target.get("model") or "",
        "asr_cloud_api_key": key_plain,
        _ASR_ACTIVE_KEY: name,
    })
    if not key_plain:
        # 审核修（🟡）：激活「无 Key 配置」必须显式清空旧 Key——save() 对 SECRET_KEYS
        # 空值跳过（v3 bug2 防误清语义）会残留上一套配置的 Key=跨服务商串档误发凭证
        _row = db.session.query(AppSetting).filter_by(
            user_id=current_uid(), key="asr_cloud_api_key").first()
        if _row:
            _row.value_text = ""
            db.session.commit()
    return list_asr_cloud_profiles()


def delete_asr_cloud_profile(name: str) -> dict:
    """删除一套云 ASR 配置（当前生效被删则清空生效名；转写四键保留原值不联动）。"""
    import json as _json  # N31：同 save（缺导入 NameError）

    profiles = [p for p in _asr_profiles() if p.get("name") != name]
    updates = {_ASR_PROFILES_KEY: _json.dumps(profiles, ensure_ascii=False)}
    if get(_ASR_ACTIVE_KEY, "") == name:
        updates[_ASR_ACTIVE_KEY] = ""
    save(updates)
    return list_asr_cloud_profiles()


# ---- Embedding 云配置库（BUG-2/5 修 20261129：照抄云 ASR 多配置库形态——
#      多套保存+单配置生效+快速切换；同款联动拍板批一④） ----

_EMB_PROFILES_KEY = "emb_profiles"          # JSON 数组（api_key 内部 Fernet 密文）
_EMB_ACTIVE_KEY = "emb_profiles_active"     # 当前生效配置名


def _emb_profiles() -> list[dict]:
    import json as _json

    try:
        return [p for p in _json.loads(get(_EMB_PROFILES_KEY, "[]") or "[]")
                if isinstance(p, dict)]
    except _json.JSONDecodeError:
        return []


def list_emb_profiles() -> dict:
    """Embedding 云配置列表（api_key 脱敏；附当前生效名）。"""
    result = []
    for p in _emb_profiles():
        key_cipher = p.get("api_key") or ""
        key_plain = crypto_service.try_decrypt(key_cipher) or ""
        result.append({
            "name": p.get("name") or "",
            "base_url": p.get("base_url") or "",
            "model": p.get("model") or "",
            "dims": p.get("dims") or "",
            "has_key": bool(key_plain),
            "api_key_masked": crypto_service.mask_api_key(key_plain) if key_plain else "",
        })
    return {"profiles": result, "active": get(_EMB_ACTIVE_KEY, "")}


def save_emb_profile(name: str, base_url: str, model: str, api_key: str = "",
                     dims: str = "", activate: bool = True) -> dict:
    """新增/更新一套 Embedding 云配置；默认立即切换为当前生效。

    api_key 传脱敏串（含 ***）=未修改保留旧值；明文则 Fernet 加密入 JSON
    （红线同 ASR：Key 必须先密文再入库）。
    """
    name = (name or "").strip() or "Embedding 配置"
    import json as _json

    profiles = _emb_profiles()
    existing = next((p for p in profiles if p.get("name") == name), None)
    if existing is None:
        existing = {"name": name}
        profiles.append(existing)
    existing["base_url"] = (base_url or "").strip()
    existing["model"] = (model or "").strip()
    existing["dims"] = (dims or "").strip()
    if "***" not in str(api_key or ""):
        key_raw = (api_key or "").strip()
        if key_raw:
            existing["api_key"] = crypto_service.encrypt(key_raw)
        elif "api_key" not in existing:
            existing["api_key"] = ""
    elif "api_key" not in existing:
        existing["api_key"] = ""
    save({_EMB_PROFILES_KEY: _json.dumps(profiles, ensure_ascii=False)})
    if activate:
        activate_emb_profile(name)
    return list_emb_profiles()


def activate_emb_profile(name: str) -> dict:
    """把某套 Embedding 云配置切换为当前生效（写 emb_base_url/emb_model/emb_api_key 三键）。

    维度（dims）随套存储但不自动写入 emb_dims——维度切换需重建向量库，
    由前端在激活时弹确认引导（拍板 BUG-5：维度不同切换弹重建确认）。
    """
    target = next((p for p in _emb_profiles() if p.get("name") == name), None)
    if target is None:
        raise ValueError(f"Embedding 配置不存在：{name}")
    stored_key = target.get("api_key") or ""
    key_plain = crypto_service.try_decrypt(stored_key)
    if key_plain is None and stored_key.startswith("gAAAAA"):
        raise ValueError("密钥文件不匹配（secret.key 换机未迁移）——请重新填写该配置的 API Key")
    key_plain = key_plain or stored_key  # 旧明文数据回退（非密文形态）
    save({
        "emb_base_url": target.get("base_url") or "",
        "emb_model": target.get("model") or "",
        "emb_api_key": key_plain,
        _EMB_ACTIVE_KEY: name,
    })
    if not key_plain:
        # 同 ASR 口径：激活「无 Key 配置」显式清空旧 Key（防跨服务商串档误发凭证）
        _row = db.session.query(AppSetting).filter_by(
            user_id=current_uid(), key="emb_api_key").first()
        if _row:
            _row.value_text = ""
            db.session.commit()
    return list_emb_profiles()


def delete_emb_profile(name: str) -> dict:
    """删除一套 Embedding 云配置（当前生效被删则清空生效名）。"""
    import json as _json

    profiles = [p for p in _emb_profiles() if p.get("name") != name]
    updates = {_EMB_PROFILES_KEY: _json.dumps(profiles, ensure_ascii=False)}
    if get(_EMB_ACTIVE_KEY, "") == name:
        updates[_EMB_ACTIVE_KEY] = ""
    save(updates)
    return list_emb_profiles()


def save(updates: dict) -> dict:
    """批量保存设置（含校验）。

    参数：updates — {key: value}，秘密键传明文（内部加密）；传脱敏串则跳过（保持原值）
    返回：保存后的脱敏视图
    异常：ValueError — 权重总和≠100 或键非法
    """
    user_id = current_uid()
    # B-16 修（20261125）：字符串值统一 strip——API Key 粘贴带换行/空白会以
    # 「Illegal header value」裸异常炸用户（资料单双 key 挤一格实测复现）。
    updates = {k: (v.strip() if isinstance(v, str) else v) for k, v in updates.items()}
    # 20261126：bool 归一化——读端约定 `== "1"`（web_search_enabled 等全族），
    # API 直传 true 会存成 'True' 让开关静默失效（联网搜索实测不触发的根因）。
    # 前端本就发 '1'/'0' 字符串，此归一化只兜 API 直传/脚本场景。
    updates = {k: ("1" if v else "0") if isinstance(v, bool) else v
               for k, v in updates.items()}
    # 平台视频目录校验（v9：非空合法值/不与 data 重合/三平台不重复/可创建）
    from app.services.video_store import validate_platform_dirs

    err = validate_platform_dirs(updates)
    if err:
        raise ValueError(err)

    # 打分权重总和必须=100（PRD 6.3）
    weight_keys = {
        "score_weight_intent",
        "score_weight_quality",
        "score_weight_fresh",
        "score_weight_completeness",
    }
    if weight_keys & set(updates):
        current = {k: get(k, "0") for k in weight_keys}
        current.update({k: str(v) for k, v in updates.items() if k in weight_keys})
        try:
            total = sum(int(float(current[k] or 0)) for k in weight_keys)
        except ValueError:
            total = -1
        if total != 100:
            raise ValueError(f"四项打分权重总和必须为 100，当前为 {total}")

    # 联网搜索参数范围校验（v11 任务二：数量上限真实生效的第一道闸）
    # P1 修复：数值键防误输入（"abc" 会在读取点 int() 打挂学习页/出题）
    range_rules = {
        "search_video_limit": (1, 15),
        "search_web_limit": (0, 10),
        "study_new_cards_per_day": (0, 500),
        "study_max_cards_per_video": (1, 50),
        "study_daily_token_budget": (0, 10000000),
        "collect_daily_limit": (1, 10000),
        "collect_auto_hours": (1, 720),
        "comments_count": (1, 100),
        "stale_days": (0, 3650),
    }
    for rkey, (lo, hi) in range_rules.items():
        if rkey in updates and str(updates[rkey]).strip():
            try:
                rv = int(float(updates[rkey]))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{rkey} 必须是数字") from exc
            if not lo <= rv <= hi:
                raise ValueError(f"{rkey} 取值范围 {lo}-{hi}")
    if "search_platforms" in updates:
        valid_plats = {"douyin", "bilibili", "youtube"}
        plats = {x.strip() for x in str(updates["search_platforms"]).split(",") if x.strip()}
        if not plats or not plats <= valid_plats:
            raise ValueError("平台范围只能是 douyin/bilibili/youtube 的组合")
        updates["search_platforms"] = ",".join(sorted(plats))
    if "search_source_mode" in updates and updates["search_source_mode"] not in ("auto", "manual"):
        raise ValueError("搜索源模式只能是 auto 或 manual")
    if "study_desired_retention" in updates and str(updates["study_desired_retention"]).strip():
        try:
            rv = float(updates["study_desired_retention"])
        except (TypeError, ValueError) as exc:
            raise ValueError("study_desired_retention 必须是数字") from exc
        if not 0.7 <= rv <= 0.97:
            raise ValueError("study_desired_retention 取值范围 0.70-0.97")

    for key, value in updates.items():
        if key not in AppSetting.KEYS:
            raise ValueError(f"未知设置项：{key}")
        row = db.session.query(AppSetting).filter_by(user_id=user_id, key=key).first()
        if row is None:
            row = AppSetting(user_id=user_id, key=key)
            db.session.add(row)
        # 秘密键：若前端传的是脱敏串（含 ***），视为未修改，跳过
        if key in AppSetting.SECRET_KEYS and "***" in str(value):
            continue
        # v3 bug2 关联隐患：秘密键传空值不清空（防「只改别的设置时误清密保答案/Key」）
        if key in AppSetting.SECRET_KEYS and not str(value).strip():
            continue
        # 第三轮复审（🟡-1）：令牌键收到脱敏串（「…xxxx」尾4位形态）视为未修改——
        # 与 SECRET_KEYS 的 *** 防线对称；防止「前端全量回写 get_all 快照」类
        # 未来改动把脱敏串当真值落库
        if key in _TOKEN_MASK_KEYS and (str(value).startswith("…") or "***" in str(value)):
            continue
        if key in AppSetting.SECRET_KEYS:
            row.value_text = crypto_service.encrypt(str(value))
            row.is_secret = 1
        else:
            row.value_text = str(value)
    db.session.commit()
    return get_all(mask_secrets=True)
