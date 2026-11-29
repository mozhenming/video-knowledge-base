"""第三轮 UI 排版优化（R3-C）静态断言。

纯静态检查（读前端源码文本，不 import app、不碰 backend/data）：
1. 设置页四组重分组（模型相关/账户与安全/数据与备份/高级）与密码归组；
2. 悬停提示（HelpDot）覆盖任务清单指定组件；
3. 截断修复（show-overflow-tooltip / 省略样式）落地；
4. 向导排字间距修复；
5. 版本声明组件（VersionBadge）与更新说明容错；
6. 转写进度 UI（download-status 轮询 + 进度条 + 静默容错）。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'frontend' / 'src'


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding='utf-8')


def _settings_files() -> list:
    """设置页簇文件（20261119 拆分后 SettingsView 壳 + views/settings/*.vue；
    兼容拆分前单文件布局）。"""
    files = [SRC / 'views' / 'SettingsView.vue']
    tab_dir = SRC / 'views' / 'settings'
    if tab_dir.is_dir():
        files += sorted(tab_dir.glob('*.vue')) + sorted(tab_dir.glob('*.ts'))
    return files


def _read_settings() -> str:
    return '\n'.join(f.read_text(encoding='utf-8') for f in _settings_files())


# ---------- 1. 设置页四组重分组 ----------

def test_settings_four_groups():
    s = _read('views/SettingsView.vue')
    for label in ('label="模型相关"', 'label="账户与安全"', 'label="数据与备份"', 'label="高级"'):
        assert label in s, f'设置页缺少分组：{label}'
    # 四组按功能顺序排列（模型 → 账户 → 数据 → 高级；Prompt 模板殿后）
    order = [s.index('label="模型相关"'), s.index('label="账户与安全"'),
             s.index('label="数据与备份"'), s.index('label="高级"'),
             s.index('label="Prompt 模板"')]
    assert order == sorted(order), '设置页分组顺序不符合 模型→账户→数据→高级→Prompt'


def test_settings_password_in_security_group():
    hits = [f.name for f in _settings_files() if '修改登录密码' in f.read_text(encoding='utf-8')]
    assert hits, '密码设置缺失'
    assert all(('Account' in h or h == 'SettingsView.vue') for h in hits),         f'密码设置应位于「账户与安全」组内：{hits}'


def test_settings_model_group_cards():
    s = _read_settings()
    for title in ('对话模型（LLM）', '生成参数', 'Embedding（向量化）', '语音转写（ASR）', '本地模型管理'):
        assert f'<b>{title}</b>' in s, f'模型相关组缺少卡片：{title}'


def test_settings_data_group_cards():
    s = _read_settings()
    for title in ('备份与换机', '版本与更新（4.5）', '清理工具'):
        assert f'<b>{title}</b>' in s, f'数据与备份组缺少卡片：{title}'


def test_settings_advanced_group_cards():
    s = _read_settings()
    for title in ('采集与下载', '搜索与检索', '路径与存储（两条路径相互独立）', '对外集成（MCP / 零摩擦入库）'):
        assert f'<b>{title}</b>' in s, f'高级组缺少卡片：{title}'


# ---------- 2. HelpDot 悬停提示 ----------

def test_helpdot_coverage():
    files = ['views/DashboardView.vue', 'views/ProjectDetailView.vue',
             'views/WizardView.vue', 'components/ModeSwitch.vue', 'components/VersionBadge.vue']
    total = sum(_read(f).count('<HelpDot') for f in files)
    total += sum(f.read_text(encoding='utf-8').count('<HelpDot') for f in _settings_files())
    assert total >= 45, f'重点文件 HelpDot 覆盖不足：{total}'


def test_helpdot_required_topics():
    dash = _read('views/DashboardView.vue')
    assert '处理级别 <HelpDot' in dash, '处理级别缺少悬停提示'
    assert '同步平台文案' in dash and dash.count('<HelpDot') >= 10, '同步平台文案/转写相关提示缺失'
    assert '无字幕视频 ASR 转写' in dash, '无字幕本地转写选项缺失（v1.8.0 改名 ASR 语音转写）'
    pd = _read('views/ProjectDetailView.vue')
    assert '状态含义：已获取' in pd, '文案链路各状态提示缺失'
    assert '按知识状态筛选' in pd, '知识状态筛选提示缺失'
    ms = _read('components/ModeSwitch.vue')
    assert '<HelpDot' in ms and '演示模式' in ms, '演示模式开关提示缺失'
    st = _read_settings()
    assert '检索档位 <HelpDot' in st, '模型档位提示缺失'
    assert '视频下载策略 <HelpDot' in st and '下载画质 <HelpDot' in st, '下载策略各项提示缺失'


# ---------- 3. 截断修复 ----------

def test_truncation_fixes():
    proj = _read('views/ProjectsView.vue')
    assert 'source_collects_name' in proj and 'show-overflow-tooltip' in proj, '项目列表来源收藏夹列需省略提示'
    stats = _read('views/StatsView.vue')
    assert stats.count('show-overflow-tooltip') >= 2, '审计日志详情列需省略提示'
    search = _read('views/SearchView.vue')
    assert 'raw_query" label="原始需求" min-width="220" show-overflow-tooltip' in search, \
        '搜索记录原始需求列需省略提示'
    assert 'search-results' in search and 'white-space: normal' in search, '搜索结果多行内容需允许换行'
    dash = _read('views/DashboardView.vue')
    assert 'target_name" label="目标" min-width="90" show-overflow-tooltip' in dash, '近期任务目标列需省略提示'
    pd = _read('views/ProjectDetailView.vue')
    assert 'flex-wrap: wrap' in pd, '项目信息头需允许换行'
    assert 'el-drawer__title' in pd, '详情抽屉长标题需单行省略'


# ---------- 4. 向导排字 ----------

def test_wizard_typography():
    w = _read('views/WizardView.vue')
    assert 'bug#9' in w or 'max-width: 96vw' in w, '向导卡片需自适应宽度'
    assert '.step-body :deep(.el-form-item)' in w, '向导表单项间距缺失'
    assert 'step-body :deep(.el-divider--horizontal)' in w, '向导分段间距缺失'
    assert 'steps :deep(.el-step__description)' in w, '向导步骤说明行距缺失'


# ---------- 5. 版本声明组件 ----------

def test_version_badge():
    vb = _read('components/VersionBadge.vue')
    assert '/stats/version' in vb, '版本组件需按契约请求 GET /stats/version'
    assert 'changelog' in vb, '版本组件需展示更新内容列表'
    assert '暂无更新说明' in vb, '接口未就绪需显示「暂无更新说明」占位'
    assert 'package.json' in vb, '版本号需 package.json 兜底'
    dash = _read('views/DashboardView.vue')
    assert 'VersionBadge' in dash, '概览页需放置版本徽标'


# ---------- 6. 转写进度 UI ----------

def test_asr_download_progress():
    st = _read_settings()
    assert '/settings/asr/download-status' in st, '需按契约轮询 download-status'
    assert '已下载 ' in st and '下载来源' in st, '需展示 已下载 xMB/共 yMB 与下载来源'
    assert 'el-progress' in st, 'ASR 下载需进度条'
    assert "startAsrDlPoll" in st and '2000' in st, '需 2s 轮询直到 done/error'
    assert 'asrDl.visible = false' in st, '接口 404/未就绪需静默降级不显示进度条'
    assert 'stopAsrDlPoll' in st, '组件卸载需清理进度轮询'
