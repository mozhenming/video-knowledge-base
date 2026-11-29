<div align="center">

# Video Knowledge Base

**Turn your video collections into a searchable, askable personal knowledge base**

[English](README.en.md) | [简体中文](README.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)](https://python.org)
[![Vue 3](https://img.shields.io/badge/Vue-3-42b883)](https://vuejs.org)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000)](https://flask.palletsprojects.com)
[![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)](#quick-start)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](#contributing)

*Local-first · AI-powered · Self-hosted · Open source*

</div>

> **What's New in v1.8.7** — Export downloads fixed · 0-token Q&A mode · Dual-library search · Embedding cloud/local priority switching · Assistant closed-loop reporting · [Full changelog](docs/CHANGELOG.md)

---

## Why Video Knowledge Base?

Collected 500+ videos but can't find them when you need them? Video Knowledge Base helps you **collect, enhance, and index** your Douyin/Bilibili/YouTube favorites — then search, ask, and learn using natural language.

**Who is this for**: Students (course/tutorial collection), content creators (material knowledge base), knowledge workers (industry video library), AI enthusiasts (local RAG practice).

| Pain Point | Solution |
|---|---|
| 500+ saved videos, can't find anything | **Semantic search** — "find RAG tutorials" finds them instantly |
| Watch and forget, notes scattered everywhere | **AI Q&A** — grounded answers citing your own videos |
| Manual tagging is tedious | **AI auto-enhance** — auto keywords, summaries, smart categorization |
| Want to review a topic systematically | **Knowledge graph** — entity relationships visualized |
| Heavy tools, data goes to the cloud | **Local-first** — everything stays on your machine |

## Screenshots

<div align="center">

| Dashboard | AI Knowledge Q&A |
|:---:|:---:|
| ![Dashboard showing video stats, collection success rate, and Q&A hit rate](docs/screenshots/01-dashboard.png) | ![AI-powered Q&A with citation tracing based on your video collection](docs/screenshots/02-qa.png) |

| Collection Board | Knowledge Docs |
|:---:|:---:|
| ![Collection board with video card grid, category filters, and batch operations](docs/screenshots/03-projects.png) | ![Auto-generated Markdown docs per video with category tree browsing](docs/screenshots/04-docs.png) |

| Knowledge Graph | Smart Settings |
|:---:|:---:|
| ![Knowledge graph with entity relationship visualization](docs/screenshots/05-graph.png) | ![Multi-model configuration for LLM, Embedding, and ASR](docs/screenshots/08-settings.png) |

</div>

## Core Features

<table>
<tr>
<td width="50%">

### Smart Collection
- **Multi-platform**: Douyin / Bilibili / YouTube
- **One-click import**: paste link → auto video ID card
- **Bulk collection**: batch import from favorites
- **Cookie management**: scan QR to login

</td>
<td width="50%">

### AI Enhancement
- **Auto summary**: structured knowledge summaries
- **Smart keywords**: 5-15 search keywords auto-extracted
- **Category suggestions**: AI recommends folders
- **Multi-model**: DeepSeek / Kimi / Qwen / Ollama

</td>
</tr>
<tr>
<td width="50%">

### Smart Retrieval
- **Semantic search**: vector + keyword hybrid
- **Dual-library**: identity (all) + knowledge (curated)
- **Knowledge graph**: entity extraction + visualization
- **Full-text search**: filename/title/summary/body

</td>
<td width="50%">

### Knowledge Q&A
- **RAG-powered**: answers grounded in YOUR videos
- **Citation tracing**: clickable [n] references
- **Deep thinking**: LLM reasoning for complex questions
- **0-token mode**: zero-cost direct answers

</td>
</tr>
<tr>
<td width="50%">

### Knowledge Management
- **Document mirror**: auto Markdown per video
- **Category tree**: drag & drop / merge / disk sync
- **Study notes**: one-click learning notes / wiki pages
- **Wishlist**: track what you want to collect

</td>
<td width="50%">

### Local Deployment
- **One-click install**: Windows installer, ready to use
- **Local models**: local Embedding + ASR support
- **MCP integration**: expose to AI assistants (Claude Code)
- **Backup**: one-click export/import zip

</td>
</tr>
</table>

## Quick Start

### Option 1: Windows Installer (Recommended)

1. Download `Video-Knowledge-Base-Setup-v1.8.7.exe` from [Latest Release](../../releases/latest)
2. Double-click to install → click through (keep default path — data directory follows install location)
3. Launch from desktop → browser opens `http://127.0.0.1:5000`
4. Login with `admin` / `admin123`

> Detailed setup guide (Chinese): [docs/快速开始.md](docs/快速开始.md)

### Option 2: Run from Source

```bash
# 1. Clone
git clone https://github.com/your-username/video-knowledge-base.git
cd video-knowledge-base

# 2. Install dependencies (Windows)
install.bat

# 3. Start
start.bat
```

### Configure AI Model (Optional but Recommended)

Go to **Settings → Basic**, enter your LLM API info:

| Field | Example |
|---|---|
| Base URL | `https://api.deepseek.com/v1` |
| API Key | `sk-xxxxxxxxxxxxxxxx` |
| Model | `deepseek-chat` |

Works with any OpenAI-compatible API: DeepSeek / Kimi / Qwen / Ollama / Doubao etc.

> Full configuration guide (Chinese): [docs/配置指南.md](docs/配置指南.md)

## Tech Stack

```
Frontend:  Vue 3 + Element Plus + Pinia + ECharts
Backend:   Flask + SQLite + sqlite-vec + APScheduler
AI:        LLM APIs + LightRAG knowledge graph + Prompt engineering
Search:    sqlite-vec (semantic) + FTS5 (keyword) + hybrid RRF
Collection: f2 / yt-dlp (Douyin / Bilibili / YouTube)
```

## Documentation

| Doc | Description |
|---|---|
| [Quick Start](docs/快速开始.md) | Setup in 10 minutes |
| [Configuration Guide](docs/配置指南.md) | LLM / ASR / Embedding / Proxy config |
| [FAQ](docs/FAQ.md) | Common issues and solutions |
| [Changelog](docs/CHANGELOG.md) | Version history |

## Contributing

Issues and PRs welcome!

1. Fork the repo
2. Create feature branch (`git checkout -b feature/amazing`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push branch (`git push origin feature/amazing`)
5. Open Pull Request

**Dev guidelines**:
- Run `pytest backend/tests -q` before submitting (660 tests must pass)
- Frontend changes: `cd frontend && npm run build`
- See [AGENTS.md](AGENTS.md) for code conventions

## Privacy

- Outbound requests only to: your configured model APIs, platform web interfaces (your cookies, read-only), smart search web sources (toggleable)
- **No telemetry, no CDN, no data upload**
- Database / keys / exports all in project directory — delete folder to remove everything

## License

[MIT License](LICENSE)

Bundled models and dependencies: [LICENSE-NOTICE.md](LICENSE-NOTICE.md). Security reports: [SECURITY.md](SECURITY.md).

---

<div align="center">

**Star this repo if you find it useful!**

</div>
