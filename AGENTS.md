# AGENTS.md · 视频知识库（video-knowledge-base）· 二次开发指引

> 本文件随发行包分发（构建时落位为仓库根 `AGENTS.md`），面向**接手二次开发的 AI 助手与工程师**。
> 新手先读 3 份：本文件（规约与导航）→ [docs/使用与集成手册.md](docs/使用与集成手册.md)（产品全貌）→ [docs/开发文档.md](docs/开发文档.md)（架构与 API）。

## 项目速览

Windows 单机 Flask 3.1 + Vue3「视频收藏夹知识库」：抖音/B站/YouTube 采集 → 视频身份证 → RAG 问答 / 智能搜索 / 学习闭环 / 懒人助手（MCP 31 工具）。单用户（`user_id=1`），数据全在项目目录，双击 `install.bat` 安装、`start.bat` 启动。代码许可 [MIT](LICENSE)，内置模型与依赖声明见 [LICENSE-NOTICE.md](LICENSE-NOTICE.md)。

## 文档导航

| 文档 | 用途 |
|---|---|
| [README.md](README.md) | 项目门面（一句话定位+快速开始） |
| [docs/使用与集成手册.md](docs/使用与集成手册.md) | **唯一总入口**：功能/配置/MCP 31 工具/排障/给 AI 助手的即贴指令模板 |
| [docs/开发文档.md](docs/开发文档.md) | 架构/数据模型/关键算法/API 约定 |
| [docs/部署说明.md](docs/部署说明.md) | 环境要求/安装细节/常见问题 |
| [docs/项目说明.md](docs/项目说明.md) | 产品全景与技术决策（为什么这么做） |
| [docs/交接手册.md](docs/交接手册.md) | 交接清单：目录结构/核心链路/设置键表/已知坑 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 版本更新日志 |
| [CONTRIBUTING.md](CONTRIBUTING.md) / [SECURITY.md](SECURITY.md) | 贡献流程 / 漏洞私下报告 |

## 开发规约（硬性，违反即返工）

1. **每轮 0 bug 收轮**：pytest 全绿 + `backend/scripts/smoke_test.py` 冒烟 + 压测 + 功能实测全过才收轮。
2. **测试文档**：新用例入 `docs/全量测试步骤与用例.md`（T 编号表），跑 `backend/scripts/test_ledger.py` 重新生成 `docs/测试台账.md`（台账勿手改）。
3. 新 DB 列走 `migrate.run_light_migrations` 的 `_add_column_safe`（幂等）；新设置键同步加 `AppSetting.KEYS` 白名单；前端改动必须 `npm run build`（Flask 托管 dist）。
4. **路径常量动态读** `from app import config as cfg` 再取 `cfg.X`——禁止模块级 `from app.config import X`（conftest patch 不跟随，实测教训）。
5. 测试一律走 `backend/tests/conftest.py` 临时库，**绝不碰 `backend/data/`**（生产库含 Cookie 密文）；`data/secret.key` 绝不能删（删了已存密文全部不可解）。
6. **版本号不要硬编码进测试/代码**——从 `app.__version__` 动态读（bump 必炸，实测教训）。
7. **jieba 必须设 `dt.cache_file`** 到统一 cache/ 目录（否则写 C 盘默认位置）。
8. **收轮跑双门禁**：`backend/scripts/check_exceptions.py`（静默吞异常只拦新增）+ `backend/scripts/check_ruff.py`（ruff 只拦新增）；全角标点是中文规约故意的（RUF001-003 已排除，勿"修"）。
9. **f2 调用必须包限时**（实测挂死 200s）：f2 内部超时不可控——外层 daemon 线程+限时（参考 `api/videos.py::manual_import` 的 75s 模式）。
10. **模型幽灵字段=假成功**：给 SQLAlchemy 模型赋不存在的列不报错也不落库——`对象.字段=` 前对照 `models/` 列清单。
11. **SQL `notin_` 严禁混 None**：`NOT IN` 含 NULL 恒假（三值逻辑）——用 `isnot(None) + notin_([非空值])` 两段式。
12. **MCP 两令牌严格分离**：连接令牌只走 `POST /api/settings/mcp/gen-token`；严禁借用 `/mcp/issue-confirm`（同值会击穿危险工具两步确认）。
13. **静默吞门禁判定**：logger 须在 except handler body **首句**（包 if 内不认）；异常传出给外层也算静默，补 logger.debug。
14. **bat 文件必须 GBK 编码 + CRLF**：UTF-8 中文 bat 在 cmd 下解析错行；echo 块内禁用半角括号。
15. **f2 依赖必须 `--no-deps` 装**：f2 硬钉旧版 pydantic 与 lightrag/mcp 冲突，依赖已在 requirements.txt 按实测兼容版本显式声明。
16. **lightrag 并发竞态**：其限流器绑定首个事件循环——所有 `asyncio.run(rag.*)` 必须在 `knowledge_graph.py` 的 `_rag_lock`（RLock）内串行调用。

## 常用命令（仓库根 = video-knowledge-base/）

```bash
.venv/Scripts/python.exe backend/run.py --no-browser      # 启动（5000，占用顺延）
.venv/Scripts/python.exe -m pytest backend/tests -q       # 全量测试
.venv/Scripts/python.exe backend/scripts/smoke_test.py    # 冒烟（需服务运行中）
.venv/Scripts/python.exe backend/scripts/stress_test_v13.py  # 压测
cd frontend && npm run build                              # 前端构建（改 .vue 后必跑）
```

## 架构速记

- 19 蓝图（`backend/app/api/`）/ 51 services 业务层 / adapters 三平台（抖音走 DrissionPage 浏览器通道过风控 + 持久 profile 扫码登录）
- 视频下载策略三模式 `video_download_policy`：extract_only（默认）/ temp / keep（`services/video_store.py`）
- 字幕四层：平台字幕 → 云 ASR → 本地 ASR 保底（`services/asr.py`）→ 降级空；时间戳贯通 segment→chunk→QA source
- 双存储：身份证侧 `backend/data/`、视频侧 `backend/video/{platform}/`
- 学习闭环：study 四表 + 可信出题（quote 机械校验）+ FSRS 调度（py-fsrs，UTC）
- RAG：sqlite-vec + FTS5/jieba RRF + LightRAG 图谱（only_need_context，DC 片段映射本地 chunk）
- 安装器：`packaging/vkb_setup.iss`（升级覆盖询问/卸载三选/失败回滚）；`launcher.py --stats-json` 供安装器查库实数

## 合规与安全

- 仅用于采集**本人账号**的收藏数据，只读、不商用、不二次分发（见 README 合规声明）。
- 出站请求仅限：用户配置的模型 API、三平台网页接口（用户本人 Cookie，只读）、智能搜索联网源（可关）。无遥测、无 CDN。
- 漏洞请按 [SECURITY.md](SECURITY.md) 私下报告，勿公开提 issue。
