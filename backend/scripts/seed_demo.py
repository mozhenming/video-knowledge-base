# -*- coding: utf-8 -*-
"""
演示数据灌库脚本（install.bat 调用；也可 --force 重灌）

职责：一键生成可完整演示的数据——2 个项目、30+ 张字段完整视频身份证（本地占位封面、
     高质量中文 AI 字段样例）、处理级别分层（部分仅身份证/部分已入知识库）、
     待确认分类样例、问答与搜索样例、1 篇分类知识页+归档样例。
设计：AI 字段与向量全部**写死/确定性生成**——无 LLM API、无网络也可完整演示
     检索与问答（哈希占位向量 hash 算法与 vector_store.fake_embedding 一致）。
用法：python scripts/seed_demo.py [--force]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402

# 演示视频条目：(标题, 文案, 关键词list, 摘要, 分类path或None, 标签list, 项目idx, days_ago, digg)
# 项目 idx：0=好用开源工具 1=Agent 学习收藏
DEMO_VIDEOS = [
    # ---- 项目 0：好用开源工具（15 条，覆盖开源工具/大模型分类）----
    ("OpenManus 开源 Agent 框架实战：从零搭建你的第一个 AI 智能体",
     "开源 Manus 复现项目 OpenManus 源码解析，含工具调用与规划模块实现，附完整 GitHub 地址",
     ["OpenManus", "开源", "Agent框架", "智能体", "实战"], "讲解开源 Agent 框架 OpenManus 的核心架构，包括规划模块、工具调用链路与记忆模块的实现方式，适合想快速搭建个人 Agent 的开发者。", "大模型/Agent 开发知识", ["Agent", "开源"], 0, 30, 8200),
    ("RAG 检索增强生成实战：向量数据库+大模型的知识库方案",
     "用最通俗的例子讲清 RAG 原理：文档切分、Embedding 向量化、相似检索与提示词组装",
     ["RAG", "检索增强", "向量数据库", "Embedding", "知识库"], "系统讲解 RAG 全流程：文档切分策略、Embedding 向量化、向量相似检索、提示词组装与引用标注，附 Python 代码示例。", "大模型/Agent 开发知识", ["RAG", "知识库"], 0, 45, 15600),
    ("LangGraph 入门教程：让大模型学会多步规划与状态管理",
     "LangGraph 状态机实战，实现一个多轮工具调用的 Agent，适合有 LangChain 基础的同学",
     ["LangGraph", "状态机", "多步规划", "Agent"], "LangGraph 核心概念与实战：状态定义、节点编排、条件边与人机协同中断，实现一个可多轮规划的任务型 Agent。", "大模型/Agent 开发知识", ["LangGraph"], 0, 60, 5400),
    ("简历投递神器：用 AI 自动匹配岗位 JD 并优化简历",
     "演示如何用大模型解析岗位 JD 关键词，自动调整简历措辞，提高面试命中率",
     ["AI简历", "岗位匹配", "JD解析", "求职工具"], "用大模型自动解析岗位 JD 的核心要求，对比简历关键词缺口并给出改写建议，帮助求职者针对性优化简历。", "大模型/Agent 实战项目", ["简历投递", "AI实战"], 0, 20, 20100),
    ("DeepSeek API 低成本接入指南：OpenAI 兼容协议一键切换",
     "DeepSeek 开放平台接入教程，base_url 与模型名配置，兼容 OpenAI SDK 的无缝迁移",
     ["DeepSeek", "API接入", "OpenAI兼容", "低成本"], "DeepSeek 开放平台注册与接入：base_url 配置、模型选择、OpenAI SDK 无缝切换与成本估算，适合个人开发者低成本上手大模型应用。", "大模型/Agent 开发知识", ["DeepSeek", "API"], 0, 15, 9800),
    ("本地跑大模型：Ollama 部署 Qwen 详细教程",
     "Ollama 一行命令部署通义千问，含模型下载、API 调用与 Open WebUI 搭建",
     ["Ollama", "本地部署", "Qwen", "私有化"], "Ollama 本地部署大模型全流程：模型下载、命令行与 API 调用、Open WebUI 界面搭建，实现零成本本地知识库问答。", "大模型/Agent 开发知识", ["本地部署", "Ollama"], 0, 10, 11200),
    ("抖音自动剪辑工作流：Python+FFmpeg 批量生成口播视频",
     "用脚本批量处理素材：字幕识别、智能裁剪、配音合成，自媒体矩阵提效方案",
     ["自动剪辑", "FFmpeg", "Python", "自媒体"], "Python 脚本驱动的自动剪辑工作流：批量字幕识别、智能裁剪静音段、TTS 配音合成，一条命令产出多平台口播视频。", None, ["自动化", "视频"], 0, 55, 3400),
    ("向量数据库选型：Chroma、Milvus、sqlite-vec 横向对比",
     "对比三款向量库的部署成本、性能与集成方式，单机场景 sqlite-vec 更香",
     ["向量数据库", "Chroma", "Milvus", "sqlite-vec", "选型"], "从部署成本、查询性能、集成方式三个维度对比主流向量数据库，给出单机、集群、嵌入式场景的选型决策树。", "大模型/Agent 开发知识", ["向量库", "选型"], 0, 8, 6700),
    ("Prompt Engineering 实战：让输出稳定可控的 6 个技巧",
     "提示词工程技巧：角色设定、少样本示例、输出契约、思维链、约束条件与格式控制",
     ["Prompt工程", "提示词", "输出契约", "思维链"], "提示词工程六大技巧：角色设定、少样本示例、输出 JSON 契约、思维链引导、边界约束与格式控制，显著提升大模型输出稳定性。", None, ["Prompt"], 0, 25, 18900),
    ("Chrome 插件开发入门：从 0 到 1 做一个划词翻译",
     "Chrome 插件开发入门：manifest v3、content script、消息通信，做一个划词翻译",
     ["Chrome插件", "前端", "manifest", "翻译工具"], "Chrome 浏览器插件开发入门实战：manifest v3 配置、content script 注入、popup 与后台消息通信，完整实现划词翻译功能。", "开源工具/开发工具", ["前端", "插件"], 0, 70, 4500),
    ("Flask 进阶：应用工厂模式与 Blueprint 大型项目组织",
     "Flask 工程化实践：应用工厂、蓝图拆分、扩展模式与配置管理，适合作品集项目",
     ["Flask", "应用工厂", "Blueprint", "工程化"], "Flask 大型项目组织方法：应用工厂函数、蓝图模块拆分、扩展实例模式与多环境配置管理，附完整目录结构示例。", "开源工具/开发工具", ["Flask", "后端"], 0, 40, 7200),
    ("Vue3 + Element Plus 后台管理系统实战搭建",
     "从零搭建 Vue3 管理后台：路由守卫、Pinia 状态管理、Axios 封装与权限控制",
     ["Vue3", "ElementPlus", "管理后台", "Pinia"], "Vue3 企业级管理后台搭建：组合式 API、路由守卫与权限、Pinia 状态管理、Axios 统一封装与表格表单最佳实践。", "开源工具/开发工具", ["Vue3", "前端"], 0, 35, 8800),
    ("SQLAlchemy 2.0 新特性速览：Mapped 类型标注实战",
     "SQLAlchemy 2.0 迁移指南：Mapped 类型提示、select 语法、关系加载策略",
     ["SQLAlchemy", "ORM", "Python", "类型标注"], "SQLAlchemy 2.0 核心新特性：Mapped 类型标注、声明式映射、select/insert 新语法与关系加载策略优化。", "开源工具/开发工具", ["SQLAlchemy"], 0, 18, 3900),
    ("知识管理方法论：PARA 方法与双链笔记实践",
     "Tiago Forte 的 PARA 知识管理法讲解，配合双链笔记构建第二大脑",
     ["PARA", "知识管理", "双链笔记", "第二大脑"], "PARA 知识管理方法（项目/领域/资源/归档）详解，配合双链笔记工具落地个人知识管理体系，让收藏真正被使用。", None, ["方法论"], 0, 90, 6100),
    ("Vibe Coding 时代：AI 辅助编程的真实效率边界",
     "实测 AI 写代码的真实效率：适合什么任务、如何写好需求描述、代码审查要点",
     ["AI编程", "VibeCoding", "效率", "代码审查"], "实测大模型辅助编程的效率边界：适合的任务类型、高质量需求描述方法与 AI 生成代码的审查要点。", None, ["AI编程"], 0, 5, 25600),
    # ---- 项目 1：Agent 学习收藏（14 条，聚焦 Agent 知识/面试/实战）----
    ("Agent 记忆模块实现方案对比：短期记忆、长期记忆与向量检索",
     "对比三种 Agent 记忆方案：窗口截断、数据库持久化、向量检索召回，附代码示例",
     ["Agent记忆", "长期记忆", "向量检索", "上下文管理"], "Agent 记忆模块三大方案对比：对话窗口截断、数据库持久化、向量检索召回，分析各自适用场景并附实现代码。", "大模型/Agent 开发知识", ["记忆模块", "Agent"], 1, 12, 16800),
    ("Agent 工具调用 Function Calling 详解与踩坑记录",
     "Function calling 原理与实战：JSON Schema 定义、并行调用、错误重试策略",
     ["FunctionCalling", "工具调用", "JSONSchema", "Agent"], "Function Calling 原理深度解析：参数 Schema 定义、并行工具调用、异常重试与工具结果回填，附多平台差异对照。", "大模型/Agent 开发知识", ["工具调用"], 1, 22, 12300),
    ("大模型微调还是 RAG？企业知识库两条路线深度对比",
     "从成本、效果、维护三角度对比微调与 RAG，给出选型决策树",
     ["微调", "RAG", "企业知识库", "选型"], "企业知识库建设两条路线对比：模型微调与 RAG 检索增强，从成本、效果、维护性角度给出量化选型决策树。", "大模型/Agent 开发知识", ["选型", "企业级"], 1, 50, 9100),
    ("AI 面试准备全流程：从八股到项目讲解的 STAR 法则",
     "AI 辅助面试准备工作流：生成八股、模拟面试官、项目 STAR 法则整理",
     ["AI面试", "STAR法则", "八股", "求职"], "用 AI 系统准备技术面试：知识八股生成、模拟面试官对练、项目经历 STAR 法则结构化整理与表达训练。", "大模型/Agent 面试", ["面试", "求职"], 1, 28, 14200),
    ("Agent 面试题精选：规划、记忆、工具调用三大模块高频问题",
     "整理 Agent 方向面试高频题：ReAct 原理、记忆方案选型、工具编排最佳实践",
     ["Agent面试", "ReAct", "高频题", "面试题"], "Agent 方向高频面试题整理：ReAct/Plan-and-Execute 原理、记忆方案选型、工具编排与容错，每题附参考答案要点。", "大模型/Agent 面试", ["面试题"], 1, 33, 7700),
    ("AutoGPT 到 CrewAI：多智能体框架演进史与选型",
     "梳理多智能体框架发展脉络：AutoGPT、MetaGPT、CrewAI、LangGraph 特性对比",
     ["多智能体", "CrewAI", "MetaGPT", "框架对比"], "多智能体框架演进与选型：从 AutoGPT 的自主循环到 CrewAI 的角色分工，对比四大框架的架构理念与适用场景。", "大模型/Agent 开发知识", ["多智能体"], 1, 65, 5800),
    ("手搓一个浏览器操作 Agent：Playwright + LLM 实战",
     "用 Playwright 驱动浏览器，大模型自主完成网页操作任务的完整实现",
     ["浏览器Agent", "Playwright", "自动化", "实战"], "浏览器操作 Agent 实战：Playwright 页面驱动、大模型视觉理解页面元素、任务拆解与操作执行闭环。", "大模型/Agent 实战项目", ["浏览器", "实战"], 1, 8, 10500),
    ("知识库问答系统评测方法：命中率、忠实度、用户体验",
     "RAG 系统评测体系：检索命中率、答案忠实度、引用准确性与人工评测设计",
     ["RAG评测", "命中率", "忠实度", "测试"], "知识库问答系统科学评测方法：检索命中率与召回率、答案忠实度评分、引用准确性校验与人工评测集设计。", None, ["评测"], 1, 42, 4300),
    ("MCP 协议详解：大模型连接工具的统一标准",
     "Model Context Protocol 原理与接入实战，一次开发对接多家大模型",
     ["MCP", "协议", "工具生态", "标准化"], "MCP（Model Context Protocol）深度解析：协议架构、Server/Client 通信、工具声明规范与实际接入示例。", "大模型/Agent 开发知识", ["MCP"], 1, 6, 13400),
    ("AI Agent 产品设计：从对话到任务完成的交互范式",
     "Agent 产品设计方法：任务澄清、进度反馈、失败兜底的交互设计原则",
     ["Agent产品", "交互设计", "用户体验"], "Agent 产品交互设计原则：意图澄清时机、任务进度可视化、失败兜底与人工接管，减少用户失控感。", None, ["产品设计"], 1, 38, 3600),
    ("从零实现 ReAct Agent：200 行代码的理解比读论文更深",
     "手写 ReAct 循环：思考-行动-观察闭环，彻底理解 Agent 工作原理",
     ["ReAct", "手写Agent", "原理", "代码实战"], "200 行 Python 手写 ReAct Agent：思考-行动-观察循环、工具注册与结果解析，比读论文更透彻地理解 Agent 原理。", "大模型/Agent 实战项目", ["ReAct", "手写"], 1, 16, 19800),
    ("向量检索调优实战：分块策略、混合检索与重排序",
     "RAG 检索质量调优：分块大小实验、BM25+向量混合、Cross-Encoder 重排序",
     ["检索调优", "混合检索", "重排序", "分块"], "向量检索效果调优三板斧：分块大小与边界实验、BM25 与向量混合召回、Cross-Encoder 重排序，附量化对比数据。", "大模型/Agent 开发知识", ["检索优化"], 1, 26, 8600),
    ("Agent 安全风险与防护：提示注入、工具滥用与权限边界",
     "Agent 安全专题：提示注入攻击手法、工具权限最小化、操作审计与沙箱",
     ["Agent安全", "提示注入", "权限控制", "防护"], "Agent 安全风险全景：提示注入攻击类型与防御、工具权限最小化原则、高危操作确认与审计日志设计。", None, ["安全"], 1, 48, 5200),
    ("开源 Agent 项目拆解：OpenHands 代码架构分析",
     "拆解 OpenHands（原 OpenDevin）架构：事件流、Agent 循环与沙箱执行",
     ["OpenHands", "源码分析", "架构", "开源项目"], "热门开源 Agent 项目 OpenHands 架构拆解：事件驱动内核、Agent 循环、Docker 沙箱执行环境与插件体系。", "大模型/Agent 实战项目", ["源码"], 1, 72, 2900),
    # ---- 项目 1 追加：社交类 2 条（演示跨分类检索与分类树「社交」分支）----
    ("社交破冰话术底层逻辑：怎样聊天不冷场",
     "从沟通心理学讲破冰：开放式提问、情绪共鸣、话题延伸三板斧，附场景演练",
     ["社交", "破冰", "话术", "沟通技巧"], "社交破冰三板斧：开放式提问引导表达、情绪共鸣建立连接、话题延伸避免冷场，配合场景演练示范。", "社交/两性社交", ["社交", "沟通"], 1, 85, 22000),
    ("向上沟通的艺术：跟领导汇报工作的正确姿势",
     "职场沟通课：结论先行、金字塔表达、管理预期，附汇报模板",
     ["向上沟通", "职场", "汇报", "金字塔原理"], "职场向上沟通方法：结论先行的金字塔表达、预期管理三要素、常见汇报场景模板与避坑指南。", "社交/公司应酬", ["职场", "沟通"], 1, 95, 16500),
]


def seed(force: bool = False) -> None:
    """灌入演示数据。"""
    from app.models import (
        CollectTask, KnowledgeChunk, Project, QARecord, SearchRecord, User, VideoCard, WikiPage,
    )
    from app.services import embedding_service, folder_service, vector_store
    from app.utils.paths import cover_path

    app = create_app()
    with app.app_context():
        user = User.query.filter_by(username="admin").first()
        if VideoCard.query.count() > 0 and not force:
            print("[跳过] 已有视频数据。如需重灌演示数据请加 --force")
            return
        if force:
            # 清空演示相关数据（保留账号与设置）
            # 先删子表再主表（批量 delete 不走 ORM cascade，必须显式清理防 UNIQUE 冲突）
            from app.models import UnansweredItem, VideoTag
            from app.models.study import (
                StudyCard, StudyChatMessage, StudyChatSession,
                StudyReview, StudySchedule,
            )

            # 20261113 孤儿清理：学习会话/卡片/调度/评审计引用 VideoCard——不随视频
            # 一起清会留悬空行（历史下拉出现「（无标题）」死会话），先删子表再主表
            for model in (VideoTag, KnowledgeChunk, QARecord, SearchRecord, UnansweredItem,
                          StudyChatMessage, StudyChatSession, StudyReview, StudySchedule,
                          StudyCard, VideoCard, CollectTask, Project, WikiPage):
                db.session.query(model).delete()
            db.session.commit()
            # 清向量
            with vector_store.vec_conn() as conn:
                conn.execute("DELETE FROM vec_chunks")
                conn.execute("DELETE FROM knowledge_chunk_fts")
                conn.commit()
            print("[清理] 已清空旧演示数据")

        folder_service.sync_preset_tree()

        # ---- 两个项目 ----
        p0 = Project(user_id=user.id, name="好用开源工具", source_collects_name="好用开源工具",
                     source_collects_id="demo1001", source_url="https://www.douyin.com/user/self?showTab=favorite_collection",
                     mode="collects", status="completed", video_count=0, is_demo=1,
                     last_sync_at=datetime.now() - timedelta(days=1))
        p1 = Project(user_id=user.id, name="Agent 学习收藏", source_collects_name="Agent 学习收藏",
                     source_collects_id="demo1002", mode="collects", status="completed", video_count=0, is_demo=1,
                     last_sync_at=datetime.now() - timedelta(hours=5))
        db.session.add_all([p0, p1])
        db.session.flush()

        from app.models import Folder, VideoTag

        def find_folder(path):
            # v5 bug1：演示视频固定挂演示树节点（与正式树同名分类互不干扰）
            return Folder.query.filter_by(
                user_id=user.id, path=path, is_deleted=0, view_scope="demo"
            ).first()

        included_count = 0
        pending_count = 0
        for idx, (title, desc, kws, summary, folder_path, tags, pidx, days_ago, digg) in enumerate(DEMO_VIDEOS):
            folder = find_folder(folder_path) if folder_path else None
            # 处理级别分层演示：约 2/3 已入库（included），1/3 仅身份证（excluded）
            should_include = idx % 3 != 2
            video = VideoCard(
                user_id=user.id,
                project_id=[p0, p1][pidx].id,
                platform="douyin",
                aweme_id=f"demo{idx:04d}",
                source_collects_id=[p0, p1][pidx].source_collects_id,
                source_collects_name=[p0, p1][pidx].name,
                folder_id=folder.id if folder else None,
                folder_status="confirmed" if folder else "pending",
                folder_suggest_id=folder.id if (folder and idx % 4 == 1) else None,
                folder_suggest_reason="标题与摘要匹配该分类主题（演示 AI 建议待确认）" if (folder and idx % 4 == 1) else None,
                title=title,
                desc_text=desc,
                author_nickname=["技术老王", "AI实验室", "开源前线", "职场充电站"][idx % 4],
                sec_uid=f"demosec{idx:04d}",
                video_url=f"https://www.douyin.com/video/demo{idx:04d}",
                ai_keywords=json.dumps(kws, ensure_ascii=False),
                ai_summary=summary,
                enrich_status="done",
                kb_status="included" if should_include else "excluded",
                digg_count=digg if idx % 7 != 3 else None,  # 少量缺失演示降级
                collect_count=digg // 3,
                comment_count=digg // 12,
                play_count=digg * 18,
                duration_ms=(90 + idx * 13) * 1000,
                publish_time=datetime.now() - timedelta(days=days_ago),
                status="invalid" if idx == 13 else "normal",  # 1 条失效演示健康状态
                is_demo=1,  # v4 条3/7：演示资料标记
                collected_at=datetime.now() - timedelta(days=days_ago // 2),
                synced_at=datetime.now() - timedelta(days=1),
            )
            db.session.add(video)
            db.session.flush()
            for tag in tags:
                db.session.add(VideoTag(video_id=video.id, tag=tag))
            # 占位封面（PIL 色块）
            from app.adapters.base import RawVideo
            from app.services import cover_util

            cover_util._generate_placeholder(
                RawVideo(aweme_id=video.aweme_id, title=title), cover_path(video.aweme_id)
            )
            video.cover_local_path = f"covers/{video.aweme_id}.jpg"
            if should_include:
                included_count += 1
            else:
                pending_count += 1
        db.session.commit()

        # ---- 已入库视频批量向量化（本地模型就位=真实向量；未配置=哈希占位向量）----
        indexed = 0
        vec_failed = 0
        for video in VideoCard.query.filter_by(kb_status="included").all():
            try:
                indexed += embedding_service.index_video(video).get("chunks", 0)
            except Exception as exc:
                print(f"[警告] 视频 {video.aweme_id} 索引失败：{exc}")
        db.session.commit()
        # 汇总如实（20261118 修复：此前恒称「哈希占位向量已就位」，向量写入失败被掩盖）
        try:
            from app.models import KnowledgeChunk

            vec_failed = KnowledgeChunk.query.filter(
                KnowledgeChunk.embedding_status == "failed").count()
        except Exception:
            pass

        # ---- 采集任务样例（成功记录，供任务列表演示）----
        task = CollectTask(
            user_id=user.id, project_id=p0.id, type="collects", target_name="demo1001",
            status="success", progress=len(DEMO_VIDEOS[:16]), total_count=16,
            success_count=len(DEMO_VIDEOS[:16]), started_at=datetime.now() - timedelta(days=1),
            finished_at=datetime.now() - timedelta(days=1, minutes=-12),
        )
        db.session.add(task)

        # ---- 问答样例（1 个会话：命中 + 未收录待补）----
        import uuid

        sid_hit = "demo-" + uuid.uuid4().hex  # P0-4：演示会话带 demo- 前缀（正式模式历史列表过滤）
        db.session.add_all([
            QARecord(user_id=user.id, session_id=sid_hit, role="user", question="我收藏过 RAG 相关的内容吗"),
            QARecord(user_id=user.id, session_id=sid_hit, role="assistant", intent="find_video",
                     answer="在知识库中找到 2 个相关视频：《RAG 检索增强生成实战》《大模型微调还是 RAG？》。[知识库]",
                     sources_json=json.dumps([{"type": "知识库", "video_id": 2, "title": "RAG 检索增强生成实战：向量数据库+大模型的知识库方案", "video_url": "https://www.douyin.com/video/demo0001"}], ensure_ascii=False),
                     hit_stats=json.dumps({"hits": 2, "elapsed_ms": 45})),
        ])
        sid_miss = "demo-" + uuid.uuid4().hex  # P0-4：同上
        db.session.add_all([
            QARecord(user_id=user.id, session_id=sid_miss, role="user", question="我收藏过量子计算入门教程吗"),
            QARecord(user_id=user.id, session_id=sid_miss, role="assistant", intent="find_video",
                     answer="未在知识库中收录与该问题相关的内容，我不会编造收藏事实。", unanswered_flag=1),
        ])

        # ---- 搜索记录样例 ----
        db.session.add(SearchRecord(
            user_id=user.id, raw_query="AI 自动生成视频剪辑的工具", clarify_round=1,
            keywords_json=json.dumps(["AI视频生成", "自动剪辑"], ensure_ascii=False),
            results_json=json.dumps([{"direction": "AI视频生成", "items": []}], ensure_ascii=False),
            session_id=uuid.uuid4().hex,
        ))

        # ---- 知识页样例 + 归档（借鉴增强 A/B 演示）----
        folder_rag = find_folder("大模型/Agent 开发知识")
        if folder_rag:
            video_ids = [v.id for v in VideoCard.query.filter_by(folder_id=folder_rag.id, kb_status="included").all()]
            db.session.add(WikiPage(
                user_id=user.id, folder_id=folder_rag.id,
                title="大模型/Agent 开发知识 · 知识页",
                content_md=(
                    "# 大模型/Agent 开发知识 · 知识页\n\n"
                    "## 核心要点\n"
                    "1. Agent 的三大核心模块是规划、记忆与工具调用，OpenManus/LangGraph 等框架均围绕此展开[1][2]。\n"
                    "2. 记忆方案选型：短期用窗口截断，长期用向量检索召回[8]。\n"
                    "3. Function Calling 需定义严格 JSON Schema，并设计并行调用与错误重试[9]。\n\n"
                    "## 关键实体与概念\n"
                    "- **RAG**：检索增强生成，知识库问答的主流路线[2]\n"
                    "- **MCP**：工具连接的统一协议标准[18]\n\n"
                    "## 空白与待补充\n"
                    "该分类暂缺「Agent 评估」与「成本优化」主题的视频，建议补充收藏。\n\n"
                    "## 来源清单\n"
                    + "\n".join(f"{i+1}. 视频#{vid}" for i, vid in enumerate(video_ids[:10]))
                ),
                source_video_ids=json.dumps(video_ids),
                source_hash="seed",
                archived_md="\n---\n\n### 📌 归档问答（演示）\n\n**问**：记忆模块怎么实现？\n\n向量检索召回是长期记忆主流方案[8]。\n\n[知识库]",
                version=1, compiled_at=datetime.now() - timedelta(hours=2),
            ))
        db.session.commit()

        print("=" * 50)
        print("[完成] 演示数据灌入成功")
        # 条目7：演示数据必须全部带 is_demo=1（检索侧据此强制排除；demo* 前缀为双保险识别）
        flagged = VideoCard.query.filter_by(is_demo=1).count()
        if flagged != len(DEMO_VIDEOS):
            print(f"[警告] 演示标记不全：is_demo=1 仅 {flagged}/{len(DEMO_VIDEOS)}（检索强制过滤会漏条目）")
        else:
            print(f"  · 演示标记：{flagged} 张全部 is_demo=1（问答引用/搜索结果强制排除）")
        print(f"  · 项目：2 个（好用开源工具 / Agent 学习收藏）")
        print(f"  · 视频身份证：{len(DEMO_VIDEOS)} 张（其中已入知识库 {included_count}、仅身份证 {pending_count}、失效 1）")
        if vec_failed:
            print(f"  · 知识片段（向量+FTS）：{indexed} 条（⚠ 其中 {vec_failed} 条向量写入失败"
                  f"——多为维度不一致，请到设置页点「一键重建全库向量」后重试）")
        else:
            print(f"  · 知识片段（向量+FTS）：{indexed} 条（向量就绪，无 API 也可检索）")
        print(f"  · 分类树：{folder_service.sync_preset_tree()} 预置节点")
        print("  · 问答/搜索样例、知识页+归档样例已就绪")
        print("  · 登录：admin / admin123")
        print("=" * 50)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="清空后重灌")
    args = parser.parse_args()
    seed(force=args.force)
