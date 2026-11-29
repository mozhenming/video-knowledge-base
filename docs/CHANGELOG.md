# 更新日志（CHANGELOG）

## v1.8.7 build9（2026-11-29 · 十六 BUG 统一修复 + 开源准备）

> 用户实测反馈 16 条 BUG 全部修复，两遍代码审阅+两遍全量回归（660 测试×2）+Playwright 人工点击（23 项×2）全绿。

### 修复（用户可感知）
1. **导出全线 401**（P0）：导出 Word/Excel/zip 全部可用——下载改为带登录态，新增会话有效期延长
2. **窗口偶发白屏**：启动时不再纯白闪屏，渲染就绪前显示页面底色
3. **知识库数据口径重构**：字幕/评论退出向量库，AI 摘要改为「主旨+分节要点」父子块——检索更准、引用更清晰
4. **双库搜索统一**：「只搜知识库 / 身份证+知识库」双档切换；看板模糊搜索覆盖未入库身份证；看板新增「入库状态/只看已收藏」筛选
5. **重建向量两档**：「仅知识库 / 身份证+知识库（全量）」单选，完成提示明细式
6. **设置页模块级保存**：每个设置区块独立保存按钮，全局保存弹确认框
7. **云 ASR 联动**：保存后引导取名另存配置；Embedding 新增云配置库（多套快速切换）
8. **GPU 开关重定义**：「Embedding 模型 GPU 加速（DirectML）」默认开启；转写恒 CPU
9. **Embedding 找料四档**：云优先/本地优先/仅云/仅本地，自动降级；维度切换弹重建确认
10. **0token 直出开关**：问答页新增开关，零 LLM 成本直出；气泡标注「0token 直出/LLM 回答」
11. **路径选择器**：产物路径每行「选择目录…」按钮，拒绝相对路径，保存回显实际路径
12. **懒人助手闭环**：采集后回答必报「已入库到项目名（视频 #id）」，概览新增助手动作记录
13. **MCP 工具同步**：search_videos 支持双库搜索 scope 参数；kb_stats 双口径

### 架构
- 清理 3 个废弃设置键（comments_in_search / subtitle_ingest_mode / embedding_eval_mode）
- 会话 Cookie 持久化（30 天），导出不再 401

## v1.8.7（2026-11-24 · 稳定性修复）

> 修复了 15 个用户反馈的问题，覆盖安装、采集、转写、检索全链路。

### 修复
1. **安装包 GPU 组件**：删除无效的 GPU 勾选项，GPU 加速（DirectML）已内置默认开启
2. **收藏夹采集**：修复安装版收藏夹采集链路不可用的问题
3. **无 LLM 降级**：未配置 AI 模型时搜索和问答不再报错，优雅降级为关键词搜索
4. **YouTube 下载**：修复源码运行时 YouTube 视频下载失败
5. **MCP 危险操作确认**：AI 助手的危险操作确认流程全链路修复（签发→确认→执行→拒绝重放）
6. **采集卡死**：单条视频转写增加 3 分钟超时保护，不再永久挂起
7. **采集结果透明**：批量采集部分失败时明确列出哪些成功、哪些失败及原因
8. **多模态降级**：AI 模型不支持识图时自动降级为纯文本分析
9. **意图识别**：「你好呀」等闲聊不再误判为知识问答
10. **Embedding 切换**：切换云端向量模型一步生效
11. **问答重试提示**：「答完即可重试」取代误导性的倒计时
12. **GPU 检测弹窗**：不再弹出蓝色命令行窗口（7 处同类问题一次修复）
16. **B-16 设置值清洗**：API Key 粘贴带换行/空白统一 strip（曾抛 urllib3 裸异常）；
17. **B-18 无字幕兜底默认开**（行为变化）：B站/YouTube 无字幕条目自动临时下载音频转写（曾 18 分钟课程 0 字）；
18. **B-20 重转写三来源**（新功能）：字幕优先/本地 ASR/云 ASR/自动四选（下拉）+B 站字幕通道+时间轴不丢；
19. **B-21 URL 形态统一**：条目 URL 走 video_url 优先+`_pN→?p=N` 转换（B 站分P重转写 404 根因，3 处同型全修）；
20. **B-22 toast 右溢出**：动画不再触碰 transform（EP 居中偏移曾被抹掉）；
21. **B-23 ASR 模板自定义**：下拉加「自定义」项+手填引导文案；
22. **B-24 单条入库进度**：分步提示+计时（曾只有转圈按钮）；
23. **B-25 任务卡死收割**：running 超 30 分钟无进度自动标失败（曾 95% 悬挂）；
24. **B-26 任务防堆叠**：同目标进行中任务拒绝新建（曾同夹堆 9+ 条）；
25. **B-27 事后入知识库补建图**：手动「+入知识库」路径曾漏建图（图谱 0 实体根因）；
26. **B-28 设置保存刷新徽标**：「当前生效」保存后即时更新（曾需切页）；
27. **逃逸分析沉淀**：全战役 12 组逃逸四层归因→deep-test 三对账判定规范+escape_lint 机器门禁+REG-13~17。
> 附：供应商矩阵实测 LLM×3（mimo/qwen3.8-flash/deepseek-v4.1-flash）·Emb×3（harrier/bge-m3/qwen3.7）·ASR×3（sensevoice/硅基/paraformer-realtime-v2）全通；pytest 632 全绿。

> **2026-11-25 追加（用户实测报障 + 两轮代码审核 + 打包治本轮，commit 14a54d2 / f933c6a）**：
28. **B-20 交互三重根治**（用户实测「策略切换点击没反应」）：①trigger=click（原 hover 弹层闪现即逝）；②loading 走 button-props（el-dropdown 根本没有 loading prop——30~60 秒长任务全程静默，audit 实锤用户连点 3 次）；③菜单切换按钮文字随动+起点 toast+防重入+完成后详情就地刷新（drawer 不再关闭）；
29. **B-17 UI 闭环**：openDetail 补 merge `subtitle_text`/`desc_text`——详情接口已返全文（full_text=True）但前端一直显示列表 500 字截断版（接口修了 UI 没接）；
30. **B-32 报错中文化**：登录态类错误转中文引导（「设置→平台登录态更新」）+ 4 处裸 `{exc}` 截断——英文 ERROR 直出清零；长 toast 换行完整显示（T114.5 单行硬截断修复）；
31. **B-33 分类口径**：卡片「待确认分类/待分类」与 only_pending 筛选同口径（曾满屏标待确认、勾选筛选却 0 条）；
32. **审核二轮加固**：punctuate 校验容差带宽 0.9~1.1 上限（prompt 回显注入防线——仅查下限可被绕过）；force=cloud 双层拦截（云未启用中文报错，绝不静默回落本地链）；singleTimer 卸载清理；函数内 import 路径机器验证；
33. **打包链根治**：bat 改显式 spec 模式——根治命令行 --noconfirm 重新生成 vkb.spec 抹掉 15 项 hiddenimports + yt-dlp binaries 的回归（archive 实锤缺 f2/DrissionPage/lightrag/yt_dlp，残缺 exe 曾装进安装区）；bat LF→CRLF（血泪#1 复发）；lightrag.api filter（构建期 parse_args 吃 argv 炸点）；docs/CHANGELOG 复制步补齐（此前从不复制、靠暂存残留滚——清理暂存即断链）；
34. **打包治本**：onefile→onedir——启动 6~8s→2s、启动零解压（TEMP 曾堆 19 份 ×653MB=12.4GB _MEI 泄漏）；bat 新增 [0/4] 构建前清 _MEI；
35. **应用图标修复**（用户发现「大肥鱼图标不见了」）：根 vkb.spec 补 `icon=brand/app-icon.ico`——bat 主线打包从未配 icon，桌面快捷方式继承 exe 图标变默认白纸（vkb_release.spec:94 一直有、主线没接）；
36. **磁盘清理**：三盘释放约 31.8GB（_MEI 12.7G / 旧安装包 4.5G / 旧 zip 4.6G / AdsPower 1.8G / 回收站 0.6G…），manifest 留底 `caches/cleanup-logs/2026-11-25-manifest.txt`；发行区 1.8.6.zip 从 git 历史重建（463MB）+ 1.8.7 exe 落位；
37. **安装路径分家事故修复**（图标排查中连带发现）：GetDefaultDir 路径字面量混入 VT 控制字符（0x0B 吞掉 `\v`——`安装路径\video-knowledge-base` 变 `安装路径<VT>ideo-...`）→ DirExists 永远为假 → 升级卸载后装进错误新目录「安装路径\视频知识库」，程序与 197 条数据分家；修正后重装回原数据目录（数据零丢失），exe 图标 SHA 与 app-icon.ico 逐字节一致。

38. **图二根治·DrissionPage 误报**：「组件未安装」实为 lxml.etree 的 .pyd C 扩展没进 exe（collect_all binaries 口径缺失）→ ImportError 被误报；collect_all(lxml) 收全+报错文案改带真实缺失模块（安装版/源码环境区分引导）；
39. **图三根治·SSL 证书**：certifi cacert.pem 没进包 → [SSL: CERTIFICATE_VERIFY_FAILED]；collect_data_files(certifi) 收进 _internal，test-llm 复验 ok:true「pong」；顺带补 PySocks（socks5 代理依赖）；
40. **问答页三栏独立滚动**（用户报障）：el-col 默认 height:auto 被 stretch 撑破固定高 → 全局滚动条推着三栏跑；锁 el-col=100% 后 bodyScroll=false，会话历史/对话记录/待补清单各自滚动条独立。
41. **安装路径选择页找回**（用户报障「安装引导没有选择安装路径」）：iss 从未声明 DisableDirPage，Inno 默认 auto=检测到本机已装同 AppId 就跳过「选择目标位置」页——首装用户可见故一直没暴露，升级/重装用户全程无法改路径（也与 37 的装错目录事故同族）；显式 `DisableDirPage=no` 强制每趟都显示，默认值仍走 GetDefaultDir 固化逻辑（不动 B-09 规避 /DIR 中文编码坑的初衷）；新包实测路径页+浏览按钮正常出现。
42. **改路径拦截提示**（41 的连带闸门，用户拍板「只做拦截提示」）：改了安装路径后HasExistingLibrary() 判「全新安装」→ 升级沿用页整页跳过、旧库原地不动、新位置开空库（数据不丢但用户以为丢了）；路径页点下一步时比对注册表旧安装位置（App Path），不一致且旧库存在→弹提示告知「旧库不跟过去」+ 手动拷贝清单，可取消返回改回原路径；静默安装跳过；实测三场景（改路径弹/取消返回/原路径不弹）全过。
43. **20261126 三修（deepseek 诊断书四步第 2 步）**：①BUG-001 打包漏 f2 数据文件——collect_submodules 只收 py 模块，7 个数据文件（conf/*.yaml×4、webcast_signature.js、languages/*.mo×2）零收录 → cookie 校验/采集全炸「配置文件不存在 conf.yaml」（B-03 同族回归）；spec 补 collect_data_files(f2)，实测 7/7 进包、校验走通真实网络；exe_audit 数据文件清单同步补 f2 两项防再犯。②BUG-003 无单实例锁——双击两次=两进程两窗口两套定时任务同库并发（采集发两遍风控风险）+ port 文件互踩；launcher 加 CreateMutex 互斥（拦截点在 _start_flask 之前，卸载器 --stats-json 绕锁），第二实例弹「已在运行（端口X）」拉前台后退出，实测无第二端口/port 不覆盖。③BUG-002 向导数据路径文案写死 backend/data（安装形态失真）——改接口取真实 data_dir 动态显示。
## v1.8.6-lifecycle（2026-11-20 · 安装器生命周期拓展计划轮）

- **两大安装器功能开发**：①升级覆盖询问——检测到已有库弹总勾选（默认不勾=沿用，VS Code 惯例）；勾选=先问「要不要先备份」（用户自选）再整套换出厂内容；覆盖边界=库全部（data/key/embedding/video/exports）；旧库先移动 backup 再安装，失败自动回滚不毁旧库；②卸载三选——保留数据卸载（留「你的数据在这里.txt」引导）/全部删除（二次确认+实数影响面）/取消卸载；自动化参数 /OVERWRITE /BACKUP /KEEPDATA /PURGEALL
- **实数影响面**：launcher 新增 `--stats-json`（查库统计 videos/pages 写 JSON，纯 ASCII 转义供 Inno 无歧义解码；顺带自报 data_root 中文路径）——全删确认「N 条视频、M 篇知识页」数字不写死
- **全流程实测 15/15 全绿**：矩阵 A（1.8.4 基线+全功能高强度含真实采集 4 条）/C（升级覆盖三子路径）/D（卸载三选四格）/E（沿用旧库可行——QA 命中+key/embedding 恢复）+边缘场景①~⑤（程序占用升级/schema 迁移/备份防误删/覆盖失败回滚/卸载引导）
- **实测逮住 3 缺陷当场修复并回归**：Inno 内置确认「完全移除」与保留数据语义打架→消歧文案；程序运行中静默升级 exit 5→PrepareToInstall 主动终止进程（边缘①）；覆盖失败回滚留空备份壳→StagingDir 提前赋值（边缘④ P3）
- **遗留 P3×2（记录不阻塞）**：双开卸载器 unins000.dat 锁冲突弹含混错误；tiktoken o200k_base 缺失致图谱降级（RRF 兜底）
- 报告：docs/测试报告-安装器生命周期-20261120.md（含卸载/覆盖文案定稿）

## v1.8.6-audit（2026-11-20 · 全量前后端代码审核轮）

- **三视角并行全量扫描（前端逻辑/后端数据/前后端耦合），17 项真 bug 全修**：
  - **P1×5**：FoldersView allowDrop 参数错位（EP 3 参 vs 声明 4 参→拖拽完全不可用）/ ProjectDetailView hash 路由 replaceState 破坏 URL+重复定位 / collector.py 断点续采 ai_level 被 cursor 重建冲掉 / StudyView video_title 幽灵字段 / QAView reasoning 幽灵字段（深度思考折叠块死链）
  - **P2×11**：useCountUp rAF 竞态+卸载不取消 / openDetail 切换不重置异步回填 / ComplianceDialog 同意状态不重置 / setKnowledgeState+acceptSuggest 无 catch / ProjectsView create 防重入 / DashboardView loadTasks 序号守卫 / folder_service parent 校验（软删/异树/跨树）/ docs.py FTS 写入+清理缺失 / search_pipeline folder_id 校验 / SearchView is_demo 幽灵字段 / QA 错误码走错层
  - **P3×1**：死样式清理（.plat-item/.lr-diff）
  - **确认健康**：SQL 注入零 / LIKE 转义一致 / notin_ 陷阱已修 / 幽灵字段（除上述）零 / 并发锁齐全 / v-html XSS 转义正确 / 定时器清理配对 / loading 复位完整

## v1.8.6（2026-11-20 · 全链路真实测试+七项挂账+六真 bug 修复+封包轮）

- **七项 UI 一致性挂账全修（阶段2）**：①字号全站收敛——`--vkb-fs-num` 28→38 对齐概览统计卡实值，14 处散值收敛（11→12/13.5→13/16,17→15/21→18），4 处备案特例（kbd 11/热力图例 10/doc h1 22/err-code 72 注释背书）；②进度条统一——el-progress 5 处 stroke 统一 8px + .health-track 10→8px 同高；③空态规范——新建 EmptyArt 自绘插画组件（文件夹+播放键几何线条），推广 5 文件 7 空态点；④输入框宽度阶梯——tokens 新增 `--vkb-w-input-*` 六档（120/160/200/240/280/320），22 处散值映射收敛；⑤响应式 span——7 文件 20 处 el-col 加 `:xs/:sm/:md` 断点，窄屏 2×2 实测生效；⑥QA 三栏高度——统一 100vh-124px 基准 + `:deep` flex 链修复 chat-scroll 撑破卡实锤 bug + 会话列表独立滚；⑦SearchView 结果持久化——sessionStorage 快照（含澄清中间态，TTL 30 分钟），切页结果不再丢
- **真实采集监控对账（阶段3）**：真实采集 5 条视频（抖音 2 + B站 3），逐项核对统计卡数字递增/项目列表新卡/四桶口径迁移/DB 字段/文案拉取/进度真实性——全对上；结果落 `docs/对账清单-v1.8.6.md`（可复用资产）
- **ASR/LLM 评测矩阵（阶段3c）**：绑 mimo（pong 1.9s vs GLM 31s 提速 16 倍）；LLM 十用例全过 ≥20261115 基线（问答检索/诚实性/防误召回/懒人助手/学习备课出题判分/智能搜索/联网增强）；ASR 3 条真实转写（Claude KYC/Python 课程/恐怖短片，语义准确率 ≥95%）；Embedding 召回 3/3
- **六真 bug 全修（阶段5 对账/评测实锤）**：①**B站转写下载链四连修**——worst 转写档改音轨优先 `ba/b`（旧 `height<=240` 无匹配落纯视频流「无音轨」）+ fallback `-f best` 改 `bv*+ba/b`（DASH 分离流无单一合成文件）+ 产物定位按 stem 前缀匹配（旧只认 .mp4，.m4a 被误判失败）+ 错误提取过滤 Deprecated/警告行；②**懒人助手工具白名单嵌套 bug**——`_dispatch` 二次校验取顶层 `s.get("name")`（实际嵌套在 `function.name`）→ 白名单恒 `{None}` → 所有工具 100% 拒绝；③**mimo 占位回填污染**——思考模型 tools 模式 content 空结论在 reasoning_content，500 字截断回填在多轮循环反复拼接（实测 11 次重复）→ 中间轮跳过回填 + 最终轮取 reasoning 全文 + 连续占位行压缩；④**smoke 未收录诚实性**——`related_ids` 空数组（模型判不相关）被当成「字段缺失」回落保留全部（火星火箭→Claude 封禁误召回）→ 语义区分显式空列表 vs null/缺失；⑤**venv 缺装 soundfile**（requirements 已声明，环境漂移补装）；⑥审核发现——glob `[01]` 字符类通配、`_collapse_repeated_lines` 误删代码块重复行、FoldersView 同级排序乐观更新劈叉、SearchView 三函数防重入
- **两轮双视角代码审核（阶段6）**：逻辑/竞态/泄漏视角 + 耦合/幽灵字段/scoped 视角——1 P1 + 4 P2 全修，复核零残留
- **回归全绿**：pytest 629/629 + smoke 59/59 + stress 19/19 + 13 页浏览器遍历 0 JS 错误 + verify:tokens 33 变量 + build 绿

## v1.8.5（2026-11-19 · 前端 UI 全量治理轮）

- **前端 UI 全量治理（frontend-governance 四阶段流程 + 样张库可视化决策 + 用户回执 9 项拍板落地）**：①登录页 A 案「光晕浅色」重设计（双色浅渐变+品牌色顶部光晕+登录卡放大 1/4+鲸鱼娘吃饭版品牌位+320ms 一次性入场，登录/免密/密保/锁定逻辑逐字未动）；②概览统计卡改「图标块+数字」（Lucide 图标块+tabular-nums 大数）；③**Cookie 状态卡中文大字**（后端枚举 valid 直渲染→statusText 映射「已登录」，回执 12A=C）；④状态枚举全站中文映射（新建 utils/statusText.ts 唯一权威表：valid/invalid/risk/included 等 9 枚举，Dashboard/Docs/Projects 引用；浏览器实测抓出并修复 import 与本地同名函数遮蔽 bug——Cookie 卡曾回退直渲染英文）；⑤侧边导航分「浏览/知识/工具」3 组（组标题对比色加强）+设置沉底+鲸鱼娘吃饭版 28px 侧栏 logo；⑥**Cookie 过期横幅裁切根治**（浏览器实测实锤真因：alert 在 el-container 纵向 flex 中被 flex-shrink 压到 32px 而内容 60px 居中裁切→flex-shrink:0 恢复自适应 76px，文字+「去设置重新获取」按钮完整）；⑦文档搜索框加宽自适应+短 placeholder（说明归标题问号）；⑧设置页 label 列 170px 全 tab 统一（根治 130/160/230 混用参差）、最长 inline 说明收进问号（渐进披露：≤20 字留行）、云 ASR 测试消息结构化解耦（原 startsWith('✅') emoji 耦合逻辑，bug 级依赖解除）
- **emoji 全仓清理 + AppIcon 图标体系建立**：60+ 处违规 emoji（按钮前缀/状态符号/平台标识/树节点/帮助页/注释标记）→ Lucide 图标（@lucide/vue 1.75，AppIcon 组件+icons/index.ts 集中登记表，写错名编译期报错）或纯文字标记（纯文本弹窗「[成功]/[失败]」、AI 内容层警告转义）；平台标识改「抖/B/Y」文字徽标；check_emoji exit 0 全绿
- **设计令牌体系落地**：新建 styles/tokens.css（全站唯一变量源，三级明度修正——旧值页面底比区块底亮、层级糊成一片，样张库 01A 修正采纳）+ ep-override.css（EP 全局覆盖集中管理+CSS 变量桥接）+ main.ts 样式链（EP→tokens→override→hotfix）；全仓 155 处硬编码色值批量迁移 tokens（check_css 仅余 2 处 EP 内联宽度压制的合法豁免，文档声明场景）
- **鲸鱼娘品牌资产入库落地**（用户提供的 AI 生成角色，DESIGN.md §19）：应用图标（头肩+圆角底，ico 七档 16~256）→ exe/桌面快捷方式/任务栏/卸载条目/favicon；吃饭版瓦片→侧栏 28px；插画→登录页/空态备用；launcher 托盘图标从 PIL 占位方块换品牌图（frozen/dev 双路径+占位回退）；PyInstaller spec EXE icon= + Inno SetupIconFile 落地
- 其余：DocsView 文档树 emoji→AppIcon；QAView 引用/操作按钮/AgentView 工具链/StudyView 复习判定/FoldersView 文件类型图标（fileIcon 函数改返回 Lucide 名）/HelpView 步骤图标全量替换；MainLayout 死 localStorage('vkb_logged') 残留清理
- **深度审核轮（20261119 · 交付后全量复审，5 处实锤全修）**：①**概览 500 根因链**（用户切模式报错实锤）：1.8.4 P1 修复的审计脱敏子串匹配把「tokens」计数键误伤成 '***' 落库 → stats_service.overview 的 int('***') 炸 → 任何页面刷新概览统计全空——双保险修复（audit._sanitize 加计数键排除表 _SENSITIVE_EXCLUDE：tokens/_tokens 后缀不脱敏；overview 改 isdigit 闸门防御存量脏数据按 0 计）+ 2 回归钉；②StatsView「Cookie 状态」与 DocsView「kb_status tag」英文直渲染漏网 → 统一接入 statusText（全站枚举映射收口复查：grep 穷尽 views/ 无残留）；③HelpView「MessageCircle」图标未登记（渲染空）→ 补登记并运行时校验登记表 47 图标全部存在；④DashboardView 死注释块（引用已删函数的 D8 旧横条注释）删除；⑤GraphView echarts JS 配置被色值批量迁移误写 CSS var（canvas 不认）→ 运行时 cssVar 解析修复
- 回归：npm build 绿 + pytest 后端全量两遍（624；第二遍含 2 新回归钉共 626）+ smoke/stress 复跑 + dev 浏览器逐页实测（登录页/概览/设置 5 tab/文档页/问答/助手/帮助/文件夹/搜索/状态/项目 11 页零 JS 错误）+ 三件套（check_emoji 全绿/verify_tokens 26 变量全绿/check_css 仅余 2 处文档声明豁免）+ 安装区首启动/联动实测

## v1.8.4（2026-11-18）

- **懒人助手三档权限模式（用户拍板：对齐 agent 编程工具交互）**：设置页「懒人助手权限」strict=改动就问 / standard=高风险才问（默认）/ auto=完全放行——三档区别明示；**人工放行机制**：写/危险操作挂待确认（request_id+清单）→ 前端确认框按钮放行 → REST /api/agent/confirm 一次性执行——**确认令牌永不进 LLM 上下文**（提示注入无从自取）；auto 档危险操作附「已自动执行」明示+审计全记；MCP 远端通道维持开关+令牌（信任边界=连接令牌）不变
- **GPU/CUDA 文案讲透（用户拍板组合拳）**：安装器 gpu 组件描述改「已内置无需勾选」（bundle 自带 DirectML，矩阵实测 A/C 行为一致=组件脱钩）+ 设置页 GPU 开关说明补齐显卡/引擎支持面（DirectML 全显卡加速 ONNX 系约 2.7 倍；faster-whisper 仅 CPU/云 ASR，CUDA 依赖重不随包）+ whisper 引擎旁明示
- **P2 体验小修**：导出 toast 注明 exports 留档（消除「双重保存」困惑，报告建议15 收尾）；侧边栏高亮跨页错位修复（el-menu :key 强刷）；Element Plus placeholder 热区修复（hotfix.css，报告#21）——口径命名 #26/#29/#31/#32、演示会话过滤 #17、旧任务 ID 兜底 O4 经核对历史修复均在位（核销不重复施工）
- **构建链重构（用户拍板路线 2）**：packaging/build_installer.ps1 取代 bat（PowerShell 逐步可验证/错误即止/UTF-8 BOM——顺带根治 bat 的 cmd 解析碎裂与 PS 无 BOM 中文双坑）；iss 三件：静默安装弹窗守卫（WizardSilent）+ RunOnceId + WizardIsComponentSelected 弃用 API 修复
- **测试基建发现**：TESTING 模式 FlaskClient preserve_context 致登录态泄漏到后续所有测试客户端请求（g._login_user 缓存；生产 WSGI 每请求独立 context 无此问题）——未登录鉴权面测试须用全新未登录 app 验证（探针实锤口径入 test_v184_permissions）
- 测试：test_v184_permissions 12 钉（三档矩阵/一次性放行/过期/幂等/脱敏/REST 闭环）+ 5 个旧用例契约更新（token→request_id）；pytest 600×2 连续全绿 + smoke 52/52 + stress 19/19 + 双门禁绿 + PowerShell 构建链实跑出包（Setup-v1.8.4.exe）
- **修波（全链路验收发现→当日闭环）**：①安装器打包 docs/CHANGELOG.md（bug#1：版本声明弹窗在安装形态读真源，根治「弹窗退回内置简表停在 v1.6.1」）；②**演示虚拟文档层**（bug#2：docs.py 从 DB 合成演示文档——演示安装文档页开箱可读、可搜、可渲染；「演示不写磁盘」红线不动、历史 bug#14 演示目录壳泄漏不复燃；磁盘同名优先、junk/软删排除、虚拟路径只读 403、MCP 同口径）；③413 文案引用 config.MAX_CONTENT_LENGTH（单点联动防漂移）；④版本弹窗只认 vX.Y.Z 且降序（「评测轮」等杂项不再混排）；⑤构建链 make_demo_snapshot.py 自动播种演示快照（卫生校验：全演示行+仅 admin+只收 vkb.db）；⑥卸载链修（复装验证中新发现）：demo 库曾被卸载器当安装文件删除——onlyifdoesntexist（重装不覆盖已有库）+uninsneveruninstall（卸载保留）修复并复验。修波回归：test_docs_demo_layer 10 钉 + pytest 610×2 全绿 + smoke/stress 全绿 + 安装形态全链路（弹窗真源/虚拟文档 31 篇/零落盘/严格档浏览器「弹卡→取消→确认执行」完整流）验证通过
- **全量代码审核修复轮（20261119 · 四路并行审计+六波修复+全量测试两遍+浏览器实测）**：**P0×1 + P1×5 + P2×14 + P3×25 全修**。①P0：agent 派发 `globals().get` 任意调用——提示注入可自调 confirm_request 自我放行危险操作（人工放行被击穿）→ 封闭白名单双闸根治；②P1：auto 档审计落明文密码/steps 密码入库回显（统一脱敏）、入图 worker 从未启动（增量入图整链静默断）、单条采集时间轴恒丢（punctuate 降型丢 segments）、采集分类名路径穿越（folder 消毒）；③P2：JSON 假成功/batch 归属校验/备份重建三闸/评论 LLM 契约恒失效/问答误杀 N27 降级/命中率恒 100%/搜索演示泄漏/死开关/迁移死条件/回收站计数/下载错文件/登出守卫 15 秒缓存洞/N+1 截断/QA 回放丢卡片——逐项修复并配 11 个回归钉；④构建链：正式打包 spec 单一事实源（hidden-import 与冒烟同源，lightrag 子进程 argv 污染坑实录）+快照卫生扩断言；⑤前端死代码清扫（12 死函数+死状态+死写）+launcher 关窗崩溃修（pywebview 无 dialogs API）；⑥测试基建：conftest dispose 假修复真修（暴露并根治 2 个顺序依赖测试）+smoke/stress 恒真假断言改真断言。回归：**pytest 621×2 全绿 + smoke 全绿 + stress 19/19 + ruff 零新增 + 浏览器 10 页零错/菜单 4/4/登出即失权/演示文档渲染** 全部实证
- **P3 清尾批（20261119 · 挂账全收口）**：①MCP issue_confirm_token **用户拍板维持现状**（连接令牌=信任边界）——签发补审计留痕+llms.txt 信任声明；②health_check 演示过滤；③下架态 radio 钳位；④整夹采集进度文案（游标误导/触顶≠完成）；⑤ElMessageBox/请求失败 catch 批量加固 36 站点（safePrompt/safeConfirm 封装，取消即抛错根治）；⑥is_demo 三值口径全仓收口（`isnot(True)` NULL 安全+knowledge_health/folder_checkup 补滤）；⑦并发收口（共享有界线程池 bg.submit×5 调用点+whisper 双检锁+learner_state/asr_installer 读写锁）；⑧SettingsView 2580 行按 tab 组件化拆分（壳 56 行+5 组件+composable，模板逐字/标识符零缺失/浏览器 5/5 tab 回填实测）+pinia 闲置依赖摘除+存量 K4 锚点跳转修复（useRoute 从未实例化）。回归 +3 钉（签发审计/三值 NULL/线程池）+静态钉双布局改造 11/11；终版电池 pytest 624×2+smoke+stress 19/19 全绿

## v1.8.3（2026-11-18）

- **全新安装语义检索三层断链根修（P1）**：①向量建表维度跟随本地模型实际输出（此前只跟 emb_dims 默认 1536，内置 640 维模型的种子向量 21 条全写败）；②need_rebuild_info 空表+维度不一致不再短路——G2 自动配置后自动触发重建迁移 1536→640（实测日志实锤）；③种子汇总如实报告向量写入失败（此前恒称「哈希占位向量已就位」假成功）
- **版本声明弹窗 changelog 路径根修（P2）**：docs 检索 PROJECT_ROOT 优先、BASE_DIR 兜底——此前只读 backend/docs（不存在），发行安装永远走内置简表（缺 v1.6.2~v1.8.2 全部条目），历史 #27 反复复发的真根因
- **安全收口（P1×2/P2×7）**：inbox 限频提前到 token 校验之前（失败路径计数防恶意页面爆破）；agent 危险动作纳入 mcp_dangerous_enabled 开关管制（对齐设置页「agent 不可绕过」承诺）；get_all 令牌类键脱敏（mcp_token/inbox_token/confirm_token 不回明文）；备份上传 2GB 上限+解压累计 8GB 配额；抖音短链 302 落点域白名单（对齐 b23.tv 纵深）；无水印下载流式 2GB 上限；agent/MCP 危险操作补审计日志；单条重建向量端点 GET→POST；免密开启时登出带明确提示（后端标志+前端 toast）
- **wikilink 双链复活（P2）**：后端白名单放行 a 标签 class/data-title（sanitize 属性 quote 转义防线不变）+前端 DocsView 事件委托跳转+preventDefault（防 href="#" 触发 hash 路由跳飞——复审实测抓到后即修）
- **前端加固**：Embedding 互斥徽标 disable-transitions 防幽灵节点同屏矛盾；知识图谱空库空态提示；全站 window.open/a target 补 noopener；SearchView 引号转义补齐；死依赖清理（pixi.js×2/@lucide.vue）与死文档（DESIGN.md/assets/pet README）删除
- 测试：回归钉子 +13（test_v183_fixes：空表维度判定/changelog 路径/限频顺序/开关管制/令牌脱敏/GET 拒绝/登出标志/双链白名单/短链落点）+3 个旧用例契约更新；pytest 587×2 全绿+smoke 59/59+stress 19/19+双门禁基线重建全绿

> 版本徽标弹窗数据源之一（`/stats/version` 优先解析本文件）。发版时在顶部追加新小节：`## vX.Y.Z（YYYY-MM-DD）` + `- 条目`。

## v1.8.0（2026-11-15）

- **三档链路审计修复（5 项实锤）**：①重转写链把 excluded 静默改写 included——收口为「重转写只管文案」，excluded 只回填文案+AI 总结不建向量不改状态，note 提示「可在知识库状态加入」；②文案覆盖链 excluded 条目静默建向量——调度入口按 kb_status 分流+残留向量清理；③重采 enriched 档对旧条目静默无效——existing 分支补排 pending；④B站/YouTube 批量导入 enriched/full 档 pending 无消费者——AI 增强调度统一收敛到 _upsert_many（后台线程）；⑤新增 _purge_vectors 公共清向量函数（set_kb_status/覆盖链共用）。全部探针/代码级实锤后修复
- **三合一结构化 AI 总结（建议 3+审计①）**：video_enrich v5——一次调用产出「主旨+带时间轴分章要点+核心结论+金句+适用人群」，替代旧摘要/解析/大纲三件；输入补喂字幕/ASR 全文（审计①字幕死代码修复）+热门评论辅助信号；详情页「生成解析/生成章节大纲」按钮退役（历史数据保留展示）
- **字幕入库策略（建议 3）**：新开关 subtitle_ingest_mode（smooth 默认/raw 离线回退）——smooth 按大块 LLM 理顺书面化（保留时间轴块首尾，信息丢失 40% 防线），未配 LLM 自动回退原文；知识页 md 治理（AI 摘要提主体）
- **AI 会话切页丢回答修复（条 1）**：QA 页对齐懒人助手 restoreSession 模式——sessionId 持久化+切页回来自动恢复上次会话+「+ 新对话」按钮；实测修正：0s 切走偶发不落库为 LLM 偶发失败（非切页因果，二次复测落库完整）
- **抖音单条采集处理级别（条 2）**：分享文本卡补三档 radio（此前硬编码 basic 无 UI）
- **「ASR 语音转写」文案改名（条 4）**：全站 7 处「本地转写」去歧义+过时 HelpDot（「不联网不花钱」在云优先档语义错误）修正
- **GPU 加速（建议 1）**：显卡检测（型号/显存/虚拟卡过滤）+设置开关（前置=显存≥2GB）+三引擎接线（Embedding 走 DirectML 全显卡/whisper CUDA/ SenseVoice CUDA 回退 CPU）+/settings/gpu/status 端点+安装器「GPU 加速支持」组件——本机实测 RTX 3050 Laptop 4095MB ready
- **Prompt 补强**：qa_answer.md 补「检索命中≠全库清单」约束（与 expand 对齐）
- **测试钉子 +7**（test_v180_chain：重转写语义/覆盖链/补排/调度接线/purge）；excluded 泄漏回归钉住

## 评测轮（2026-11-16 · 不动版本号 · 组件评测与调优）

- **召回评测体系落地（图 1/图 2 方法论）**：对照表 40 知识点×7 类场景+eval_recall.py 三通道评测——混合通道 Top3 92.5%/Top5 95% 达标；阈值扫描定案 **recall_vec_threshold=0.9**（混合通道双 97.5% 超基线）落地设置键
- **身份证物理分库（N16）**：IdentityChunk+identity_vec/fts 独立表（素材=标题/文案/关键词/AI 总结，不含字幕评论）+4 处接线+智能搜索身份证源向量双通道——142 全库索引成功
- **召回二次确认双层（N27）**：阈值预过滤+LLM 相关性确认（qa_hit_filter）；修复误杀全部候选（举证责任反转+keep 空降级保留）——F1 验证 cited=2 恢复
- **三模式字幕对照（N17）**：no_sub/raw_sub/all 三档并列——维持 all 默认（时间轴引用保留），no_sub 列省库选项
- **LLM 组件横测 15/16**：N25 思考型模型 JSON 契约三层修复（json 不回填/reasoning 提取/max_tokens 8192）；N28 云 ASR 模型名 XingChenAI→XingChenAGI 修正（一字之差致云 ASR 全断）
- **RAG 反知识混入硬约束（C4）**：qa_answer.md——fact 3.64→3.77、fails 5→4；上限受模型制约（换 LLM 复测建议）
- **助手最短路径（E3）**：8 目标评测（重复调用 5/8 场景+G5 超预算）→实测最短路径写入 SYSTEM_DOC
- **学习老师补强（F3）**：扮演学生 2×4 轮评测（socratic 2/guidance 低）→study_teacher.md 补「每轮结尾必须提问收尾」+「材料外常识细节标【材料外补充】」
- **评论观点摘要前端补入口（N24）**：详情抽屉评论区「AI 观点摘要」按钮（孤儿端点+签名 bug 双断修复）
- **评测基建**：6 个 eval_*.py 脚本+评测报告 docs/组件评测与调优报告-20261116.md+T105 用例 14 条入册

## v1.8.1（2026-11-16）

> 全量修复轮：bug 清单一至十一批全收口（条 1-9+N1-N40+O1-O6）+三轮代码审核（发现即修）+UI 排布重设计+评测调优复验。pytest 全量 566×多轮全绿+压测 19/19+smoke 59/59+黑盒多轮。

- **N1 GPU 开关零响应（P1）**：根因实锤——script 区 ref 不自动解包，`gpuState.ready` 恒 undefined→开启点击静默 return+强制回弹；修为 `gpuState.value.ready`+失败报错+成功后 loadGpu 回显生效状态。黑盒复测：点击→toast「GPU 加速已开启」+状态翻转 ✓
- **N2/条9 云 ASR 隐私告知死锁（P1）**：confirmCloudPrivacy 公共化——保存云配置自动弹隐私确认框（确认→保存/取消→不保存），切档复用同框，文案去 privacy_ack 参数名，ack 会话内记住。黑盒复测：弹框→确认→toast 保存成功 ✓
- **条1 知识图谱独立页（P2）**：GraphView.vue ECharts 力导向（节点大小=关联度/连线=权重/拖拽缩放/点击高亮相邻）+侧边导航入口+状态页卡片跳转按钮+Top N 切换
- **N4 图谱关联边 0 条（P2）**：根因实锤——`graph.edges` 默认迭代只产出 (u,v) 二元组，三变量解包 ValueError 被 except 吞掉（nodes 已填充=「实体有、关联 0」假象）；改 `edges(data=True)`——复测 80 实体/128 关联（体检口径 221/286 对齐）✓
- **条4+8 ASR 当前应用双显（P1）**：local_model/cloud_model 双字段+双 tag 分色按 chain 标先后——「本地：faster-whisper-tiny（先用）｜云：XingChenAGI（后备）」✓
- **条5 云 ASR 配置库快切（P2）**：asr_cloud_profiles JSON（api_key Fernet 密文）+另存为/设为生效/删除三操作+配置行内嵌测试连接
- **条6 ASR 测试连接（P2）**：POST /settings/asr/test-cloud（1 秒正弦 wav 真转写）+test-local（就绪检查零费用）+前端按钮——复测「✅ 本地模型就绪」✓
- **条7/条3 文案**：「初始自带默认本地模型(SenseVoice)」标签+换引擎联动说明；阿里云 dashscope 专用协议明示行（URL 框不再静默消失）
- **N3 未分类口径统一（P2）**：实体同名「未分类」文件夹标注 warning（防误当未归类口径）+SYSTEM_DOC 输出口径约束（数字以 total/unclassified 为准+禁透工具原始 JSON）——复测新回答不再用 id=21 口径/不再透 JSON ✓
- **N5/N6/N7/N8+N12/N9/N10/N11/N19/N22/N23**：kg 说明 <SEP> 清洗；分类页 md 节点跳转文档页定位打开（?doc= 参数）✓；跳过澄清面板收起+「正在多方向搜索」占位 ✓；1280 布局四处（radio 不换行/操作列 fixed 右悬浮 ✓/项目卡按钮 nowrap ✓/源面板 checkbox 缩进对齐 ✓）；「生成大纲」改名「生成结构化总结」✓；引用角标点击跳原视频+tooltip ✓（此前零响应）；口令失败提示去「???」✓；chat_json 重试审计标记；检索档位 lite 标签明示真实向量；faster-whisper 首用 75MB 提示 ✓
- **黑盒实测揪出 2 个施工笔误（N29/N30）**：GraphView 请求路径漏 /settings 前缀（404）；settings_service 常量 `_ASR_PROFILES_KEY` 误当函数调用（配置库接口 500 全断）——均已修复
- **压力测试 19/19 通过**（stress_test_v13：截断/边界/并发/模板回归全过；并发问答 409=busy_guard 防重入设计行为，判定口径更新）
- **pytest 全量多轮**：566 项全过（test_retrieval_tier_lite 断言跟 N22 文案更新）；浏览器黑盒两轮（20 项修复验收+7 项 P1 复核）
- **遗留收口第二轮（同日补）**：N14/N20 分功能温度键（qa/study/quiz/punc 四设置键+get_float 容错+4 调用点接线）；O1 配置库行内测试连接（test-cloud 支持 profile_name 测候选配置）；T106.9 跨 tab 提示行；N31 修复（save/delete_asr_cloud_profile 缺 json 导入致配置保存 500 全断——黑盒揪出）
- **调优复验**：助手重复调用 5/8→**0/8**（SYSTEM_DOC 最短路径生效）；RAG fact 3.95 历史新高（qa_answer 补【材料外补充】标注通道后）；召回 Top3 0.95/Top5 0.975 双达标（eval_recall 判定 bug 补全：静态 chunk_ids 重建失效改动态）；pytest 第三轮 566 全绿+压测 19/19 复跑+smoke 59/59（热态）
- **代码全量+增量审核（三路并行）**：🔴4「功能静默失效」实锤全修——N32 字幕理顺 dict.strip() 假成功/N33 召回二次确认 content 键假成功（修复后实证「1/6 保留」真筛选）/N34 identity_vec 维度迁移死循环/N35 图谱首屏 0×0 空白；🟡17 全修（凭证串档 3/行为一致 3/健壮性 4/前端状态回滚 6+SearchView 事件入参）；安全 XSS2（inbox 反射+属性注入）；🟢6 顺带修（tooltip 转义/limit 透传/whisper 链去重/权重去重/恒时比较/删除确认）；全库安全扫描 7 项面（SQL/路径/密钥/越权/反序列化）干净
## v1.7.1（2026-11-15）

- **转写引擎顺序可调（asr_engine_chain）**：设置页 ASR「转写方式」升级四档——**云优先（失败回本地，新默认）**/本地优先（失败回云）/仅云 ASR/仅本地模型；`asr.transcribe` 按 chain 计算引擎链（云未启用自动剔除；仅云但云未启用防呆回退本地链）；官方字幕永远在转写之前（采集层口径不变）。「当前应用」行加「顺序」徽标回显
- **Diarize 说话人前缀清洗**：说话人分离类云模型（如 XingChenASR-Diarize）输出「1: 你好」形态——≥2 行带「N: 」前缀整体剥离（单行时间巧合不动），说话人维度当前产品不消费
- **AI 质量评测轮**：可见浏览器 13 站全通（browser-use）；问答/搜索/学习回答质量 ★★★★★（诚实红线全程生效）；本地 Embedding bge-small-zh-v1.5 与云 bge-m3 同级（5 问 4 平 1 云略优）无需更换；硅基流动免费 ASR（XingChenASR-V3.2-Ultra）实测好用——8.8min 术语+BGM 音频 68s 完整转写，本地 SenseVoice 同音频丢 80% 内容；三模型直换名实测（Ultra/GSR/Diarize 全通 OpenAI 兼容通道）。报告见《AI回答质量评测报告-20261115.md》
- **修复 A1**：懒人助手「未分类」口径错误（答 0 条 vs 实况 113 条）——orchestrator 工具描述+mcp_server docstring 补防呆（查未分类必须 path="未分类"，勿用实体同名文件夹 id）；回归通过
- **修复 B1**：云 ASR 配置空值覆盖——`/settings/asr/cloud-config` 的 model/base_url 空串此前直接写库，转写方式切档等开关动作会静默清空模型名（当前应用退化「云 ASR」）；修复为空值=保留已存（与 API Key 同语义），UI 端到端验证切档循环模型名完整保留
- **测试钉子 +9**（test_v171_chain：四档顺序/防呆/前缀清洗/KEYS 白名单/B1 空值保留）；agent/mcp 31 例全过

## v1.7.0（2026-11-14）

- **云 ASR 多厂商（J1）**：OpenAI 兼容族适配器（POST /audio/transcriptions，verbose_json/json 双形态降级）+ 4 家厂商预制模板（阿里云 Paraformer/硅基流动 SenseVoice/Groq Whisper/OpenAI Whisper，每家一句话定位说明）+ provider/base_url 设置键；前端厂商下拉选模板自动填地址与模型
- **批量重转写（I4）**：单条 + 多选批量端点（重新 ASR→覆盖回填→AI 重总结→重建向量全链）；本地存量视频优先复用（零下载），无存量临时下载 worst 画质转写后清理；批量后台线程串行+进度轮询（running/total/done/failed/errors）；入口挂项目详情抽屉「重新转写」+多选「批量重转写」
- **多模态二期**：问答与学习两入口附图提问（≤8 张 dataURL，单张 ≤3MB 校验；需全模态模型，不支持时降级提示）；QA 输入行「🖼 附图」+缩略预览、学习提问同步支持；vision 真实识图实测（1x1 测试图识别为红色色块并诚实融合检索回答）
- **转写质量（I5/I8）**：LLM 标点提纯（sherpa-onnx 裸推理无标点→加标点分段；开关 asr_llm_punctuate 默认开；只加标点不改写的长度校验防线——结果骤缩 30% 即放弃用原文）；单条入库/重转写默认提纯，整夹批量转写跳过（控成本）
- **借鉴三件**：Exa 免费额度源入联网降级链（Tavily→AnySearch→**Exa**→Bing→搜狗；exa_api_key 密钥键）；搜索页 ⚙ 加「通道体检」锚点直达设置外网体检；帮助页新增「能力边界」章节（能做/边界/合规须知全清单）
- **Inno Setup 安装器组件勾选版**：vkb_setup.iss 升级——[Components] 四组件（core 主程序必装/demo 演示数据/models_vector 向量模型/models_asr 转写模型）+ 硬件条件说明 + 未选模型二次确认；build_installer.bat payload 收集 models 子集；保留 E 盘默认目录红线与卸载保留数据语义
- **测试钉子 +13**（test_v170_features：J1/I4/多模态/I5/Exa 全覆盖）；真环境验收 7/7（模板 4 家/重转写校验/多模态校验/vision 识图）

## v1.6.3（2026-11-14）

- **模型自动配置链（G2）**：首启动检测安装包自带模型 → 自动写配置（本地 Embedding 优先级最高，本地有就不抢云 Key）→ 需要时自动触发全库向量重建 → 向导亮徽标「已自动加载本地模型」；幂等标记防重复改配置（用户后续手动换模型不被覆盖）
- **设置页重构**：ASR 改「本地模型 / 云 ASR」二选一 + 「当前应用 <模型名>」状态行 + 「不转写（未检测到）」态；Embedding 卡头加「当前生效」徽标（本地/云/无）+ 云端配置「先测试成功再保存」按钮；向量维度下拉补 512/3072 + 自定义手输；「采集与下载」卡补独立保存按钮（此前改了不生效）；搜索源组合补「本地身份证（关键词）」第六源
- **向导改造（E1/E2）**：ASR 模型下载选择段撤下（安装时已自动配置，留提示行指路）；登录态步加「去设置页扫码登录」引导按钮（带锚点直达）；LLM 保存顺带自动存入「多套模型配置」列表（同名不覆盖）
- **图文一期（L2）**：`/article/` 图文链接全链路识别入库；ŠŠ 口令（App 专属）改人话引导（复制链接/网页版搜索两条路，不再报「无法识别的链接平台」）；图集/图文作品图片下载 + vision LLM 分析生成总结进知识库（≤6 张控成本，未配 LLM 明示降级）；图文视频取不到时**降级仅正文入库**并明示原因（不再报「不是有效 MP4」死路）
- **转写链（I2/AS-0）**：整夹采集加「本地转写」开关（默认开，每条 30~60 秒）；逐条 detail→临时下载→ASR→清理，转写文案随入库进知识库；任务表新增「转写 x/N」列与逐条「已本地转写」明细
- **搜索两源+仅本地（K1）**：本地拆「本地知识库（语义检索）/本地身份证（关键词直查）」两源独立开关；修复「仅本地」开关 API 层失效（platforms 空列表被真值判断吞掉，回退默认三平台——现显式空=零外网）
- **文档页语义搜索（K5）**：文档搜索补语义向量通道——关键词命中不足时自动用本地向量检索补语义相关文档（命中来源标「语义向量」，未配向量模型静默跳过）
- **学习自适应（K6）**：难度下拉撤下——入门起步；对话里说「太难/听不懂/简单点」自动降档、「太简单/进阶」自动升档，界面即时提示
- **快修**：本地身份证源 LIKE 走底层列（brief_desc 是 property 不能进 SQL）+ 按词拆分匹配；测试钉子 +15（527 全绿）
- **全面代码审计（2026-11-14，先探针验证实锤再修，报告见《代码审计报告-20261114.md》）**：
  第一轮（diff 级）修复 ①**本地身份证搜索源 100% 必炸**（order_by 用了不存在的 created_at 列，AttributeError 被吞静默无结果）②gallery 临时目录泄漏（vision 分析后不清理）③盘点意图裸「有多少」误判（「视频有多少播放量」答非所问）④断点续采静默打开转写（覆盖原任务关闭态）⑤盘点分类分布含软删分类；加固 ⑥测试环境显式 TESTING ⑦gallery 图片魔数校验（HTML 风控页不喂 vision）
  第二轮（终态全文级+跨模块+全仓安全面）修复 ⑧**整夹转写链对已有文案的卡白转写**（_sync_stats 保护语义丢弃新文案——白耗 30~60s/条且 note 误导）⑨ASR 切本地硬编码覆盖 faster-whisper 联动（engine 与模型路径矛盾）；复核排除 pending 死队列等 3 项嫌疑（钉住）；全仓安全面扫描（eval/SQL 拼接/路径穿越/密钥泄漏/越权）零实质命中；审计钉子合计 +10（537）

## v1.6.2（2026-11-14）

- **入库即检索闭环（P1）**：「+入知识库」采集后自动后台向量化（本地 Embedding 自动/云 Embedding 首次确认记住选择）；重采勾更高档位真实升级不降级（此前被静默吞掉还报「已在库，已更新」）；上线自动清一次 pending 存量；toast 如实区分升级/已在库
- **口径对齐**：概览/状态页改互斥四桶分解（加总=总数），「已AI增强」为交叉口径单独小字；问答新增**盘点直答**（「都有啥视频/多少条」走 SQL 统计，不再拿检索命中冒充全库）；未收录回答附库存口径与归档引导；知识文档导出目录对齐（待确认分类进「待确认/」目录+正文标注）+一键采纳建议分类
- **Prompt 约束**：qa_answer_expand 加「检索命中 ≠ 全库清单」；ai_analysis 加「不编造/信息不足明示」诚实红线
- **占位反馈四件套**：全站 AI 操作防重入（同会话处理中拒绝重复请求，409 人话提示）；深度思考开启显式标注「回答较慢（1-3 分钟）」+20 秒占位；助手发送立即显示「思考中」气泡；失败/超时在消息区留人话痕迹
- **快修**：搜索记录方向列兜底、近期任务目标显示收藏夹名、采集/入库后自动滚动到近期任务、概览统计卡等高对齐、跨页跳转带锚点定位、详情抽屉展示转写/文案全文、一键流程失败不再甩 JSON
- **全量重建补丁**：排除演示与软删数据（此前演示视频也被建向量）；重建成功的待向量化视频自动推进为已入知识库（状态机闭合）

## v1.6.1（2026-11-13）

- 智能搜索：B站/YouTube 候选补「一键入库」（回流闭环修复，PRD AC-6-5）；搜索长链路请求超时提至 300 秒（此前 150s+ 链路超前端 120s 默认超时，后端成功但结果被前端静默丢弃）
- 修复 YouTube 站内搜索必挂（ytsearch 伪协议被 URL 白名单误拒）+ 失败提示说人话
- 统计口径全站统一：排除演示/软删数据，概览改分解式统计卡，修复「已AI自动填写恒 0」的键名错位
- 全库体检改人类可读报告（健康项/问题项+修复建议，不再 dump JSON）
- 学习闭环：FSRS 到期时间转本地时区显示、复习队列「到期+新卡」双行制、补 Anki TSV 导出入口
- 会话持久化：学习老师/懒人助手补历史会话列表与恢复，切页不再丢对话；同视频复用未完成备课
- 懒人助手：未分类口径修复（list_folders 虚拟节点+videos_by_folder 支持）、预算停止文案区分本轮/累计
- 概览任务列表：状态列加宽、展开行不再被轮询收回、演示任务隔离、「标记完成」按钮
- 设置页：B站补清空登录态、ASR 引擎与本地模型选择联动、损坏模型目录不再误列、测试连接成功后引导保存为新配置
- 问答：引用跳转补时间参数（知识扩展路径）、空输入提示、引用复制链接按钮
- 其他：免密开启时退出登录不再被自动登回、搜索澄清期间锁定主框、文档摘要会话不再混入问答历史、「标题。标题」重复文案根治、文案链路三级降级原因按级区分、版本弹窗补 changelog；学习历史下拉不再出现「（无标题）」死会话（视频已删的会话自动隐藏，演示重置同步清理学习数据）

## v1.6.0（2026-11-12）

- 版本口径统一至 v1.6.0（代码/发行包/文档全链路）
- venv 双进程根治：4 个虚拟环境 python.exe 换心（官方 Launcher 自动转生基础解释器）
- 《使用与集成手册》随包发布（README 高级版：零上下文 agent 一段式配置/测试指令）
- 项目文档五分类治理（开发/部署/用户/测试/归档）+ AGENTS.md 文档索引入册规约
- 学习老师 prompt v2：自适应教学流程（首次入门带学→讲完必问反馈→按反馈拓展→出题仅学生要求）
- 出题原文出处默认折叠（防答案泄露，点击才显示）
