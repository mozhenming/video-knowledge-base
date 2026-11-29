# -*- coding: utf-8 -*-
"""
LLM / Embedding 客户端（OpenAI 兼容协议）

职责：封装 chat/completions 与 embeddings 调用（豆包 Ark/DeepSeek/Kimi/通义/Ollama 等
     只要 OpenAI 兼容即可接入），提供测试连接、JSON 模式、token 统计回调。
安全红线（PRD）：只发送必要文本（标题/摘要/片段/问题）；**严禁 Cookie 进 prompt**；
     API Key 从设置库解密后仅存于内存变量，不落日志。
降级策略：未配置 → LLMNotConfiguredError（API 层转 1001 由前端引导），不崩溃。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import httpx

from app.services import audit_service, settings_service
from app.utils.result import LLMNotConfiguredError

logger = logging.getLogger(__name__)

TIMEOUT = 60.0  # 单次请求超时（秒）
# v1.7.0 终测加固：read 拆出来收紧到 30s——httpx read timeout 是「单次读间隔」，
# 慢速滴流响应可以绕过总时长挂起整条线程（实测 kg 入图线程挂 8 分钟+）；
# 30s 无新字节即断，走调用方重试/降级
READ_TIMEOUT = 30.0
# 真实链路实测（20261120）：深度思考模型（GLM-4.7-Flash 等）首字节前推理 30s+，
# 30s 读超时必命中 → 深度思考调用放宽到 120s（仍小于总超时的防滴流语义由总时长兜底）
THINKING_READ_TIMEOUT = 120.0
THINKING_TIMEOUT = 180.0  # 深度思考总时长：推理+生成长回答可 2-3 分钟
_RETRY = 1  # 失败重试次数（网络抖动兜底）


def _config() -> tuple[str, str, str, float, int]:
    """读取 LLM 配置（内部明文）。返回 (base_url, api_key, model, temperature, max_tokens)。"""
    base_url = settings_service.get("llm_base_url").rstrip("/")
    api_key = settings_service.get("llm_api_key")
    model = settings_service.get("llm_model")
    try:
        temperature = float(settings_service.get("llm_temperature", "0.3"))
    except ValueError:
        temperature = 0.3
    try:
        max_tokens = int(settings_service.get("llm_max_tokens", "2048"))
    except ValueError:
        max_tokens = 2048
    return base_url, api_key, model, temperature, max_tokens


def is_configured() -> bool:
    """LLM 是否已配置（base_url 与 model 均非空）。"""
    base_url, _, model, _, _ = _config()
    return bool(base_url and model)


def _capabilities() -> dict:
    """读取模型参数兼容能力（v3 建议5）。

    返回：{"json_mode": bool, "thinking_fields": [...]}；未配置时用宽松默认。
    """
    import json as _json

    raw = settings_service.get("model_capabilities", "")
    if not raw:
        return {"json_mode": True, "thinking_fields": ["enable_thinking", "reasoning_effort"]}
    try:
        data = _json.loads(raw)
        return {
            "json_mode": bool(data.get("json_mode", True)),
            "thinking_fields": list(data.get("thinking_fields") or []),
        }
    except (_json.JSONDecodeError, TypeError):
        return {"json_mode": True, "thinking_fields": []}


def _human_http_error(status: int, body: str) -> str:
    """HTTP 错误码转人话（防原始 JSON 泄出到聊天 UI——v1.8.0 N3 同类问题）。"""
    hints = {
        429: "模型限流（请求过于频繁或超出免费额度），请等 1~2 分钟再试，或在设置里切换其他模型配置",
        401: "API Key 无效或已过期，请到设置→模型相关检查 Key",
        402: "模型账户余额不足，请充值该 Key 或到设置里切换其他模型配置",
        403: "无权访问该模型（Key 权限不足或模型未开通）",
        404: "模型名或 API 地址不存在，请检查拼写",
        500: "模型服务端临时故障，请稍后再试",
        503: "模型服务繁忙，请稍后再试",
    }
    if status in hints:
        return hints[status]
    return f"模型返回 HTTP {status}：{(body or '')[:120]}"


class _DeterministicLLMError(RuntimeError):
    """确定性错误（欠费 402 / 鉴权 401 / 权限 403）——重试不会变好，直接短路。

    20261126 实测：MiMo 欠费期间每个请求仍重试 2 次+JSON 降级再试，
    enrich 批量单轮 200 条各耗 ~10s、日志刷 2414 行 402——确定性错误必须秒失败。
    """


def chat(
    messages: list[dict],
    json_mode: bool = False,
    temperature: float | None = None,
    thinking: bool = False,
    tools: list[dict] | None = None,
    max_tokens: int | None = None,
) -> dict:
    """对话补全。

    参数：messages — [{"role":"system|user","content":...}]
          json_mode — 请求 JSON 输出（部分厂商支持 response_format；不支持时靠 prompt 契约）
          temperature — 覆盖设置中的温度
          thinking — 深度思考模式：注入推理指令并透传厂商思考开关（无害字段网关自动忽略）
          max_tokens — 覆盖设置中的输出上限（N14：短输出场景按次收敛，全局键仍为默认）
    返回：{"content": str, "prompt_tokens": int, "completion_tokens": int, "total_tokens": int,
            "reasoning": str}
    异常：LLMNotConfiguredError — 未配置
          RuntimeError — 请求失败（含重试后）
    """
    base_url, api_key, model, temp, max_tokens_cfg = _config()
    if not base_url or not model:
        raise LLMNotConfiguredError()
    if temperature is not None:
        temp = temperature
    if max_tokens is not None:
        max_tokens_cfg = max_tokens

    # 深度思考：绝大多数 OpenAI 兼容接口对未知字段容错，逐个透传常见开关；
    # 同时在指令层要求逐步推理（不支持思考机制的模型也能得到更严谨的输出）
    send_messages = messages
    if thinking and not json_mode and not tools:
        send_messages = [
            {
                "role": "system",
                "content": "请先逐步深度推理（分析问题、拆解要点、推敲结论），"
                "再给出最终回答；推理过程可简要呈现，结论务必清晰。",
            }
        ] + list(messages)

    payload: dict = {
        "model": model,
        "messages": send_messages,
        "temperature": temp,
        "max_tokens": max_tokens_cfg,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    # 按模型能力标记控制可选字段（v3 建议5：不同厂商参数兼容性不同，
    # 模板里声明了能力就只发声明的字段；未声明则全试 + 400 自动降级）
    capabilities = _capabilities()
    json_ok = capabilities.get("json_mode", True)
    thinking_fields = capabilities.get("thinking_fields", ["enable_thinking", "reasoning_effort"])

    if json_mode and json_ok:
        payload["response_format"] = {"type": "json_object"}
    if thinking:
        # 常见思考开关字段（仅发模板声明支持的；不支持的厂商不会收到）
        if "enable_thinking" in thinking_fields:
            payload["enable_thinking"] = True  # 通义 Qwen 系
        if "reasoning_effort" in thinking_fields:
            payload["reasoning_effort"] = "medium"  # OpenAI o 系/部分网关
    elif "enable_thinking" in thinking_fields:
        # 20261126 Reasoning 模型适配：Xing4.0 等默认每请求长思考，非思考模式
        # 不显式关闭会撞 READ_TIMEOUT=30s（enrich 实测 130s read timeout 两连败）。
        # 无害字段：不支持的网关忽略；严格网关 400 时下方有 pop 重试兜底。
        payload["enable_thinking"] = False

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"  # Ollama 本地可无 Key

    url = f"{base_url}/chat/completions"
    last_error: Exception | None = None
    for attempt in range(_RETRY + 1):
        try:
            started = time.time()
            # trust_env=False：直连。本机挂 SOCKS 全局代理（如 v2rayN 的 ALL_PROXY）时，
            # httpx trust_env 读到 socks5:// 且未装 socksio 会直接 ImportError——
            # 模板端点（MiMo/DeepSeek/Kimi/通义/本地 Ollama）均为国内可直连或本机
            _read_t = THINKING_READ_TIMEOUT if thinking else READ_TIMEOUT
            _total_t = THINKING_TIMEOUT if thinking else TIMEOUT
            resp = httpx.post(url, json=payload, headers=headers,
                              timeout=httpx.Timeout(_total_t, read=_read_t), trust_env=False)
            elapsed_ms = int((time.time() - started) * 1000)
            if resp.status_code != 200:
                # 400 且含 response_format：部分厂商不支持 JSON mode → 去掉重试一次
                if json_mode and resp.status_code == 400 and attempt == 0:
                    payload.pop("response_format", None)
                    continue
                # 400 且带思考字段：厂商不认字段 → 去掉再试（多数 API 会忽略，少数严格网关会拒）
                # 20261126：条件从 thinking 放宽到「payload 带了思考字段」——
                # 非思考模式新增的 enable_thinking=False 同样享受 400 降级
                if resp.status_code == 400 and attempt == 0 and (
                        "enable_thinking" in payload or "reasoning_effort" in payload):
                    payload.pop("enable_thinking", None)
                    payload.pop("reasoning_effort", None)
                    continue
                # 确定性错误（欠费/鉴权/权限）：重试不会变好 → 短路秒失败
                if resp.status_code in (401, 402, 403):
                    raise _DeterministicLLMError(
                        _human_http_error(resp.status_code, resp.text))
                # 真实链路实测（20261120）：原始 JSON 错误体泄出到助手/问答 UI 不友好——
                # 常见码人话化，未知码保留状态码+截断原文
                raise RuntimeError(_human_http_error(resp.status_code, resp.text))
            data = resp.json()
            message = data["choices"][0].get("message", {}) or {}
            content = message.get("content") or ""
            reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
            has_tool_calls = bool(message.get("tool_calls"))
            # 思考型模型可能 content 为空、reasoning 有值 → 需回填，避免界面空回答。
            # N25：json_mode 下不回填——回填文本会破坏 JSON 契约（横测实测 folder_checkup
            # 「体检结果解析失败」根因）；json 时保持空交由 chat_json 重试提取
            # 对账实锤（20261120）：tools 模式（agent 多轮）下中间轮回填的占位+500字摘要
            # 会被 orchest 循环当正文反复拼接污染最终回答（mimo 实测 11 次重复）——
            # 中间轮（有 tool_calls）跳过回填；最终轮 content 空 → reasoning 全文才是真答案
            if not content and reasoning and not json_mode and not has_tool_calls:
                content = reasoning
            usage = data.get("usage", {}) or {}
            result = {
                "content": content,
                "reasoning": reasoning,
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
                "elapsed_ms": elapsed_ms,
                # 3.2 function calling（tools 模式）：模型请求的工具调用
                "tool_calls": message.get("tool_calls") or None,
            }
            # token 消耗审计（成本统计）
            if result["total_tokens"]:
                audit_service.log_token_usage("chat", result["total_tokens"], model)
            return result
        except LLMNotConfiguredError:
            raise
        except _DeterministicLLMError:
            raise  # 欠费/鉴权/权限：确定性错误不重试（20261126 短路）
        except Exception as exc:
            last_error = exc
            logger.warning("LLM 调用失败（第 %s 次）：%s", attempt + 1, exc)
            time.sleep(1.5 * (attempt + 1))  # 短退避后重试一次
    raise RuntimeError(f"LLM 调用失败：{last_error}")


def chat_vision(prompt: str, image_paths: list[str], temperature: float | None = None) -> str:
    """多模态图文问答（v1.6.3 图文一期）：本地图片 → base64 data URL → OpenAI 兼容 vision。

    消息形态按 OpenAI 兼容约定：content 为 [{type:"text"...},{type:"image_url"...}] 列表；
    仅全模态模型（MiMo 全模态/GPT-4o/Gemini 兼容网关等）支持，纯文本模型会报错——
    由调用方捕获给降级说明。返回模型回复文本（异常抛 RuntimeError/LLMNotConfiguredError）。
    """
    import base64
    import mimetypes

    parts: list[dict] = [{"type": "text", "text": prompt}]
    for p in (image_paths or [])[:8]:  # ≤8 张（一期上限；以模型支持为准）
        path = Path(p)
        if not path.is_file():
            continue
        mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        parts.append({"type": "image_url",
                      "image_url": {"url": f"data:{mime};base64,{b64}"}})
    if len(parts) == 1:
        raise RuntimeError("没有可用的本地图片文件")
    result = chat([{"role": "user", "content": parts}], temperature=temperature)
    return result.get("content") or ""


def build_vision_content(prompt: str, images: list[str] | None) -> str | list:
    """构造多模态消息 content（v1.7.0 多模态二期）。

    images 为 dataURL（data:image/...;base64,....）列表（≤8 张）——前端 FileReader
    直传；空/None 返回纯文本 prompt（兼容所有模型）。OpenAI 兼容 content 列表直通
    chat() 的 messages（厂商不支持多模态时由调用方捕获报错给降级提示）。
    """
    urls = [u for u in (images or []) if isinstance(u, str) and u.startswith("data:image/")][:8]
    if not urls:
        return prompt
    parts: list[dict] = [{"type": "text", "text": prompt}]
    for u in urls:
        parts.append({"type": "image_url", "image_url": {"url": u}})
    return parts


def chat_json(messages: list[dict]) -> dict:
    """JSON 模式对话 + 解析容错：json_mode → 失败重试 → 正则抽取首个 JSON。

    N25 增强：思考型模型（content 空、全部写进 reasoning）——reasoning 尾部
    常有结论 JSON，从 reasoning 提取兜底；两轮都空才判失败。
    返回：解析后的 dict/list
    异常：ValueError — 无法解析出 JSON
    """
    try:
        result = chat(messages, json_mode=True)
    except _DeterministicLLMError:
        raise  # 确定性错误透传给调用方（enrich 批量据此中止，不再逐条耗尽）
    except (ValueError, RuntimeError):
        result = None
    if result is not None:
        try:
            return _loads_loose(result["content"])
        except ValueError:
            pass
        # N25：思考型模型 reasoning 兜底——content 空时结论常在 reasoning 末尾。
        # 审核修（🟡）：复用首次调用的 result（旧版同参二次调用=契约解析失败最坏 3 次 LLM 成本）
        reasoning = result.get("reasoning") or ""
        if reasoning:
            # 取 reasoning 最后一个 {...} 块（结论通常在思考结束后）
            tail = re.findall(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", reasoning[-3000:], re.DOTALL)
            if tail:
                try:
                    return json.loads(tail[-1])
                except json.JSONDecodeError:
                    pass
    # 契约失败 → 纯文本重试一次（去掉 response_format）
    # N19：重试可观测——审计标记+日志（token 翻倍对预算敏感场景不可再静默）
    try:
        from app.services.audit_service import log as _audit_log
        _audit_log("llm_json_retry", {"reason": "json_contract_fail"})
    except Exception:
        pass  # 脚本/离线场景无审计上下文——不阻断主链路
    logger.warning("chat_json JSON 契约失败——降级纯文本重试一次（成本翻倍，已记审计 llm_json_retry）")
    result = chat(messages, json_mode=False)
    return _loads_loose(result["content"])


def _loads_loose(text: str) -> dict:
    """宽松 JSON 解析：整体解析 → 代码块剥离 → 首个 {...} 正则抽取。"""
    text = text.strip()
    # 剥离 ```json ... ``` 围栏
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    brace = re.search(r"\{.*\}", text, re.DOTALL)
    if brace:
        try:
            return json.loads(brace.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError(f"无法解析模型输出为 JSON：{text[:120]}")


def embed(texts: list[str], is_query: bool = False) -> list[list[float]]:
    """批量文本向量化（BUG-5 修 20261129：找料四档 emb_chain，照抄转写四档形态）。

    emb_chain 档位（设置键，默认 cloud_first）：
      cloud_first — 云优先（云失败自动回本地）
      local_first — 本地优先（失败回云）
      cloud_only  — 仅云
      local_only  — 仅本地
    旧口径修正：原实现「本地解析成功即恒用本地」——云端配置被静默压住
    （拍板批一⑤：云端 bge-m3 测试成功但生效仍是本地 harrier）。
    注意：云与本地输出维度可能不同——档位/模型切换后需重建向量库
    （维度不一致时 rag_retriever._semantic_stale 会停用语义通道并提示重建）。

    参数：texts — 文本列表
          is_query — True=查询侧（检索问句，Harrier 系本地模型会加官方指令前缀）；
                     False=文档侧（入库切块原样）。云端 API 不区分（服务端自行处理）。
    返回：向量列表（与 texts 等长同序）
    异常：LLMNotConfiguredError — 未配置 Embedding（调用方降级 keyword 档）
          RuntimeError — 云调用失败
          local_embedding.LocalModelError — 本地模型未装/推理失败（调用方降级 keyword 档）
    """
    from app.services import model_scan

    chain = (settings_service.get("emb_chain", "cloud_first") or "cloud_first").strip() \
        or "cloud_first"
    target = model_scan.current_embedding_target()
    local_ready = target["kind"] == "local"

    def _try_local() -> list[list[float]]:
        from app.services import local_embedding

        return local_embedding.embed_texts(texts, target["path"], is_query=is_query)

    def _try_cloud() -> list[list[float]]:
        base_url = settings_service.get("emb_base_url").rstrip("/") or settings_service.get(
            "llm_base_url"
        ).rstrip("/")
        api_key = settings_service.get("emb_api_key") or settings_service.get("llm_api_key")
        model = settings_service.get("emb_model") or settings_service.get("llm_model")
        if not base_url or not model:
            raise LLMNotConfiguredError("请先在设置中配置 Embedding（或复用对话模型配置）")
        # 未配置独立 emb 时的降级：用对话模型名调 embeddings 通常会失败 → 调用方捕获后走 keyword 档
        # （dims 死赋值移除：token 记账已按文本长度估，不再读维度）
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {"model": model, "input": texts}
        try:
            # trust_env=False 同 chat()：防本机 SOCKS 代理把 httpx 客户端初始化炸掉
            with httpx.Client(timeout=TIMEOUT, trust_env=False) as client:
                resp = client.post(f"{base_url}/embeddings", json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            vectors = [item["embedding"] for item in sorted(data["data"], key=lambda x: x["index"])]
            total = sum(len(v) for v in vectors)
            if total:
                # 复审修（🟡）：旧公式 total//dims*len(texts)=n²（成本审计严重失真）——按文本长度估
                audit_service.log_token_usage("embed", sum(len(t) for t in texts), model)
            return vectors
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"Embedding 返回 HTTP {exc.response.status_code}") from exc

    # 四档解析（BUG-5）
    if chain == "cloud_only":
        return _try_cloud()
    if chain == "local_only":
        if not local_ready:
            raise LLMNotConfiguredError("找料档位=仅本地，但未安装本地 Embedding 模型——请在设置中选模型或换档")
        return _try_local()
    if chain == "local_first":
        if local_ready:
            try:
                return _try_local()
            except Exception as exc:
                logger.info("本地向量化失败（本地优先档，回云兜底）：%s", exc)
        return _try_cloud()
    # cloud_first（默认）
    try:
        return _try_cloud()
    except Exception as exc:
        if local_ready:
            logger.info("云端向量化失败（云优先档，回本地兜底）：%s", exc)
            return _try_local()
        raise




def test_connection(override: dict | None = None) -> dict:
    """LLM 连接测试：最小 1-token 请求，返回 ok/latency/message。

    参数：override — {"base_url","api_key","model"} 表单值试连（不落库）；
          api_key 含 ***（脱敏回显）或为空时自动回退库中已存 Key。
          用于「先测试后保存」：错 Key 试连失败不再污染已存配置（v11 bug#15）。
    返回：{"ok": bool, "message": str, "latency_ms": int, "model": str}
    """
    if override:
        base_url = str(override.get("base_url") or "").rstrip("/")
        model = str(override.get("model") or "")
        api_key = str(override.get("api_key") or "")
        if not api_key or "***" in api_key:
            api_key = settings_service.get("llm_api_key")
        if not base_url or not model:
            return {"ok": False, "message": "请先填写 Base URL 与模型名", "latency_ms": 0, "model": model}
        import httpx as _hx
        started = time.time()
        try:
            resp = _hx.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"},
                json={"model": model, "messages": [{"role": "user", "content": "ping，请回复 pong"}],
                      "max_tokens": 8, "temperature": 0},
                timeout=TIMEOUT, trust_env=False,
            )
            latency = int((time.time() - started) * 1000)
            if resp.status_code != 200:
                return {"ok": False, "message": f"连接失败：HTTP {resp.status_code} {resp.text[:120]}",
                        "latency_ms": latency, "model": model}
            content = ((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return {"ok": True, "message": f"连接成功，模型回复：{content[:50]}",
                    "latency_ms": latency, "model": model}
        except Exception as exc:
            return {"ok": False, "message": f"连接失败：{exc}",
                    "latency_ms": int((time.time() - started) * 1000), "model": model}
    base_url, api_key, model, _, _ = _config()
    if not base_url or not model:
        return {"ok": False, "message": "请先填写 Base URL 与模型名", "latency_ms": 0, "model": model}
    started = time.time()
    try:
        result = chat([{"role": "user", "content": "ping，请回复 pong"}], temperature=0)
        latency = int((time.time() - started) * 1000)
        return {
            "ok": True,
            "message": f"连接成功，模型回复：{result['content'][:50]}",
            "latency_ms": latency,
            "model": model,
        }
    except LLMNotConfiguredError as exc:
        return {"ok": False, "message": str(exc), "latency_ms": 0, "model": model}
    except Exception as exc:
        return {
            "ok": False,
            "message": f"连接失败：{exc}",
            "latency_ms": int((time.time() - started) * 1000),
            "model": model,
        }


def test_embedding(override: dict | None = None) -> dict:
    """Embedding 连接测试：对单文本向量化并返回维度与耗时。

    参数：override — {"model": ...} 本地模型名/路径试本地形态（不落库）；
          或 {"base_url","api_key","model"} 云端试连（api_key 含 *** 时回退库中已存 Key）。
          None=按当前已存配置自动判断（本地优先，与 embed() 同口径）。
    返回：{"ok": bool, "dims": int, "latency_ms": int, "message": str, "model": str}
    失败分类中文（第一轮 B 组）：Key 错（401/403）/ 网络不通（连接失败/超时）/
          模型未安装（本地缺文件）/ 其它（含 HTTP 状态与原因摘要）。
    """
    started = time.time()

    def _fail(msg: str, model: str = "") -> dict:
        return {"ok": False, "dims": 0,
                "latency_ms": int((time.time() - started) * 1000),
                "message": msg, "model": model}

    # ---- 本地模型形态 ----
    local_dir = None
    if override and str(override.get("model") or "").strip():
        model_name = str(override.get("model")).strip()
        # v1.7.0 终测修复：override 带 base_url = 明确云端试连——model 直接当云模型名
        # （原逻辑把含 "/" 的云模型名如 BAAI/bge-m3 误判为本地路径 → 云端试连全被挡）
        if override.get("base_url"):
            local_dir = None
        else:
            from app.services import model_scan

            local_dir = model_scan.resolve_local_model(model_name)
            if local_dir is None and any(s in model_name for s in ("/", "\\", ":")):
                return _fail(f"模型未安装：路径不存在或不是模型目录「{model_name[:60]}」", model_name)
    else:
        from app.services import model_scan

        target = model_scan.current_embedding_target()
        if target["kind"] == "local":
            local_dir = model_scan.resolve_local_model(target["path"] or target["name"])
            model_name = target.get("name") or ""
        else:
            model_name = ""
    if local_dir is not None:
        from app.services import local_embedding

        result = local_embedding.probe(local_dir)
        return {"ok": result["ok"], "dims": result["dims"],
                "latency_ms": result["latency_ms"],
                "message": result["message"], "model": local_dir.name}

    # ---- 云端形态（表单试连 或 已存配置）----
    if override and any(override.get(k) for k in ("base_url", "api_key", "model")):
        base_url = str(override.get("base_url") or "").rstrip("/")
        model = str(override.get("model") or "")
        api_key = str(override.get("api_key") or "")
        if not api_key or "***" in api_key:
            api_key = settings_service.get("emb_api_key") or settings_service.get("llm_api_key")
        if not base_url or not model:
            return _fail("请先填写 Base URL 与模型名", model)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            import httpx as _hx

            with _hx.Client(timeout=TIMEOUT, trust_env=False) as client:
                resp = client.post(f"{base_url}/embeddings",
                                   json={"model": model, "input": ["连接测试文本"]},
                                   headers=headers)
            if resp.status_code in (401, 403):
                return _fail("API Key 无效或无权限，请检查 Key 是否正确", model)
            if resp.status_code == 404:
                return _fail(f"模型或接口不存在（HTTP 404）：请检查模型名 {model[:40]}", model)
            if resp.status_code != 200:
                return _fail(f"连接失败：HTTP {resp.status_code} {resp.text[:120]}", model)
            data = resp.json()
            vecs = sorted(data.get("data") or [], key=lambda x: x.get("index", 0))
            dim = len(vecs[0].get("embedding") or []) if vecs else 0
            return {"ok": True, "dims": dim,
                    "latency_ms": int((time.time() - started) * 1000),
                    "message": f"向量化成功，维度 {dim}", "model": model}
        except Exception as exc:
            return _fail(_classify_cloud_error(exc), model)
    try:
        vectors = embed(["连接测试文本"])
        dim = len(vectors[0]) if vectors else 0
        return {"ok": True, "message": f"向量化成功，维度 {dim}", "dims": dim,
                "latency_ms": int((time.time() - started) * 1000),
                "model": settings_service.get("emb_model") or settings_service.get("llm_model")}
    except LLMNotConfiguredError as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(_classify_cloud_error(exc))


def _classify_cloud_error(exc: Exception) -> str:
    """云端 Embedding 失败分类（中文）：Key 错 / 网络不通 / 其它。"""
    import httpx as _hx

    if isinstance(exc, _hx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return "API Key 无效或无权限，请检查 Key 是否正确"
        return f"连接失败：HTTP {code}"
    if isinstance(exc, (_hx.ConnectError, _hx.ConnectTimeout)):
        return f"网络连接失败：无法访问服务地址（{str(exc)[:80]}）"
    if isinstance(exc, (_hx.ReadTimeout, _hx.WriteTimeout, _hx.PoolTimeout)):
        return "网络连接超时：请检查网络后重试"
    text = str(exc)
    if "401" in text or "403" in text or "invalid api key" in text.lower():
        return "API Key 无效或无权限，请检查 Key 是否正确"
    return f"Embedding 失败：{text[:120]}"
