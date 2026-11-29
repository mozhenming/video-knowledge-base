<template>
  <div class="dash hero-glow">
    <!-- 顶部统计卡片（回执 12B=C：图标块+数字；05C 数字滚动；05A 视频卡趋势线） -->
    <el-row :gutter="16" class="stat-row">
      <el-col :xs="12" :sm="12" :md="6" :span="6">
        <el-card shadow="hover">
          <div class="stat-head">
            <span class="stat-chip"><AppIcon name="Film" :size="16" /></span>
            <span class="stat-label">视频身份证</span>
          </div>
          <!-- 用户意见：数字放两段文字中间——四桶分解在上，大数字居中，交叉口径小字在下 -->
          <!-- 报告#6+L9：互斥四桶分解（加总=总数）；「已AI增强」为交叉口径单独小字 -->
          <div class="stat-note">
            入知识库 {{ overview.videos?.levels?.['已入知识库'] ?? 0 }} · 待向量化 {{ overview.videos?.levels?.['待向量化'] ?? 0 }} ·
            仅身份证 {{ overview.videos?.levels?.['仅身份证'] ?? 0 }} · 其他 {{ overview.videos?.levels?.['其他'] ?? 0 }}
          </div>
          <div class="stat-value"><StatNumber :value="overview.videos?.total" /></div>
          <div class="stat-note">已AI增强 {{ overview.videos?.enriched_cross ?? 0 }}（交叉口径）｜ 不含演示与已删除数据</div>
          <!-- 05A·B 迷你趋势线：近 90 日入库活动（/api/stats/daily 只读） -->
          <MiniTrend :values="trendValues" :height="44" class="stat-trend" />
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6" :span="6">
        <el-card shadow="hover">
          <div class="stat-head">
            <span class="stat-chip"><AppIcon name="Cookie" :size="16" /></span>
            <span class="stat-label">Cookie 状态</span>
          </div>
          <!-- 回执 12A=C：强调卡中文大字（禁直渲染英文枚举 valid） -->
          <div class="stat-value stat-value-drop" :class="cookieStateClass">{{ statusText(overview.cookie?.status) }}</div>
          <div class="stat-sub">最近校验：{{ (overview.cookie?.last_checked_at || '—').replace('T', ' ').slice(0, 16) }}</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6" :span="6">
        <el-card shadow="hover">
          <div class="stat-head">
            <span class="stat-chip"><AppIcon name="Target" :size="16" /></span>
            <span class="stat-label">采集成功率（7 天）</span>
          </div>
          <div class="stat-value stat-value-drop">
            <StatNumber :value="overview.collect?.success_rate" suffix="%" />
          </div>
          <div class="stat-sub">任务 {{ overview.collect?.tasks_7d ?? 0 }} 个</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="12" :md="6" :span="6">
        <el-card shadow="hover">
          <div class="stat-head">
            <span class="stat-chip"><AppIcon name="MessagesSquare" :size="16" /></span>
            <span class="stat-label">问答命中率</span>
          </div>
          <!-- 04D·A 圆环进度（样张：细环 3px 纯 SVG；中心文字里外分层落实意见） -->
          <div class="ring-row">
            <RingProgress
              v-if="overview.qa?.hit_rate != null"
              :percent="overview.qa.hit_rate / 100" :size="96" label="命中率"
            />
            <div v-else class="stat-value stat-value-mid">—</div>
            <div class="ring-side">累计问答 {{ overview.qa?.total ?? 0 }} 次</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- v5 bug1：模式开关收进本页（原顶栏全局开关已移除）；版本徽标放页首标题区（bug#3） -->
    <div style="display:flex;justify-content:flex-end;align-items:center;gap:12px;margin-bottom:12px">
      <VersionBadge />
      <ModeSwitch />
    </div>

    
    <div class="login-strip">
      <div class="login-row" style="margin-bottom:8px">
        <b>平台登录态</b>
        <HelpDot text="三个平台的登录状态一览。采集前先确认卡片显示「已登录」；失效了点「去设置」重新扫码或粘贴 Cookie。" />
        <el-button size="small" text type="primary" @click="loadLoginStatus">刷新</el-button>
      </div>
      <el-row :gutter="16">
        <el-col :xs="24" :sm="12" :md="8" :span="8" v-for="p in platformList" :key="p.key">
          <!-- 02C·B 聚光跟随：可点卡片 hover 光斑跟随（特效预算 #5） -->
          <el-card shadow="hover" class="login-card spot" v-spotlight>
            <div class="login-card-head">
              <!-- 11A 用户明确授权的铁律 1 例外：平台卡恢复 emoji（仅此一处） -->
              <span class="plat-badge">{{ p.badge }}</span>
              <b class="plat-name-lg">{{ p.name }}</b>
              <el-tag size="small" :type="loginCardState(p.status).type">{{ loginCardState(p.status).text }}</el-tag>
            </div>
            <div class="login-hint" :title="p.hint || ''">{{ p.hint || '—' }}</div>
            <div class="login-card-foot">
              <span v-if="p.checked_at" class="batch-tip">{{ (p.checked_at || '').replace('T', ' ').slice(0, 16) }}</span>
              <span v-else class="batch-tip">未校验</span>
              <el-button size="small" text type="primary" @click="$router.push({ path: '/settings', query: { anchor: 'accounts' } })">去设置</el-button>
            </div>
          </el-card>
        </el-col>
      </el-row>
    </div>

    <!-- 10D·B 热力日历 + 04C·A 唯一发光主进度：入库活动与健康度一览 -->
    <el-card class="activity-card">
      <template #header><b>入库活动</b><HelpDot text="近 90 日每天新入库的视频条数热力图。一眼看出「哪几天断了采集」。右侧健康度是知识库体检的综合学习进度。" /></template>
      <div class="activity-body">
        <div class="activity-heat">
          <HeatCalendar :series="dailySeries" />
        </div>
        <div class="activity-health">
          <div class="health-head">
            <span>知识库学习进度</span>
            <b class="health-num"><StatNumber :value="healthPct" suffix="%" /></b>
          </div>
          <div class="health-track"><div class="health-fill pfill-grad" :style="{ width: healthPct + '%' }" /></div>
          <div class="stat-sub">已学习/学习中占全部视频比例（不含演示与已删除）</div>
        </div>
      </div>
    </el-card>

    <el-row :gutter="16">
      <!-- 用户意见6：近期任务独占一行（入库活动下面），根治表格横滚闪动 -->
      <el-col :span="24">
                <el-card id="recent-tasks">
          <template #header><b>近期任务</b><HelpDot text="所有采集/导入任务的实时进度。点行首箭头展开，能看每一条的成败明细和失败原因。" /></template>
          <!-- 报告#12：row-key + 受控展开——4 秒轮询整组替换数据此前会重置展开状态；
               04F·A：首载骨架屏（三行文本骨架，高度≈真实行高，加载完不跳） -->
          <SkeletonRows v-if="tasksLoading && !tasks.length" :rows="4" style="padding:6px 0" />
          <!-- E1：max-height 260→420 少出内滚 -->
          <el-table v-else :data="tasks" size="small" max-height="420" row-key="id"
            :expand-row-keys="expandedKeys" @expand-change="onExpandChange">
            <!-- 0.3/0.4：展开行显示逐条状态明细（转圈→打钩/打叉动画） -->
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="item-list">
                  <!-- 3a：partial 且进度未满时的差额说明（收藏夹内失效/不可见视频接口不返回，属正常） -->
                  <div v-if="row.status === 'partial' && row.progress < row.total_count" class="partial-tip">
                    差额为收藏夹内已失效/不可见的视频（接口不返回），属正常
                  </div>
                  <div v-for="(it, i) in (row.items || [])" :key="i" class="item-row"
                       :class="{ 'item-failed': it.status === 'failed' }"
                       :style="it.url ? 'cursor:pointer' : ''"
                       @click="openItemUrl(it)">
                    <el-icon v-if="it.status === 'parsing'" class="is-loading ic-parsing"><Loading /></el-icon>
                    <el-icon v-else-if="it.status === 'done'" class="ic-done"><CircleCheck /></el-icon>
                    <el-icon v-else class="ic-failed"><CircleClose /></el-icon>
                    <span class="item-title" :title="it.url ? `${it.title}（点击打开原视频）` : it.title">{{ it.title }}</span>
                    <el-tag v-if="it.category" size="small" :type="catType(it.category)" effect="plain">
                      {{ catText(it.category) }}
                    </el-tag>
                    <span v-if="it.note" class="item-note">{{ it.note }}</span>
                    <span v-if="it.error" class="item-error">{{ it.error }}</span>
                  </div>
                  <div v-if="!(row.items || []).length" class="item-note">暂无逐条明细</div>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="target_name" label="目标" min-width="90" show-overflow-tooltip>
              <template #default="{ row }">{{ fmtTarget(row.target_name) }}</template>
            </el-table-column>
            <!-- L8：fmtTarget 格式化收藏夹 ID（裸数字→「收藏夹 xxx…」）；tooltip 省略提示保留（T99.6 断言） -->
            <el-table-column label="进度" width="110">
              <template #default="{ row }">
                <!-- P0-1（20261111）：百分比钳位 ≤100（续采虚涨曾致 108% 显示）；
                     回执 12H 组合：仅转写且进行中的任务加条纹流动（完成/失败即停回 EP 默认色）；
                     04G·B：total_count 缺失的进行中任务（f2 采集类不可控耗时）不假装 0%——
                     改来回扫的不确定条（诚实信号），完成/失败仍走百分比态 -->
                <IndeterminateBar
                  v-if="!row.total_count && row.status === 'running'"
                  style="margin-top:4px"
                />
                <el-progress v-else :class="row.local_asr && row.status === 'running' ? 'stripe-progress' : ''" :percentage="row.total_count ? Math.min(100, Math.round(row.progress / row.total_count * 100)) : (row.status === 'success' ? 100 : 0)"
                  :status="row.status === 'success' ? 'success' : row.status === 'failed' ? 'exception' : undefined"
                  :stroke-width="8" />
              </template>
            </el-table-column>
            <!-- v1.6.3 I2：已转写 x/N 徽标（转写任务专属；明细 note 同步显示逐条状态） -->
            <el-table-column label="转写" width="96">
              <template #default="{ row }">
                <el-tag v-if="row.local_asr" size="small" :type="(row.asr_done || 0) > 0 ? 'success' : 'info'" effect="plain">
                  {{ row.asr_done || 0 }}/{{ row.asr_total || 0 }}
                </el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="118" fixed="right">
              <template #default="{ row }">
                <!-- N8：窄栏下两按钮竖排——此前同行溢出被右缘裁切；UI 重排加行距 -->
                <div style="display:flex;flex-direction:column;gap:6px;align-items:flex-start;padding:2px 0">
                  <!-- P0-1（20261111）：断点续采入口（此前文案承诺但无按钮） -->
                  <el-button v-if="['partial', 'paused', 'failed', 'aborted'].includes(row.status)" size="small" type="primary" link
                    @click="resumeTask(row)">断点续采</el-button>
                  <!-- 报告⑨：手动标记完成（缺口=失效视频时不必续采） -->
                  <el-button v-if="['partial', 'paused', 'failed', 'aborted'].includes(row.status)" size="small" type="success" link
                    @click="markDone(row)">标记完成</el-button>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="taskStatusType(row.status)">{{ taskStatusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="错误" show-overflow-tooltip>
              <template #default="{ row }">
                <template v-if="row.last_error">
                  <el-tag size="small" :type="catType(row.error_category)" effect="plain" style="margin-right:4px">
                    {{ catText(row.error_category) }}
                  </el-tag>
                  <span>{{ row.last_error }}</span>
                </template>
              </template>
            </el-table-column>
            <template #empty>
              <EmptyArt compact>
                <span style="color:var(--vkb-text-3);font-size:13px">暂无任务——发起一次采集或导入，进度会实时显示在这里</span>
              </EmptyArt>
            </template>
          </el-table>
        </el-card>
      </el-col>
    </el-row>

    <!-- BUG-15（20261129 拍板）：概览「助手动作记录」——懒人助手单条采集透明化，
         闭环断裂修复的透明度 2：助手每次采集/入库都留痕（此前「做完找不到」） -->
    <el-row v-if="agentActions.length" :gutter="16">
      <el-col :span="24">
        <el-card>
          <template #header><b>助手动作记录</b><HelpDot text="懒人助手帮你单条采集/入库的动作记录（最近 5 条）：项目与结果一目了然，不再「助手说做完了却找不到东西」。" /></template>
          <div v-for="a in agentActions" :key="a.id" class="agent-action-row">
            <el-tag size="small" :type="a.status === 'success' ? 'success' : 'danger'">
              {{ a.status === 'success' ? '成功' : '失败' }}
            </el-tag>
            <span class="agent-action-title" :title="a.target_name">{{ a.target_name }}</span>
            <span class="agent-action-meta">任务 #{{ a.id }} · 成功 {{ a.success_count }} 条 · {{ a.project_id ? `项目 #${a.project_id}` : '未归类' }}</span>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16">
      <!-- 发起采集独占一行（本地视频导入已合并进来） -->
      <el-col :span="24">
        <el-card class="card-grad-border">
          <template #header><b>发起采集</b><HelpDot text="从抖音收藏夹整夹批量采集：先点「加载列表」选好收藏夹，选个处理级别再开始。适合把整个收藏夹一次性入库。" /></template>
          <el-form label-width="120px" class="collect-form">
            <el-form-item label="收藏夹">
              <el-select v-model="form.collects_id" placeholder="先加载列表再选择（名称匹配失败会列出全部供勾选）"
                style="width:320px" @visible-change="loadOptions">
                <el-option v-for="f in options" :key="f.collects_id"
                  :label="`${f.name}（${f.total_number} 条）`" :value="f.collects_id" />
              </el-select>
              <el-button style="margin-left:12px" :loading="optionsLoading" @click="loadOptions(true)">加载列表</el-button>
            </el-form-item>
            <el-form-item>
              <template #label>处理级别 <HelpDot text="仅身份证=只存标题/封面/链接，0 token 不花钱；+AI 自动填写=再生成关键词/摘要/分类建议（少量 token）；+入知识库=再向量化，之后可被问答检索。" /></template>
              <el-radio-group v-model="form.ai_level">
                <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
                <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
                <el-radio-button value="full">+入知识库</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <!-- v1.6.3 I2：整夹 ASR 转写勾选（默认开；每条 30~60s，进度看任务明细「已转写 x/N」）；v1.8.0 条4 改名去歧义 -->
            <el-form-item>
              <template #label>ASR 语音转写 <HelpDot text="逐条按设置页「转写方式」的引擎顺序生成文案（默认云优先；仅本地档不出本机，每条 30~60 秒）。关闭则整夹只存身份证不生成文案，速度快很多。" /></template>
              <el-switch v-model="form.local_asr" />
              <span class="batch-tip" style="margin-left:10px">开启后每条约多 30~60 秒；任务明细里显示「已转写 x/N」</span>
            </el-form-item>
            <!-- UI 重排（20261116）：整夹/单条拆两层——此前按钮+输入+按钮挤一行；
                 03C·B 磁吸：发起采集核心动作物理感（特效预算 #7） -->
            <el-form-item label="整夹采集">
              <el-button v-magnet type="primary" class="magnet" :disabled="!form.collects_id" :loading="launching" @click="launch">
                开始整夹采集
              </el-button>
              <span class="batch-tip" style="margin-left:12px">选好收藏夹后一键入库全部视频</span>
            </el-form-item>
            <el-form-item label="或单条入库">
              <el-input v-model="singleUrl" placeholder="粘贴单条链接（自动识别 抖音/B站/YouTube）"
                style="width:320px" @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) singleImport() }" />
              <el-button type="primary" plain style="margin-left:12px" :loading="importing" @click="singleImport">单条入库</el-button>
            <!-- B-24：单条入库进度反馈（拉取→下载→转写→AI 填写分步提示+计时） -->
            <span v-if="importing" class="tip" style="margin-left:10px">
              正在：拉取视频信息 → 下载 → 转写 → AI 填写（已 {{ singleElapsed }} 秒，约 30~60 秒）…
            </span>
              <HelpDot text="粘贴单条视频链接就能入库，抖音/B站/YouTube 都认。适合偶尔补一两个视频，不用开整夹采集。" />
            </el-form-item>
          </el-form>
          <!-- 用户意见：本地视频导入合并到发起采集 -->
          <el-divider content-position="left"><b>本地视频导入</b><span class="grp-note">扫描目录批量入库</span></el-divider>
          <el-form inline>
            <el-input v-model="localFolder" placeholder="视频目录路径（如 D:/学习视频）" clearable style="width:320px" />
            <el-button type="primary" :loading="localImporting" @click="runLocalImport">开始导入</el-button>
          </el-form>
          <div class="batch-tip" style="margin-top:6px">
            扫描目录（递归，支持 mp4/mkv/webm/mov/avi）→ 自动转写 → 建身份证入知识库；
            <b>按内容指纹去重</b>（同内容不重复导入）；进度见上方「近期任务」逐条明细
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16">
      <!-- 抖音采集独占一行 -->
      <el-col :span="24">
                <!-- v8：抖音采集文案（对标爱媒工具：解析→下载→语音转文字→一键复制） -->
        <el-card class="card-grad-border">
          <template #header><b>抖音采集（分享文本 → 视频 + 一键复制文案）</b><HelpDot text="粘贴抖音 App 分享出来的文本（可多行多条），自动解析下载、转写文字、生成可一键复制的文案。适合抖音单视频快速入库。" /></template>
          <el-form label-width="120px" class="collect-form">
            <el-form-item label="分享文本">
              <el-input v-model="dyShareText" type="textarea" :rows="3"
                placeholder="粘贴抖音分享文本，支持多条（每行一条）。例：3.05 复制打开抖音… https://v.douyin.com/AbCdEf12345/ …&#10;视频口令（##xx##）会自动展开短链入库；收藏夹口令是抖音 App 内部码网页端无法解析——请在 App 里点【分享→复制链接】拿到 v.douyin.com 短链再粘贴，或到「发起采集」用收藏夹 ID/链接" />
            </el-form-item>
            <!-- UI 重排（20261116）：保存分类/转写/处理级别拆独立行——此前嵌套 form-item 致 label 交叠 -->
            <el-form-item label="保存分类">
              <el-input v-model="dyFolder" placeholder="待整理" style="width:240px" />
              <span class="batch-tip" style="margin-left:12px">留空=「待整理」；视频文件按全局「视频下载策略」处理（设置→高级）</span>
            </el-form-item>
            <el-form-item label="语音转写">
              <!-- D5：未装 ASR 模型/云 Key 时置灰不可勾（接口异常同样按不可用处理） -->
              <el-tooltip :content="asrTip" :disabled="asrReady" placement="top">
                <span>
                  <!-- v1.8.0 条4：「本地转写」改名「ASR 语音转写」（配云 Key 后旧名有歧义） -->
                  <el-checkbox v-model="dyTranscript" :disabled="!asrReady">ASR 语音转写（约 30 秒/条）</el-checkbox>
                </span>
              </el-tooltip>
              <HelpDot text="按设置页「转写方式」的引擎顺序执行（默认云优先；仅本地档不出本机）。转写结果进文案，可一键复制。" />
            </el-form-item>
            <el-form-item label="处理级别">
              <el-radio-group v-model="dyLevel">
                <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
                <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
                <el-radio-button value="full">+入知识库</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="dyLoading" @click="runDouyinCollect">
                开始采集（{{ dyLines }} 条）
              </el-button>
              <span v-if="dyProgress" class="batch-tip" style="margin-left:12px">{{ dyProgress }}</span>
            </el-form-item>
            <div class="batch-tip" style="margin-left:120px">仅身份证=只存信息 0 token；+AI 自动填写=再生成关键词/摘要/分类建议；+入知识库=再向量化可被问答检索。转写出的文案可直接一键复制（与档位无关）。</div>
          </el-form>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16">
      <!-- 多平台批量导入独占一行 -->
      <el-col :span="24">
        <!-- v7：多平台批量导入（B站收藏夹 / YouTube播放列表） -->
        <el-card class="card-grad-border">
          <template #header><b>多平台批量导入（整收藏夹 / 播放列表一键生成视频身份证）</b><HelpDot text="把 B站收藏夹或 YouTube 播放列表整批导入成视频身份证。B站需先读取登录态或粘贴公开收藏夹链接。" /></template>
          <el-form label-width="90px">
            <el-form-item label="平台">
              <el-radio-group v-model="batch.platform">
                <el-radio-button value="bilibili">B站收藏夹</el-radio-button>
                <el-radio-button value="youtube">YouTube播放列表</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <template v-if="batch.platform === 'bilibili'">
              <el-form-item label="B站登录态">
                <el-button size="small" :loading="biliLoading" @click="saveBiliCookie">读取浏览器B站登录态</el-button>
                <!-- D8：状态来自真实接口（页面加载即初始化；保存/扫码后即时同步），失败按 cookie 过期/风控/网络分类文案 -->
                <template v-if="loginStatus.bilibili?.configured">
                  <el-tag size="small" :type="statusType(loginStatus.bilibili.status)" style="margin-left:8px">
                    {{ statusText(loginStatus.bilibili.status) }}
                  </el-tag>
                  <span class="batch-tip" style="margin-left:8px">{{ loginStatus.bilibili.hint }}</span>
                </template>
                <span v-else class="batch-tip" style="margin-left:8px">需先在浏览器登录 bilibili.com</span>
              </el-form-item>
              <el-form-item label="收藏夹">
                <el-select v-model="batch.mediaId" placeholder="我的收藏夹（需登录态）" style="width:320px" clearable>
                  <el-option v-for="f in biliFolders" :key="f.collects_id"
                    :label="`${f.name}（${f.total_number} 条）`" :value="f.collects_id" />
                </el-select>
                <el-button style="margin-left:8px" :loading="foldersLoading" @click="loadBiliFolders">加载</el-button>
              </el-form-item>
              <el-form-item label="或粘贴链接">
                <el-input v-model="batch.favUrl" placeholder="收藏夹网页链接（公开夹免登录）：space.bilibili.com/xxx/favlist?fid=xxx" style="width:100%" />
              </el-form-item>
            </template>
            <template v-else>
              <el-form-item label="播放列表">
                <el-input v-model="batch.playlistUrl" placeholder="https://www.youtube.com/playlist?list=PLxxxx" style="width:420px" />
                <span class="batch-tip">（需代理环境）</span>
              </el-form-item>
            </template>
            <el-form-item>
              <template #label>处理级别 <HelpDot text="仅身份证=0 token 只存标题/封面/链接；+AI 自动填写=再生成关键词/摘要/分类建议；+入知识库=再向量化可被问答检索。批量导入默认「仅身份证」最省钱。" /></template>
              <el-radio-group v-model="batch.aiLevel">
                <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
                <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
                <el-radio-button value="full">+入知识库</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item>
              <el-checkbox v-model="batch.fetchTranscript">同步平台文案（B站官方AI总结/字幕、YouTube字幕——推荐，免 token）</el-checkbox>
              <HelpDot text="优先拿平台现成的文字稿（B站官方 AI 总结/字幕、YouTube 字幕），不用花钱、速度快，推荐勾选。" />
              <!-- 1.5 批量 ASR 兜底（默认关）；D5：无 ASR 引擎时置灰 -->
              <el-tooltip :content="asrTip" :disabled="asrReady" placement="top">
                <span>
                  <el-checkbox v-model="batch.asrFallback" :disabled="!asrReady">无字幕视频 ASR 转写（默认开——官方字幕为空的条目自动临时下载音频转写，约 30 秒/条；取消勾选则跳过）</el-checkbox>
                </span>
              </el-tooltip>
              <HelpDot text="官方字幕拿不到时，按设置页「转写方式」的引擎顺序把视频声音转成文字（每条约 30 秒）。默认关闭，只处理没字幕的条目。" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="batch.loading"
                :disabled="batch.platform === 'bilibili' ? !(batch.mediaId || batch.favUrl) : !batch.playlistUrl"
                @click="runBatchImport">开始批量导入</el-button>
              <span v-if="batch.progress" class="batch-tip" style="margin-left:12px">{{ batch.progress }}</span>
            </el-form-item>
          </el-form>
        </el-card>
      </el-col>
    </el-row>

    <!-- 快捷入口 -->
    <el-row :gutter="16">
      <el-col :xs="12" :sm="12" :md="6" :span="6" v-for="entry in entries" :key="entry.path">
        <el-card shadow="hover" class="entry-card" @click="$router.push(entry.path)">
          <el-icon :size="26" :color="entry.color"><component :is="entry.icon" /></el-icon>
          <div class="entry-title">{{ entry.title }}</div>
          <div class="entry-desc">{{ entry.desc }}</div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 0.4：任务完成汇总弹窗（P0-1 20261111：按状态分标题与文案，partial 给续采入口）；
         审查#7：多任务先后完成改队列逐个弹，不再后者覆盖前者丢提示 -->
    <el-dialog v-model="summaryDialog" @closed="onSummaryClosed" :title="summary?.status === 'partial' ? '采集结束（部分完成）' : summary?.status === 'failed' ? '采集失败' : '采集完成'" width="420px">
      <template v-if="summary">
        <el-result :icon="summary.status === 'success' ? 'success' : summary.status === 'failed' ? 'error' : 'warning'"
          :title="taskStatusText(summary.status)"
          :sub-title="`目标：${summary.target_name}`" />
        <div style="text-align:center">
          成功 <b class="sum-ok">{{ summary.success_count }}</b> 条 ·
          失败 <b class="sum-bad">{{ summary.fail_count }}</b> 条
          <div v-if="summary.status === 'partial' && summary.total_count" class="item-error" style="margin-top:8px">
            共 {{ summary.total_count }} 条，已处理 {{ summary.progress }} 条——缺口可用「断点续采」补齐
          </div>
          <div v-if="summary.last_error" class="item-error" style="margin-top:8px">
            <el-tag size="small" :type="catType(summary.error_category)" effect="plain">
              {{ catText(summary.error_category) }}
            </el-tag> {{ summary.last_error }}
          </div>
        </div>
      </template>
      <template #footer>
        <el-button v-if="summary?.status === 'partial' || summary?.status === 'paused'" type="primary"
          @click="summaryDialog = false; resumeTask(summary)">断点续采</el-button>
        <el-button @click="summaryDialog = false">知道了</el-button>
        <el-button type="primary" @click="summaryDialog = false; $router.push('/projects')">去看视频</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 概览页：统计卡片（Cookie/成功率/命中率/级别分布）、发起采集、任务进度、快捷入口。
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../api/request'
import ModeSwitch from '../components/ModeSwitch.vue'
import HelpDot from '../components/HelpDot.vue'
import VersionBadge from '../components/VersionBadge.vue'
import AppIcon from '../components/AppIcon.vue'
// 第二轮样张落地（DESIGN.md §16.1）
import StatNumber from '../components/visual/StatNumber.vue'
import MiniTrend from '../components/visual/MiniTrend.vue'
import HeatCalendar from '../components/visual/HeatCalendar.vue'
import SkeletonRows from '../components/visual/SkeletonRows.vue'
import IndeterminateBar from '../components/visual/IndeterminateBar.vue'
import RingProgress from '../components/visual/RingProgress.vue'
import EmptyArt from '../components/visual/EmptyArt.vue'
import { vSpotlight } from '../composables/useSpotlight'
import { vMagnet } from '../composables/useMagnet'
// v1.8.5 UI 治理：状态枚举中文映射全站唯一来源（禁直渲染 valid 等英文值）
import { statusText, statusType, loginCardState } from '../utils/statusText'

// Cookie 强调卡大字配色（回执 12A=C）：valid 绿 / 已配置但异常橙 / 未配置灰
const cookieStateClass = computed(() => {
  const s = overview.value.cookie?.status
  if (s === 'valid') return 'is-ok'
  if (overview.value.cookie?.configured) return 'is-warn'
  return 'is-idle'
})

const overview = ref<any>({})
const tasks = ref<any[]>([])
// BUG-15（20261129）：助手动作记录=近期任务里 type=single 的条目（懒人助手单条采集留痕）
const agentActions = computed(() =>
  (tasks.value || []).filter((t: any) => t.type === 'single').slice(0, 5))

// 0.3/0.4：失败分类展示 + 任务完成汇总弹窗
function catType(c: string) {
  return { cookie: 'danger', risk: 'warning', network: 'info', other: 'info' }[c] || 'info'
}
function catText(c: string) {
  return { cookie: '登录过期', risk: '风控拦截', network: '网络问题', other: '其他' }[c] || '其他'
}
const seenFinished = ref<Set<number>>(new Set())
const summaryDialog = ref(false)
const summary = ref<any>(null)

const summaryQueue = ref<any[]>([])
function checkSummary(list: any[]) {
  for (const t of list || []) {
    if (!['success', 'partial', 'failed', 'aborted'].includes(t.status)) continue
    if (seenFinished.value.has(t.id)) continue
    seenFinished.value.add(t.id)
    // 只对 2 分钟内新完成的任务弹汇总（进页面不翻历史旧账）
    const doneAt = t.finished_at ? new Date(t.finished_at).getTime() : 0
    if (doneAt && Date.now() - doneAt < 120000) {
      // 审查#7：排队逐个弹——4s 轮询窗口内多任务先后完成不再互相覆盖
      summaryQueue.value.push(t)
      if (!summaryDialog.value) {
        summary.value = summaryQueue.value.shift()
        summaryDialog.value = true
      }
    }
  }
}
function onSummaryClosed() {
  const next = summaryQueue.value.shift()
  if (next) { summary.value = next; summaryDialog.value = true }
}
const options = ref<any[]>([])
const form = reactive({ collects_id: '', ai_level: 'enriched', local_asr: true })  // v1.6.3：转写默认开（用户拍板）
const singleUrl = ref('')
const launching = ref(false)
const importing = ref(false)
let timer: any = null

const entries = [
  { path: '/projects', icon: 'FolderOpened', color: 'var(--vkb-primary)', title: '采集项目', desc: '看板筛选与导出' },
  { path: '/qa', icon: 'ChatDotSquare', color: 'var(--vkb-ok)', title: '知识库问答', desc: '找视频 / 问知识' },
  { path: '/search', icon: 'Search', color: 'var(--vkb-warn)', title: '智能搜索', desc: '澄清·打分·一键入库' },
  { path: '/folders', icon: 'Files', color: 'var(--vkb-bad)', title: '分类文件夹', desc: 'AI 建议确认与知识页' },
]

async function loadOverview() {
  const res: any = await request.get('/stats/overview').catch(() => null)
  if (res) overview.value = res.data
}
let loadTasksSeq = 0  // 全量审核 P2：防乱序响应覆盖（慢响应先发后至会闪回旧数据）
async function loadTasks(silent = false) {
  // 静默轮询（4s 定时器）：不动 loading——此前每轮置 true 会与骨架屏 v-if 来回切换，
  // 空表时骨架屏/表格每 4 秒闪一次（用户实感「像刷新了一样」）
  const seq = ++loadTasksSeq
  if (!silent) tasksLoading.value = true
  const res: any = await request.get('/tasks').catch(() => null)
  // 三轮扫漏 P1：丢弃过期响应前必须复位 loading——否则非静默请求被静默请求
  // 覆盖时 loading 永久卡死（旧代码 return 在 loading 复位之前）
  const isLatest = seq === loadTasksSeq
  if (!silent) tasksLoading.value = false
  if (!isLatest) return
  if (res) {
    const next: any[] = res.data || []
    // 数据无变化不赋值：省掉 el-table 无谓整体重渲染，也避免重复触发完成汇总
    if (!silent || JSON.stringify(next) !== JSON.stringify(tasks.value)) {
      tasks.value = next
      checkSummary(next)  // 0.4：完成汇总弹窗
    }
  }
}

// ---- 第二轮样张落地（DESIGN.md §16.1）----
const tasksLoading = ref(false)
// 05A 迷你趋势线 + 10D 热力日历数据源（/api/stats/daily 只读，用户勾采用=授权）
const dailySeries = ref<{ date: string; count: number }[]>([])
const trendValues = computed(() => dailySeries.value.map(d => d.count))
async function loadDaily() {
  const res: any = await request.get('/stats/daily?days=91').catch(() => null)
  if (res) dailySeries.value = res.data?.series || []
}
// 04C 健康度主进度（唯一发光条）
const healthPct = ref(0)
async function loadHealth() {
  const res: any = await request.get('/stats/knowledge-health').catch(() => null)
  healthPct.value = Math.max(0, Math.min(100, Number(res?.data?.dashboard?.learning_pct ?? 0)))
}

// 报告#12：受控展开行——轮询整组替换任务数组时保持用户已展开的行
// 复审修：保持 number 类型——旧版 String(r.id) 与 row-key(number) 严格比较恒 false
// 展开行照旧全收起（#12 修复实际失效）
const expandedKeys = ref<any[]>([])
function onExpandChange(_row: any, expandedList: any[]) {
  expandedKeys.value = (expandedList || []).map((r: any) => r.id)
}

/** P0-1（20261111）：断点续采——按 items 差集补齐缺口（后端已修虚涨/谎报） */
async function resumeTask(row: any) {
  const id = row?.id
  if (!id) return
  try {
    await request.post(`/tasks/${id}/resume`)
    ElMessage.success('已发起断点续采，缺口将按差集补齐')
    loadTasks()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '续采发起失败')  // 复审修：拦截器 reject body 无 message
  }
}

// 报告⑧：明细条目带链接时点击直达原视频
function openItemUrl(it: any) {
  if (it?.url) window.open(it.url, '_blank', 'noopener')
}

// 报告⑨：partial/paused/failed 任务手动标记完成（此前只有「断点续采」一条路）
async function markDone(row: any) {
  try {
    await ElMessageBox.confirm(
      `将「${row.target_name}」手动标记为完成？适用于缺口为已失效视频、无需续采的情况。`,
      '标记完成', { type: 'warning', confirmButtonText: '标记完成', cancelButtonText: '取消' },
    )
  } catch { return }
  const res: any = await request.post(`/tasks/${row.id}/complete`).catch(() => null)
  if (res) {
    ElMessage.success(res.msg || '已手动标记完成')
    loadTasks()
  }
}
const optionsLoading = ref(false)
async function loadOptions(show: boolean) {
  if (!show) return
  optionsLoading.value = true
  try {
    // 报告#13：加载列表 3~11 秒空窗此前无 loading、完成无反馈
    const res: any = await request.get('/tasks/collects/options').catch(() => null)
    options.value = res?.data || []
    if (!options.value.length) ElMessage.warning('未取到收藏夹列表（需有效登录态）')
    else ElMessage.success(`已加载 ${options.value.length} 个收藏夹`)
  } finally {
    optionsLoading.value = false
  }
}

async function launch() {
  launching.value = true
  try {
    const opt = options.value.find((f) => f.collects_id === form.collects_id)
    await request.post('/tasks/collect', {
      collects_id: form.collects_id, collects_name: opt?.name || '',
      ai_level: form.ai_level, local_asr: form.local_asr,
    })
    ElMessage.success('采集任务已启动' + (form.local_asr ? '（ASR 语音转写已开，逐条进度看任务明细）' : '') + '，稍后自动刷新进度')
    loadTasks()
    scrollToRecent()  // I7：发起后立即滚动到近期任务（新任务置顶可见）
  } catch { /* 已提示 */ } finally { launching.value = false }
}

// L8：纯数字收藏夹 ID 转可读格式（「7688936142011406106」→「收藏夹 76889361…」）
function fmtTarget(t: string) {
  return /^\d{12,}$/.test(t || '') ? `收藏夹 ${String(t).slice(0, 8)}…` : (t || '—')
}

// I7：滚动到近期任务卡（新任务置顶后立即可见）
function scrollToRecent() {
  setTimeout(() => {
    document.querySelector('#recent-tasks')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, 400)
}


// v7：单条多平台（自动识别 douyin/bilibili/youtube）
// B-24：单条入库进度可视化（此前只有一个转圈按钮，30~60 秒无任何反馈）
const singleElapsed = ref(0)
let singleTimer: number | undefined
async function singleImport() {
  if (!singleUrl.value) return ElMessage.warning('请输入视频链接')
  importing.value = true
  singleElapsed.value = 0
  singleTimer = window.setInterval(() => { singleElapsed.value += 1 }, 1000)
  try {
    const res: any = await request.post('/imports/single', { url: singleUrl.value, ai_level: 'enriched' })
    ElMessage.success(res.msg || '已入库')
    singleUrl.value = ''
    loadOverview()
    scrollToRecent()  // I7：入库后近期任务/概览可见（若产生任务）
  } catch { /* 已提示 */ } finally {
    importing.value = false
    if (singleTimer) { clearInterval(singleTimer); singleTimer = undefined }
  }
}

// ---- v8：抖音采集（分享文本→视频+文案） ----
const dyShareText = ref('')
const dyFolder = ref('待整理')
const dyTranscript = ref(true)
const dyLevel = ref('basic')  // v1.8.0 条2：处理级别可选（默认 basic 保持既有行为）
const dyLoading = ref(false)
const dyProgress = ref('')
const dyLines = computed(() => dyShareText.value.split('\n').filter(l => l.trim()).length || (dyShareText.value.trim() ? 1 : 0))

// ---- D5：ASR 可用性（语音转文字/批量兜底勾选框的置灰依据） ----
const asrReady = ref(false)
const asrTip = '未安装 ASR 模型或云 Key，先到设置配置'
async function loadAsrStatus() {
  const res: any = await request.get('/settings/asr/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  const ready = res?.data?.ready || {}
  // 三引擎（sensevoice/whisper/cloud）全 false 或接口异常 → 按不可用处理
  asrReady.value = !!(ready.sensevoice || ready.whisper || ready.cloud)
  if (!asrReady.value) {
    dyTranscript.value = false
    batch.value.asrFallback = true
  }
}

async function runDouyinCollect() {
  const lines = dyShareText.value.split('\n').map(l => l.trim()).filter(Boolean)
  if (!lines.length) return ElMessage.warning('请先粘贴分享文本')
  dyLoading.value = true
  const results = []
  try {
    for (let i = 0; i < lines.length; i++) {
      dyProgress.value = `采集中 ${i + 1}/${lines.length}…`
      try {
        const res: any = await request.post('/imports/single', {
          url: lines[i], ai_level: dyLevel.value,  // v1.8.0 条2：处理级别可选（此前硬编码 basic）
          fetch_transcript: dyTranscript.value && asrReady.value,  // D5：无 ASR 引擎时不发转写请求
          folder: dyFolder.value || '待整理',
        }, { timeout: 600000 })
        const d = res.data || {}
        results.push({ ok: true, text: lines[i].slice(0, 40), copyText: d.copy_text || '',
          videoPath: d.video_path, videoCleaned: !!d.video_cleaned, seconds: d.seconds })
      } catch (e: any) {
        results.push({ ok: false, text: lines[i].slice(0, 40), msg: e?.msg || e?.message || '失败' })  // 复审修：拦截器 reject body
      }
    }
    const okCount = results.filter(r => r.ok).length
    dyProgress.value = `完成：${okCount}/${lines.length} 条成功`
    ElMessageBox.alert(
      // 回执 05A：成功/失败 emoji 换文字标记（纯文本弹窗无法用图标组件）
      results.map(r => r.ok
        ? `[成功] ${r.text}\n${r.copyText}\n${r.videoCleaned
            ? '（视频已转写入库，原文件已删除）'
            : r.videoPath
              ? `（视频已存：${r.videoPath}，${r.seconds}s）`
              : '（未下载视频文件）'}`
        : `[失败] ${r.text}\n${r.msg}`).join('\n\n———\n\n'),
      '采集结果（全选可复制文案）',
      // 复审修：customStyle 非 ElMessageBox API（传了被忽略换行全折叠）——customClass+全局 CSS
      { customClass: 'msg-pre-wrap', confirmButtonText: '知道了', draggable: true },
    )
    loadOverview()
    dyShareText.value = ''
  } finally { dyLoading.value = false }
}

// ---- v7：多平台批量导入 ----
const batch = ref<any>({
  platform: 'bilibili', mediaId: '', favUrl: '', playlistUrl: '',
  aiLevel: 'basic', fetchTranscript: true, asrFallback: true, loading: false, progress: '',  // B-18：默认开（无字幕条目兜底转写）
})

// 2.9 本地视频导入
const localFolder = ref('')
const localImporting = ref(false)
async function runLocalImport() {
  if (!localFolder.value.trim()) return ElMessage.warning('请填写视频目录路径')
  localImporting.value = true
  try {
    const res: any = await request.post('/imports/local-folder',
      { path: localFolder.value.trim(), ai_level: 'basic' })
    ElMessage.success(res.msg)
    loadTasks()
  } catch { /* 已提示 */ } finally { localImporting.value = false }
}

// ---- D8：三平台登录态（真实接口同步；失败分类文案 cookie 过期/风控/网络） ----
// 回执 05A：平台 emoji 换文字徽标（平台无官方中立图标，抖/B/Y 单字圆片最稳）
const loginStatus = ref<any>({ douyin: null, bilibili: null, youtube: null })
const platformList = computed(() => ([
  // 11A 用户明确授权的铁律 1 例外：概览平台卡用回 emoji（仅此一处，其余全 AppIcon）
  { key: 'douyin', name: '抖音', badge: '🎵', ...(loginStatus.value.douyin || {}) },
  { key: 'bilibili', name: 'B站', badge: '📺', ...(loginStatus.value.bilibili || {}) },
  { key: 'youtube', name: 'YouTube', badge: '▶️', ...(loginStatus.value.youtube || {}) },
]))
async function loadLoginStatus() {
  const res: any = await request.get('/accounts/login-status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) loginStatus.value = res.data
}
// v1.8.5：loginTagType/loginStatusText/loginCardState 三个本地映射函数已删——
// 统一走 utils/statusText.ts 全站唯一映射（B站 tag 处 statusType/statusText、卡片处 loginCardState）

const biliFolders = ref<any[]>([])
const biliLoading = ref(false)
const foldersLoading = ref(false)

async function saveBiliCookie() {
  biliLoading.value = true
  try {
    const res: any = await request.post('/imports/bili-cookie', {}, { timeout: 60000 })
    ElMessage.success(res.msg)
  } catch { /* 拦截器已提示 */ } finally {
    biliLoading.value = false
    loadLoginStatus()  // 保存后即时同步真实登录态（成功/失败都以服务端状态为准）
  }
}

async function loadBiliFolders() {
  foldersLoading.value = true
  try {
    const res: any = await request.get('/imports/bili/folders')
    biliFolders.value = res.data || []
    if (!biliFolders.value.length) ElMessage.info('你的账号还没有收藏夹')
  } catch { /* 已提示（未配 Cookie 等） */ } finally { foldersLoading.value = false }
}

async function runBatchImport() {
  const b = batch.value
  b.loading = true
  b.progress = '开始导入…'
  let offset = 0
  let total = 0
  try {
    for (let round = 0; round < 50; round++) {  // 上限 50 批防失控
      const source = b.platform === 'bilibili'
        ? { type: 'bili_fav', media_id: b.favUrl || b.mediaId, name: biliFolders.value.find((f) => f.collects_id === b.mediaId)?.name }
        : { type: 'yt_playlist', url: b.playlistUrl }
      const res: any = await request.post('/imports/batch-import', {
        platform: b.platform, source,
        ai_level: b.aiLevel, fetch_transcript: b.fetchTranscript,
        asr_fallback: b.asrFallback && asrReady.value,  // 1.5 兜底；D5：无 ASR 引擎时强制关
        limit: b.platform === 'youtube' ? 8 : 15, offset,
      }, { timeout: 600000 })
      const d = res.data || {}
      total += (d.imported || 0) + (d.updated || 0)
      offset = d.next_offset ?? null
      // P3 修（20261119）：offset 是游标非批号（曾显示巨大假批号）；触顶≠全部完成
      b.progress = `已处理 ${total} 条${offset != null ? '，继续拉取…' : '（全部完成）'}`
      if (offset == null) break
    }
    ElMessage.success(offset == null
      ? `批量导入完成：共 ${total} 条`
      : `已达单次批量上限，共处理 ${total} 条——可稍后继续`)
    loadOverview()
  } catch { /* 已提示 */ } finally {
    b.loading = false
    setTimeout(() => (batch.value.progress = ''), 5000)
  }
}

function taskStatusType(s: string) {
  return { success: 'success', failed: 'exception', running: 'primary', paused: 'warning', aborted: 'info', partial: 'warning' }[s] || 'info'
}
function taskStatusText(s: string) {
  return { success: '成功', failed: '失败', running: '采集中', paused: '已暂停', aborted: '已取消', pending: '等待中', partial: '部分完成' }[s] || s
}

onMounted(() => {
  loadOverview(); loadTasks(); loadLoginStatus(); loadAsrStatus()  // D8/D5：加载即初始化
  loadDaily(); loadHealth()  // 第二轮样张：趋势线/热力/健康度
  timer = setInterval(() => loadTasks(true), 4000) // 任务进度自动刷新（静默：不闪骨架屏）
  // D8：扫码登录在设置页完成后回到本页/切回窗口时即时同步真实登录态
  document.addEventListener('visibilitychange', onVisible)
})
function onVisible() {
  if (document.visibilityState === 'visible') loadLoginStatus()
}
onUnmounted(() => {
  clearInterval(timer)
  // 20261125 二审：单条入库计时器同型清理（与 pollRetranscribe 同款——离开页面后
  // interval 持续写已销毁组件的 ref）
  if (singleTimer) { clearInterval(singleTimer); singleTimer = undefined }
  document.removeEventListener('visibilitychange', onVisible)
})
</script>

<style scoped>
/* BUG-15：助手动作记录行（透明度 2） */
.agent-action-row { display: flex; align-items: center; gap: 10px; padding: 6px 0; font-size: 13px; }
.agent-action-title { font-weight: 600; max-width: 360px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-action-meta { color: var(--vkb-text-3); font-size: 12px; }
/* v2 建议1：区块之间拉开间距，不再贴太紧（图1）；07A 意见：概览行距紧凑不出滚动条 */
.stat-row { margin-bottom: 0; align-items: stretch; }  /* C2：纵向节奏统一 20px（全局卡片 mb） */
.stat-row .el-card :deep(.el-card__body) { display: flex; flex-direction: column; height: 100%; }  /* 内容撑满卡片（el-card__body 是 EP 内部元素，scoped 必须走 :deep 才命中） */
.stat-row .el-card { height: 100%; }  /* G1：四卡等高对齐 */
/* 05A 趋势线垫在统计卡底部（数字改流式后由 auto 吃掉中间剩余空间沉底） */
.stat-trend { margin-top: auto; padding-top: 10px; display: block; width: 100%; }
/* 回执 12B=C：统计卡图标块 + 数字（用户意见4：放大填满空间） */
.stat-head { display: flex; align-items: center; gap: 10px; }
.stat-chip {
  width: 42px; height: 42px; border-radius: 10px;
  background: var(--vkb-primary-soft);
  color: var(--vkb-primary-deep);
  display: inline-flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.stat-label { color: var(--vkb-text-2); font-size: 14px; font-weight: 500; }
.stat-value {
  font-size: var(--vkb-fs-num); font-weight: 700; font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em; line-height: 1.15;
  margin: 12px 0 0;  /* 流式定位：与上方内容固定 12px 间距（对齐锚点，配合修饰类） */
}
/* 用户意见：Cookie/采集卡数字下移，与视频身份证卡数字顶部对齐——
   偏移 = 视频身份证卡数字顶(head42+首段小字两行48+间距12) − head42 = 60px。
   前提：首段小字在常规视口为两行；行数变化时需同步此值 */
.stat-value-drop { margin-top: 60px; }
/* 问答卡无数据占位「—」：保持垂直居中与圆环一致 */
.stat-value-mid { margin: auto 0; }
/* 回执 12A=C：Cookie 强调卡大字分色 */
.stat-value.is-ok { color: var(--vkb-ok); }
.stat-value.is-warn { color: var(--vkb-warn); }
.stat-value.is-idle { color: var(--vkb-text-3); }
/* 04D 圆环卡布局（用户意见：数字 UI 放大到看得清——环 96px + 环内数字 24px） */
.ring-row {
  display: flex; align-items: center; gap: 12px; margin: auto 0;
  --ring-num-size: 24px;  /* 传入 RingProgress：环内百分比字号 */
}
.ring-side { color: var(--vkb-text-2); font-size: 14px; white-space: nowrap; flex-shrink: 0; }
.stat-sub { color: var(--vkb-text-3); font-size: 13px; margin-top: auto; padding-top: 10px; line-height: 1.55; }  /* 修3：沉底 */
/* 用户意见：视频身份证卡小字贴标题在上（与沉底 stat-sub 区分，不再吃 auto 空间） */
.stat-note { color: var(--vkb-text-3); font-size: 13px; margin-top: 8px; line-height: 1.55; }
.stat-note + .stat-note { margin-top: 4px; }
/* D8：平台登录态横条（旧横条样式保留，供回退参考） */
.login-strip { margin-bottom: 0; }
.login-strip :deep(.el-card__body) { padding: 10px 16px; }
.login-row { display: flex; align-items: center; gap: 20px; flex-wrap: wrap; }
.plat-name { color: var(--vkb-text-2); font-size: 13px; }
/* C1：三平台登录卡片（11A 用户授权例外：badge 恢复 emoji，字号加大到 14px 保证可读） */
.login-card :deep(.el-card__body) { padding: 12px 14px; }
.login-card-head { display: flex; align-items: center; gap: 8px; }
.plat-badge {
  width: 24px; height: 24px; border-radius: 6px;
  background: var(--vkb-bg-block);
  color: var(--vkb-text-1);
  font-size: 14px; line-height: 1;
  display: inline-flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.plat-name-lg { font-size: 14px; flex: 1; }
/* 10D/04C：入库活动卡（热力 + 健康度发光条） */
.activity-card { margin-bottom: 0; }
.activity-body { display: flex; align-items: flex-end; gap: 32px; flex-wrap: wrap; }
.activity-health { min-width: 260px; flex: 1; }
.health-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 8px; font-size: 13px; color: var(--vkb-text-2); }
.health-num { font-size: var(--vkb-fs-num); color: var(--vkb-text-1); font-variant-numeric: tabular-nums; }
.health-track {
  height: 8px; border-radius: 99px; overflow: hidden;  /* 挂账B3：横向条统一 8px 高 */
  background: color-mix(in srgb, var(--vkb-text-1) 9%, transparent);
}
.health-fill { height: 100%; border-radius: 99px; transition: width .6s cubic-bezier(.2,.8,.2,1); }
.login-hint { color: var(--vkb-text-3); font-size: 12px; margin: 8px 0 6px; line-height: 1.5;
  min-height: 36px; overflow: hidden; text-overflow: ellipsis; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.login-card-foot { display: flex; align-items: center; justify-content: space-between; }
.entry-card { cursor: pointer; text-align: center; padding: 14px 0; transition: transform 0.15s, box-shadow 0.15s; }
.entry-card:hover { transform: translateY(-2px); box-shadow: var(--vkb-shadow-2); }
.entry-title { font-weight: 600; margin-top: 10px; font-size: 15px; }
.entry-desc { color: var(--vkb-text-3); font-size: 12px; margin-top: 6px; }

.batch-tip { color: var(--vkb-text-3); font-size: 12px; }
/* UI 重排（20261116）：采集表单统一间距——行距舒展、控件不贴边 */
.collect-form :deep(.el-form-item) { margin-bottom: 18px; }
.collect-form :deep(.el-form-item__content) { gap: 0 4px; flex-wrap: wrap; }
.collect-form :deep(.el-radio-group) { display: flex; flex-wrap: wrap; gap: 8px; }
.collect-form :deep(.el-radio-button + .el-radio-button) { margin-left: 0; }
/* 0.3/0.4：逐条状态明细卡片 */
.item-list { padding: 4px 14px; }
.item-row { display: flex; align-items: center; gap: 8px; padding: 3px 0; font-size: 12px; }
/* 报告⑧：失败条目红色底突出（此前混在成功条目里不易识别） */
.item-row.item-failed { background: var(--vkb-bad-soft); border-radius: 4px; padding: 3px 6px; margin: 1px -6px; }
.item-row.item-failed .item-title { color: var(--vkb-bad); font-weight: 600; }
.item-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }  /* E1：吃满整行宽度，只在超长时省略 */
.item-note { color: var(--vkb-text-3); }
/* 3a：partial 差额说明（收藏夹内失效/不可见视频不返回，属正常） */
.partial-tip { color: var(--vkb-warn); font-size: 12px; padding: 3px 0 6px; }
.item-error { color: var(--vkb-bad); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 240px; }
/* 汇总弹窗成功/失败计数配色 */
.sum-ok { color: var(--vkb-ok); }
.sum-bad { color: var(--vkb-bad); }
/* 任务明细逐条状态图标（硬编码 color prop 已换 class 走 tokens） */
.ic-parsing { color: var(--vkb-primary); }
.ic-done { color: var(--vkb-ok); }
.ic-failed { color: var(--vkb-bad); }
.muted { color: var(--vkb-text-4); }
/* 回执 12H 组合：转写中任务进度条纹流动（12H=B），完成即停（12H 注：条纹只给进行中） */
.stripe-progress :deep(.el-progress-bar__inner) {
  background: repeating-linear-gradient(45deg, var(--vkb-primary) 0 6px, var(--vkb-primary-soft) 6px 12px);
  background-size: 200% 100%;
  animation: dv-stripe 1.1s linear infinite;
}
@keyframes dv-stripe { from { background-position: 0 0; } to { background-position: 34px 0; } }
.stripe-progress.is-done :deep(.el-progress-bar__inner) { animation: none; background: var(--vkb-ok); }
@media (prefers-reduced-motion: reduce) { .stripe-progress :deep(.el-progress-bar__inner) { animation: none; } }
</style>
