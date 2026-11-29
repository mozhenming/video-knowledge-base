# -*- coding: utf-8 -*-
"""
抖音模拟数据源（Mock）

职责：无真实 Cookie/断网环境下提供确定性模拟数据，保证采集→看板→问答→搜索
     全流程可演示可自测（PRD 交付要求：演示数据保证可演示）。
设计：数据确定性（同 aweme_id 恒同内容），支持翻页与「采集完整率」演示；
     封面用 PIL 本地生成色块图，零外网请求。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.adapters.base import CollectsFolder, RawVideo

# 两个模拟收藏夹（与附录 C 分类呼应，便于演示分类功能）
MOCK_COLLECTS = [
    CollectsFolder(collects_id="1001", name="好用开源工具", total_number=15),
    CollectsFolder(collects_id="1002", name="Agent 学习收藏", total_number=14),
]

# 标题/文案池：覆盖开源工具、Agent、大模型、社交话题，保证分类建议与检索有料
_TITLE_POOL = [
    ("OpenManus 开源 Agent 框架实战：从零搭建你的第一个 AI 智能体",
     "开源 Manus 复现项目 OpenManus 源码解析，含工具调用与规划模块实现，附完整 GitHub 地址"),
    ("3 分钟看懂 RAG 检索增强生成：向量数据库+大模型的最佳拍档",
     "用最通俗的例子讲清 RAG 原理：文档切分、Embedding 向量化、相似检索与提示词组装"),
    ("LangGraph 入门教程：让大模型学会多步规划与状态管理",
     "LangGraph 状态机实战，实现一个多轮工具调用的 Agent，适合有 LangChain 基础的同学"),
    ("简历投递神器：用 AI 自动匹配岗位 JD 并优化简历",
     "演示如何用大模型解析岗位 JD 关键词，自动调整简历措辞，提高面试命中率"),
    ("DeepSeek API 低成本接入指南：OpenAI 兼容协议一键切换",
     "DeepSeek 开放平台接入教程，base_url 与模型名配置，兼容 OpenAI SDK 的无缝迁移"),
    ("本地跑大模型：Ollama 部署 Qwen 详细教程",
     "Ollama 一行命令部署通义千问，含模型下载、API 调用与 Open WebUI 搭建"),
    ("抖音自动剪辑工作流：Python+FFmpeg 批量生成口播视频",
     "用脚本批量处理素材：字幕识别、智能裁剪、配音合成，自媒体矩阵提效方案"),
    ("Agent 记忆模块实现方案对比：短期记忆、长期记忆与向量检索",
     "对比三种 Agent 记忆方案：窗口截断、数据库持久化、向量检索召回，附代码示例"),
    ("社交破冰话术底层逻辑：怎样聊天不冷场",
     "从沟通心理学讲破冰：开放式提问、情绪共鸣、话题延伸三板斧，附场景演练"),
    ("向上沟通的艺术：跟领导汇报工作的正确姿势",
     "职场沟通课：结论先行、金字塔表达、管理预期，附汇报模板"),
    ("Prompt Engineering 实战：让输出稳定可控的 6 个技巧",
     "提示词工程技巧：角色设定、少样本示例、输出契约、思维链、约束条件与格式控制"),
    ("向量数据库选型：Chroma、Milvus、sqlite-vec 横向对比",
     "对比三款向量库的部署成本、性能与集成方式，单机场景 sqlite-vec 更香"),
    ("微信机器人开发：用 itchat 和大模型做一个自动回复助手",
     "个人微信机器人实战，接入大模型 API 实现智能回复，含防封号要点"),
    ("Python 爬虫进阶：用 Playwright 处理动态渲染页面",
     "Playwright 自动化教程：元素等待、截图、无头模式与反检测基础"),
    ("知识管理方法论：PARA 方法与双链笔记实践",
     "Tiago Forte 的 PARA 知识管理法讲解，配合双链笔记构建第二大脑"),
    ("Vibe Coding 时代：AI 辅助编程的真实效率边界",
     "实测 AI 写代码的真实效率：适合什么任务、如何写好需求描述、代码审查要点"),
    ("从 0 到 1 做一个浏览器插件：Chrome Extension 入门",
     "Chrome 插件开发入门：manifest v3、content script、消息通信，做一个划词翻译"),
    ("大模型微调还是 RAG？企业知识库两条路线深度对比",
     "从成本、效果、维护三角度对比微调与 RAG，给出选型决策树"),
    ("Agent 工具调用 Function Calling 详解与踩坑记录",
     "Function calling 原理与实战：JSON Schema 定义、并行调用、错误重试策略"),
    ("短视频运营数据分析：用 Python 挖掘爆款视频特征",
     "爬取公开榜单数据做分析：发布时间、标签、时长与流量的关系，含可视化"),
    ("Flask 进阶：应用工厂模式与 Blueprint 大型项目组织",
     "Flask 工程化实践：应用工厂、蓝图拆分、扩展模式与配置管理，适合作品集项目"),
    ("Vue3 + Element Plus 后台管理系统实战搭建",
     "从零搭建 Vue3 管理后台：路由守卫、Pinia 状态管理、Axios 封装与权限控制"),
    ("SQLAlchemy 2.0 新特性速览：Mapped 类型标注实战",
     "SQLAlchemy 2.0 迁移指南：Mapped 类型提示、select 语法、关系加载策略"),
    ("普通人如何用 AI 面试准备：从八股到项目讲解",
     "AI 辅助面试准备工作流：生成八股、模拟面试官、项目 STAR 法则整理"),
]

# 作者池
_AUTHORS = ["技术老王", "AI实验室", "代码小新", "大模型笔记", "开源前线", "职场充电站", "数据玩家"]

PAGESIZE = 10  # 模拟每页条数（验证翻页逻辑）


def list_collects() -> list[CollectsFolder]:
    """返回模拟收藏夹列表。"""
    return list(MOCK_COLLECTS)


def collect_videos_page(collects_id: str, max_cursor: int = 0, count: int = PAGESIZE):
    """按游标返回一页模拟视频（确定性生成）。

    返回：(videos, {"has_more": bool, "max_cursor": int})
    """
    folder = next((f for f in MOCK_COLLECTS if f.collects_id == collects_id), MOCK_COLLECTS[0])
    total = folder.total_number
    start = max_cursor
    end = min(start + count, total)
    videos = [_make_video(i, folder) for i in range(start, end)]
    has_more = end < total
    return videos, {"has_more": has_more, "max_cursor": end}


def video_detail(aweme_id: str) -> RawVideo | None:
    """按 aweme_id 生成单条模拟视频（支持手动入库演示）。"""
    try:
        idx = int(aweme_id.split("_")[-1]) % len(_TITLE_POOL)
    except (ValueError, IndexError):
        idx = 0
    return _make_video(idx, MOCK_COLLECTS[0], fixed_aweme_id=aweme_id)


def search_posts(keyword: str, offset: int = 0, count: int = 15) -> list[RawVideo]:
    """模拟站内搜索：按关键词过滤标题池（保证演示时结果与问题相关）。"""
    kw = keyword.lower()
    matched = [
        (i, t)
        for i, t in enumerate(_TITLE_POOL)
        if kw in t[0].lower() or kw in t[1].lower() or _match_pinyin_free(kw, t)
    ]
    if not matched:  # 无命中时返回全部（保证演示有结果可看）
        matched = list(enumerate(_TITLE_POOL))
    page = matched[offset : offset + count]
    return [_make_video(i, None, search_rank=offset + rank + 1) for rank, (i, _) in enumerate(page)]


def _match_pinyin_free(kw: str, title_pair: tuple[str, str]) -> bool:
    """简单中文子串匹配（关键词任一字命中即算，提升演示命中率）。"""
    text = title_pair[0] + title_pair[1]
    return any(ch in text for ch in kw if "一" <= ch <= "鿿")


def _make_video(idx: int, folder: CollectsFolder | None, fixed_aweme_id: str | None = None,
                search_rank: int | None = None) -> RawVideo:
    """构造第 idx 条模拟视频（确定性：内容只与 idx 相关）。"""
    title, desc = _TITLE_POOL[idx % len(_TITLE_POOL)]
    aweme_id = fixed_aweme_id or f"mock{folder.collects_id if folder else 's'}{idx:04d}"
    author = _AUTHORS[idx % len(_AUTHORS)]
    # 统计数据做确定性波动（含少量缺失字段演示降级）
    base = 1000 + (idx * 137) % 8000
    digg = None if idx % 7 == 0 else base  # 每 7 条缺点赞数（演示字段缺失降级）
    publish = datetime.now() - timedelta(days=(idx * 3) % 400, hours=idx % 24)
    return RawVideo(
        aweme_id=aweme_id,
        title=title,
        desc_text=desc,
        author_nickname=author,
        sec_uid=f"mocksec{idx:04d}",
        video_url=f"https://www.douyin.com/video/{aweme_id}",
        cover_remote_url="",  # mock 不下载，由 seed 直接生成本地色块封面
        digg_count=digg,
        collect_count=base // 3,
        comment_count=base // 10,
        play_count=base * 20,
        share_count=base // 20,
        duration_ms=(60 + (idx * 17) % 600) * 1000,
        publish_time=publish,
        extra={"search_rank": search_rank} if search_rank else {},
    )
