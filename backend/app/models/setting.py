# -*- coding: utf-8 -*-
"""
应用设置模型

职责：键值对存储全部可配置项（模型配置/打分权重/采集参数/开关，PRD 设置页要求）。
安全：is_secret=1 的键（API Key）value_text 存 Fernet 密文，回显脱敏（mask_api_key）。
生效方式：保存后即时生效——服务每次从库读取（无进程内长缓存）。
"""
from __future__ import annotations

from app.extensions import db


class AppSetting(db.Model):
    """应用设置表（user_id + key 唯一）。"""

    __tablename__ = "app_setting"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    key = db.Column(db.String(64), nullable=False)
    value_text = db.Column(db.Text, default="")
    is_secret = db.Column(db.Integer, default=0)  # 1 = Fernet 加密存储（API Key 类）

    __table_args__ = (db.UniqueConstraint("user_id", "key", name="uk_setting"),)

    # 设置键名常量（避免各处魔法字符串）
    KEYS = (
        "llm_base_url",
        "llm_api_key",
        "llm_model",
        "llm_temperature",
        "llm_max_tokens",
        "llm_profiles",  # 多套模型配置 JSON（下拉切换，bug5 需求）
        "active_llm_profile",  # 当前生效配置名
        "model_capabilities",  # 模型参数兼容能力 JSON（v3 建议5：json_mode/thinking_fields）
        "custom_model_templates",  # 用户自定义模型参数模板 JSON 数组（v11：不限于内置模板）
        "deep_think_qa",  # 知识库问答深度思考开关（0/1）
        "deep_think_search",  # 智能搜索深度思考开关（0/1）
        "knowledge_expand_qa",  # 知识扩展开关（v4 条4：关=严格知识库，开=知识库为主模型为辅）
        "ui_mode",  # 全局视图模式（v4 条3：demo 演示 / real 正式）
        "security_question",  # 密保问题（忘记密码找回，v2 建议4）
        "security_answer",  # 密保答案（Fernet 加密）
        "local_auto_login",  # 免密登录开关（私人设备，v2 建议4）
        "emb_base_url",
        "emb_api_key",
        "emb_model",
        "emb_dims",
        "emb_model_path",  # 本地 Embedding 模型选择（设置页下拉，名称或路径；第一轮 B/C 组收口）
        "score_weight_intent",  # 意图契合 40
        "score_weight_quality",  # 内容质量 25
        "score_weight_fresh",  # 时效性 20
        "score_weight_completeness",  # 完整度 15
        "search_top_n",
        "collect_delay_min",
        "collect_delay_max",
        "collect_daily_limit",
        "collect_login_cooldown",  # 采集登录后冷却秒数（第一轮 A 组 13：防风控，默认 5）
        "ai_summary_on_import",  # 入库时自动抓抖音官方 AI 总结（章节要点面板，默认 1 开）
        "web_search_enabled",  # 通用 Web 搜索开关（默认关，仅开关位）
        "local_embed_enabled",  # 本地 Embedding 开关位（第一轮 B 组起支持本地 onnx 推理）
        "bili_cookie",  # B站登录态（SESSDATA 等，Fernet 加密；收藏夹/字幕/AI总结用）
        "bili_cookie_status",  # 0.3：B站 Cookie 健康状态（valid/invalid/unknown，启动校验写入）
        "bili_cookie_checked_at",  # 0.3：B站 Cookie 最近校验时间
        "default_ai_level",  # 默认处理级别 basic/enriched/full（借鉴增强 E）
        "consent_accepted_at",  # 合规知情同意时间
        "wizard_step",  # 向导当前步 0-3，支持回退（第一轮 D 组 条目2）
        # ---- 视频下载策略（v9：三选一全局生效，默认 extract_only 仅提取不保存）----
        "video_download_policy",  # extract_only=仅提取不保存 / temp=提取后删 / keep=下载并保留
        "video_quality",  # 0.6 下载画质 480p/720p/1080p/max（仅模式三 keep 生效；转写素材固定最低）
        "stale_days",  # 1.3 古早阈值（天，默认 540；发布距今超过则建议标古早；0=关闭自动建议）
        "batch_asr_fallback",  # 1.5 批量导入无字幕视频本地转写（默认关；开=官方字幕空的走 ASR，串行慢速）
        "inbox_token",  # v1.5 1.5 零摩擦入库口令（书签脚本用；空=入口关闭）
        # ---- ASR 引擎管理（1.1 换型）----
        "asr_engine",  # sensevoice（默认）/ whisper / cloud——本地主引擎，失败自动降级链
        "asr_engine_chain",  # v1.7.1：转写引擎顺序（cloud_first 默认/local_first/cloud_only/local_only）——官方字幕恒在 ASR 前
        "asr_cloud_enabled",  # 云 ASR 开关（默认关；首次开启需隐私告知确认）
        "asr_cloud_provider",  # 云服务商（aliyun）
        "asr_cloud_model",  # 云模型名（paraformer-v2 / SenseVoiceSmall / whisper-large-v3 等）
        "asr_cloud_base_url",  # v1.7.0 J1：OpenAI 兼容族接口根（硅基流动/Groq/OpenAI）
        "asr_cloud_api_key",  # 云 ASR API Key（Fernet 加密，SECRET_KEYS）
        "asr_cloud_profiles",  # v1.8.0 补丁条5：云 ASR 多配置库 JSON（api_key 内部密文）
        "asr_cloud_active_profile",  # v1.8.0 补丁条5：当前生效的云 ASR 配置名
        "asr_llm_punctuate",  # v1.7.0 I5：转写文本 LLM 标点提纯开关（默认开=1；批量整夹跳过）
        "asr_model_path",  # 本地 ASR 模型选择（设置页下拉；第一轮 B/C 组收口）
        # BUG-10（20261129）：subtitle_ingest_mode/embedding_eval_mode/comments_in_search
        # 三键随「字幕/评论退出索引」口径重构作废——旧库残留键值无副作用（get 兜底 default）
        # BUG-2/5（20261129）：Embedding 云配置库 + 找料四档（照抄云 ASR 形态）
        "emb_profiles",  # Embedding 云配置库 JSON（api_key 内部密文）
        "emb_profiles_active",  # 当前生效的 Embedding 云配置名
        "emb_chain",  # 找料四档：cloud_first（默认）/local_first/cloud_only/local_only
        "local_gpu_enabled",  # v1.8.0：本地推理 GPU 加速开关（默认关；前置=检测到显卡且显存达标）
        "recall_vec_threshold",  # 评测轮 N15：向量相似度截断阈值（L2 距离，0=不过滤；最佳值由评测扫描写入）
        "qa_hit_filter",  # 评测轮双层确认②：召回后 LLM 相关性二次确认开关（默认 1 开；0=关省 token）
        "zero_token_qa",  # BUG-13（20261129）：0token 直出开关（默认关=LLM 为主；开=完全跳过 LLM 片段直出）
        # ---- N14/N20 分功能温度键（1.8.1 修复轮：调优抓手——各功能独立可调不改代码）----
        "qa_temperature",  # 知识库问答温度（默认 0.3=稳定优先）
        "study_temperature",  # 学习老师温度（默认 0.6=讲解生动）
        "quiz_temperature",  # 出题/判分温度（默认 0.2=严格）
        "punc_temperature",  # 标点提纯温度（默认 0.1=保守不改写）
        "search_local_enabled",  # 1.4 搜索源·本地知识库开关（默认开；只勾本地=零外网请求）
        "search_card_enabled",  # v1.6.3 搜索源·本地身份证开关（默认开；字段关键词直查）
        # ---- 定时增量采集（2.7）----
        "collect_auto_enabled",  # 开关（默认关）
        "collect_auto_hours",  # 间隔小时（默认 24）
        "collect_auto_targets",  # 目标收藏夹 media_id（逗号分隔）
        "collect_auto_last",  # 上次执行时间（ISO，内部状态）
        # ---- 评论抓取（2.3，默认关）----
        "comments_enabled",  # 开关（默认关；开=入库时顺带抓评论）
        "comments_count",  # 抓取条数（默认 20，1-100）
        "comments_filter",  # likes=纯点赞排序 / llm=点赞粗筛+LLM 精选存 3 条
        # ---- MCP 工具集（3.1/3.4）----
        "mcp_enabled",  # MCP HTTP 通道开关（默认关）
        "mcp_token",  # MCP 连接令牌（本地令牌鉴权；空=HTTP 通道不开放）
        "mcp_dangerous_enabled",  # 危险工具开关（默认关，需显式开启；管 MCP 远端通道）
        "mcp_confirm_token",  # 一次性危险操作确认令牌（校验即焚，内部状态）
        # ---- 懒人助手三档权限（v1.8.4：strict/standard/auto，管内嵌 agent 通道）----
        "agent_permission_mode",  # strict=改动就问 / standard=高风险才问（默认）/ auto=完全放行
        "vectorize_auto_cloud",  # 云 Embedding 自动向量化开关（P2 修 20261118：曾漏登记被 save 拒写）
        # ---- 学习闭环（v1.5 阶段 2）----
        "study_desired_retention",  # 目标记忆保持率（0.85/0.90/0.93，默认 0.90）
        "study_new_cards_per_day",  # 每日新卡上限（默认 10）
        "study_max_cards_per_video",  # 每视频最大卡数（默认 8）
        "study_daily_token_budget",  # 每日出题 token 预算（默认 100000）
        "study_auto_generate",  # 入库自动生成学习卡（默认关）
        "update_check_url",  # 4.5 更新源（远端版本 JSON；空=仅手动检查提示）
        "network_proxy",
        "mcp_token_issued_at",  # P2-13：令牌签发时间（30 天过期校验）  # P1-0d：外网代理（socks5://127.0.0.1:1080 或 http://host:port；空=用环境变量）
        "video_dir_douyin",  # 抖音视频文件目录（空=默认 {应用根}/video/douyin）
        "video_dir_bilibili",  # B站视频文件目录（空=默认 {应用根}/video/bilibili）
        "video_dir_youtube",  # YouTube视频文件目录（空=默认 {应用根}/video/youtube）
        # ---- 产物路径管理（0.1：空=恢复默认派生，见 services/storage_service.py）----
        "path_exports",  # 导出目录（默认 {数据根}/exports）
        "path_logs",  # 日志目录（默认 {数据根}/logs）
        "path_covers",  # 封面缓存目录（默认 {数据根}/uploads/covers）
        "path_asr_models",  # ASR 模型缓存（默认 {应用根}/models）
        "path_temp",  # 临时文件（默认 video/_temp/，0.1 替代系统 %TEMP%）
        "path_cache",  # 可再生缓存（默认 {应用根}/cache；yt-dlp/jieba 等，一键清理）
        # ---- 联网搜索增强（v11：智能搜索联网检索网页与开源项目）----
        "search_video_limit",  # 视频结果条数上限（1-15，默认 15）
        "search_web_limit",  # 联网结果条数上限（0-10，默认 10；0=关闭联网）
        "search_platforms",  # 平台范围（逗号分隔：douyin,bilibili,youtube）
        "search_source_mode",  # 搜索源模式 auto=自动（有key优先）/ manual=手动指定
        "search_manual_sources",  # 手动模式选中的源（逗号分隔：tavily,anysearch,free,github）
        "search_github_enabled",  # GitHub 项目搜索独立开关（v12：开=≤8条高分项目；关=不搜省 token）
        "anysearch_base_url",  # AnySearch API 地址（默认 https://api.anysearch.com，可改自建）
        "tavily_api_key",  # Tavily 官方源 Key（选填；留空不走该源）
        "exa_api_key",  # v1.7.0：Exa 搜索源（免费额度，入联网降级链）
        "anysearch_api_key",  # AnySearch Key（选填；留空匿名模式）
        "github_token",  # GitHub Token（选填；免 key 可用，填了提高限额）
        # ---- 以下为 v8 遗留键（代码已不再读取，保留仅为兼容历史行）----
        "video_store_dir",  # （废弃 v9）旧单一视频目录
        "download_video_douyin",  # （废弃 v9）被 video_download_policy 取代
        "download_video_bili",  # （废弃 v9）
        "download_video_youtube",  # （废弃 v9）
    )
    # 秘密键：写入时加密、读取时脱敏
    SECRET_KEYS = frozenset({"llm_api_key", "emb_api_key", "security_answer", "bili_cookie",
                             "tavily_api_key", "exa_api_key", "anysearch_api_key",
                             "github_token", "asr_cloud_api_key"})
