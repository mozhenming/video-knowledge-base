<div align="center">

# 📚 视频知识库 · Video Knowledge Base

**把你的视频收藏变成可检索、可问答的个人知识库**

[English](README.en.md) | 简体中文

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)](https://python.org)
[![Vue 3](https://img.shields.io/badge/Vue-3-42b883)](https://vuejs.org)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000)](https://flask.palletsprojects.com)
[![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)](#快速开始)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](#参与贡献)

*本地优先 · AI 驱动 · 自托管 · 开源免费*

</div>

> **v1.8.7 新特性** — 导出功能全面修复 · 0token 零成本问答 · 双库搜索统一 · Embedding 云/本地优先切换 · 懒人助手闭环报告 · [完整更新日志](docs/CHANGELOG.md)

---

## 为什么选择视频知识库？

刷了 500+ 个收藏视频，想找的时候翻不到？视频知识库帮你把**抖音/B站/YouTube** 的视频收藏一键采集、AI 增强、向量化入库——用自然语言就能搜到、问到、学到。

**谁适合用**：学习党（网课/教程收藏管理）、内容创作者（素材知识库）、知识工作者（行业视频资料库）、AI 爱好者（本地 RAG 实践）。

| 痛点 | 视频知识库的解法 |
|---|---|
| 收藏了 500+ 视频，想找时翻不到 | **语义搜索**——「找 RAG 相关的教程」直接命中 |
| 视频内容看完就忘，笔记散落各处 | **AI 问答**——基于你的收藏内容回答问题，带引用溯源 |
| 手动整理分类太累，关键词打不准 | **AI 自动增强**——自动提取关键词、生成摘要、推荐分类 |
| 想系统复习某个主题，资料东一块西一块 | **知识图谱**——实体关联可视化，知识点一网打尽 |
| 工具太重、数据上云不安全 | **本地优先**——数据全在你自己的电脑上，不出本机 |

## 产品预览

<div align="center">

| 概览仪表盘 | AI 知识问答 |
|:---:|:---:|
| ![概览仪表盘——展示视频统计、采集成功率、问答命中率等关键指标](docs/screenshots/01-dashboard.png) | ![AI 知识问答——基于收藏内容的智能问答界面，带引用溯源](docs/screenshots/02-qa.png) |

| 采集项目看板 | 知识库文档 |
|:---:|:---:|
| ![采集项目看板——视频卡片网格，支持分类筛选和批量操作](docs/screenshots/03-projects.png) | ![知识库文档——每条视频自动生成 Markdown 文档，分类树浏览](docs/screenshots/04-docs.png) |

| 知识图谱 | 智能配置 |
|:---:|:---:|
| ![知识图谱——实体关联可视化，知识点一网打尽](docs/screenshots/05-graph.png) | ![智能配置——LLM/Embedding/ASR 多模型配置界面](docs/screenshots/08-settings.png) |

</div>

## 核心功能

<table>
<tr>
<td width="50%">

### 智能采集
- **多平台支持**：抖音 / B站 / YouTube
- **一键入库**：粘贴链接自动生成视频身份证
- **整夹采集**：收藏夹批量导入，进度实时可视
- **Cookie 管理**：扫码登录，登录态自动维护

</td>
<td width="50%">

### AI 增强
- **自动摘要**：AI 生成结构化知识摘要
- **智能关键词**：自动提取 5-15 个检索关键词
- **分类推荐**：AI 建议分类归属
- **多模型支持**：DeepSeek / Kimi / 通义 / Ollama 等

</td>
</tr>
<tr>
<td width="50%">

### 智能检索
- **语义搜索**：向量检索 + 关键词混合召回
- **双库架构**：身份证库（全量）+ 知识库（精选）分场景
- **知识图谱**：实体抽取 + 关联可视化
- **全文搜索**：文件名/标题/摘要/正文全覆盖

</td>
<td width="50%">

### 知识问答
- **RAG 问答**：基于你的收藏内容精准回答
- **引用溯源**：[n] 引用可点击跳转原视频
- **深度思考**：复杂问题开启 LLM 推理
- **0token 模式**：零成本直出（片段+寒暄）

</td>
</tr>
<tr>
<td width="50%">

### 知识管理
- **文档镜像**：每条视频自动生成 Markdown 文档
- **分类树**：拖拽/合并/同步到磁盘文件夹
- **学习笔记**：一键生成学习笔记 / 知识页
- **待补清单**：记录想看但还没收藏的内容

</td>
<td width="50%">

### 本地部署
- **一键安装**：Windows 安装包，开箱即用
- **本地模型**：支持本地 Embedding + 语音转写
- **MCP 集成**：暴露给 AI 助手（Claude Code 等）
- **数据备份**：一键导出/导入 zip 数据包

</td>
</tr>
</table>

## 快速开始

### 方式一：Windows 安装包（推荐）

1. 下载 [最新 Release](../../releases/latest) 中的 `视频知识库-Setup-v1.8.7.exe`
2. 双击安装 → 一路下一步（保持默认路径——数据目录跟随安装位置）
3. 桌面图标启动 → 浏览器自动打开 `http://127.0.0.1:5000`
4. 默认账号 `admin` / `admin123` 登录

> 详细安装步骤见 [docs/快速开始.md](docs/快速开始.md)

### 方式二：从源码运行

```bash
# 1. 克隆仓库
git clone https://github.com/your-username/video-knowledge-base.git
cd video-knowledge-base

# 2. 安装依赖（Windows）
install.bat

# 3. 启动
start.bat
```

### 配置 AI 模型（可选但推荐）

进入 **设置 → 基础设置**，填入你的 LLM API 信息：

| 配置项 | 示例 |
|---|---|
| Base URL | `https://api.deepseek.com/v1` |
| API Key | `sk-xxxxxxxxxxxxxxxx` |
| 模型名 | `deepseek-chat` |

支持任何 OpenAI 兼容接口：DeepSeek / Kimi / 通义千问 / Ollama / 豆包等。

> 完整配置指南见 [docs/配置指南.md](docs/配置指南.md)

## 技术架构

```
前端 (Vue 3 + Element Plus + Pinia + ECharts)
    ↕ REST API
后端 (Flask + SQLite + sqlite-vec + APScheduler)
    ├── AI 增强    → LLM API（多模型）+ Prompt 工程
    ├── 向量检索    → sqlite-vec（语义搜索）+ FTS5（关键词）
    ├── 知识图谱    → LightRAG（实体抽取+关联可视化）
    └── 采集引擎    → f2 / yt-dlp（抖音/B站/YouTube）
```

## 文档

| 文档 | 说明 |
|---|---|
| [快速开始](docs/快速开始.md) | 从安装到上手 10 分钟 |
| [配置指南](docs/配置指南.md) | LLM / ASR / Embedding / 代理配置 |
| [常见问题](docs/FAQ.md) | 踩坑与解决方案 |
| [更新日志](docs/CHANGELOG.md) | 版本历史与特性变更 |

## 参与贡献

欢迎 Issue 和 PR！

1. Fork 本仓库
2. 创建特性分支 (`git checkout -b feature/amazing`)
3. 提交变更 (`git commit -m 'Add amazing feature'`)
4. 推送分支 (`git push origin feature/amazing`)
5. 发起 Pull Request

**开发规范**：
- 提交前跑 `pytest backend/tests -q` 确保 660 测试全绿
- 前端改动跑 `cd frontend && npm run build`
- 遵循 [AGENTS.md](AGENTS.md) 中的代码规约

## 隐私承诺

- 出站请求仅限：你配置的模型 API、三平台网页接口（你的 Cookie，只读）、智能搜索联网源（可关）
- **无遥测、无 CDN、无数据上传**
- 数据库 / 密钥 / 导出文件全在项目目录内，删除文件夹即彻底清除

## 开源协议

[MIT License](LICENSE)

内置模型与依赖声明见 [LICENSE-NOTICE.md](LICENSE-NOTICE.md)。漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。

---

<div align="center">

**觉得有用请给个 Star 支持一下！**

</div>
