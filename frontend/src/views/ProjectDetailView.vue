<template>
  <div v-if="project">
    <!-- 项目信息头（PRD 5.3 四要素：来源/链接/时间/视频数/健康） -->
    <el-button text type="primary" @click="$router.push('/projects')" style="margin-bottom:8px">← 返回项目列表</el-button>
    <el-card class="info-card">
      <div class="info-head">
        <div>
          <b style="font-size:18px">{{ project.name }}</b>
          <HelpDot text="本项目的视频身份证看板。导出按钮把清单导成 Excel/Word 存档；删除项目会连同里面的视频记录一起清掉。" />
          <el-tag size="small" style="margin-left:8px" :type="health.invalid ? 'danger' : 'success'">
            健康：{{ health.invalid ? `异常 ${health.invalid} 条` : '正常' }}
          </el-tag>
        </div>
        <div>
          <!-- 03B·B 扫光：低频重动作（特效预算 #6） -->
          <el-button size="small" type="primary" plain class="sweep" :loading="exporting" @click="exportDoc('xlsx')">导出 Excel</el-button>
          <el-button size="small" plain :loading="exporting" @click="exportDoc('docx')">导出 Word</el-button>
          <!-- v1.8.0 条5：重建本项目向量（不跳设置页） -->
          <el-button size="small" plain :loading="rebuildingProj" @click="rebuildProjectVectors">重建本项目向量</el-button>
          <!-- 报告建议15：exports 留档此前不可见——给「打开导出目录」入口 -->
          <el-button size="small" plain @click="openExportsDir">打开导出目录</el-button>
          <!-- 条目16：删除项目（级联确认弹窗） -->
          <el-button size="small" type="danger" plain style="margin-left:8px" @click="deleteProject">删除项目</el-button>
        </div>
      </div>
      <div class="info-meta">
        <span>来源收藏夹：{{ project.source_collects_name || '—' }}</span>
        <span>视频数：{{ health.total ?? project.video_count }}</span>
        <span>最近同步：{{ (project.last_sync_at || '').replace('T', ' ').slice(0, 16) || '—' }}</span>
        <span v-if="project.source_url">来源链接：
          <a :href="project.source_url" target="_blank" rel="noopener">打开</a>
        </span>
      </div>
    </el-card>

    <!-- 本地筛选（AC-5.3-2：关键词/分类/标签/作者/状态） -->
    <el-card style="margin-top:12px">
      <div class="filter-bar">
        <el-input v-model="filters.q" placeholder="搜索标题/文案/摘要/关键词" clearable style="width:280px"
          @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) loadVideos() }" @clear="loadVideos" />
        <!-- v1.8.0 条5：模糊（向量）/关键词切换 -->
        <el-radio-group v-model="searchMode" size="small" style="margin-left:8px" @change="filters.q && loadVideos()">
          <el-radio-button value="keyword">关键词</el-radio-button>
          <el-radio-button value="fuzzy">模糊（向量）</el-radio-button>
        </el-radio-group>
        <el-select v-model="filters.folder_id" placeholder="按分类" clearable style="width:200px" @change="loadVideos">
          <el-option v-for="p in folderPaths" :key="p.id" :label="p.path" :value="p.id" />
        </el-select>
        <el-input v-model="filters.author" placeholder="按作者" clearable style="width:160px" @clear="loadVideos" @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) loadVideos() }" />
        <el-select v-model="filters.status" placeholder="按状态" clearable style="width:120px" @change="loadVideos">
          <el-option label="正常" value="normal" /><el-option label="失效" value="invalid" />
          <el-option label="私密" value="private" />
        </el-select>
        <!-- 1.3 知识状态筛选 + 1.2 发布时间排序 -->
        <el-select v-model="filters.knowledge_state" placeholder="知识状态" clearable style="width:120px" @change="loadVideos">
          <el-option label="正常" value="normal" /><el-option label="古早" value="stale" />
          <el-option label="垃圾" value="junk" />
        </el-select>
        <!-- BUG-8（20261129 拍板二批①）：入库状态筛选 + 只看已收藏 -->
        <el-select v-model="filters.kb_status" placeholder="入库状态" clearable style="width:120px" @change="loadVideos">
          <el-option label="已入库" value="included" />
          <el-option label="未入库" value="not_included" />
        </el-select>
        <el-checkbox v-model="onlyStarred" @change="loadVideos">只看已收藏</el-checkbox>
        <HelpDot text="按知识状态筛选：「古早」=内容太旧（问答降权引用）；「垃圾」=低质内容（问答彻底不引用）。" />
        <el-select v-model="filters.sort" placeholder="排序" clearable style="width:160px" @change="loadVideos">
          <el-option label="发布时间 新→旧" value="publish_desc" />
          <el-option label="发布时间 旧→新" value="publish_asc" />
        </el-select>
        <el-button type="primary" @click="loadVideos">筛选</el-button>
        <el-checkbox v-model="onlyPending" @change="loadVideos">只看待确认分类</el-checkbox>
        <HelpDot text="组合条件快速找视频：搜标题/文案/摘要/关键词，按分类、作者、状态、知识状态筛选，还能按发布时间排序。" />
      </div>
      <!-- 批量操作（借鉴增强 E）：顶部只留全选；选中后 10E·B 白卡浮条从底部浮出（特效预算 #13） -->
      <div class="batch-bar">
        <el-button size="small" @click="toggleAll">
          {{ allChecked ? '取消全选' : '全选本页' }}
        </el-button>
        <span v-if="selected.length" class="batch-hint">已选 {{ selected.length }} 条——批量操作在底部浮条</span>
        <HelpDot text="勾选卡片后底部会浮出批量操作条：AI 自动填写摘要关键词、一键确认分类建议、整批加入或移出知识库。" />
      </div>
    </el-card>

    <!-- BUG-9（20261129 拍板二批⑤）：模糊档跨项目召回折叠区——默认折叠，标注来源项目 -->
    <el-card v-if="crossHits.length" style="margin-top:12px">
      <div class="cross-head" @click="crossOpen = !crossOpen">
        <AppIcon :name="crossOpen ? 'ChevronDown' : 'ChevronRight'" :size="16" />
        <b>其他项目也召回了 {{ crossHits.length }} 条相关身份证</b>
        <HelpDot text="模糊搜索按本项目过滤展示；以下是其他项目中语义相关的身份证。点击条目可跳到对应项目查看。" />
      </div>
      <div v-if="crossOpen" class="cross-list">
        <div v-for="c in crossHits" :key="c.video_id" class="cross-item"
          @click="c.project_id && $router.push(`/projects/${c.project_id}`)">
          <span class="cross-title">{{ c.title || '（无标题）' }}</span>
          <span class="cross-author">{{ c.author }}</span>
          <el-tag size="small" :type="c.in_kb ? 'success' : 'info'" effect="plain">
            {{ c.in_kb ? '已入库' : '未入库' }}
          </el-tag>
          <span class="cross-snippet">{{ c.snippet }}</span>
        </div>
      </div>
    </el-card>

    <!-- 视频卡片网格（四要素：封面/主要内容/链接/关键词） -->
    <div class="grid">
      <el-card v-for="v in videos" :key="v.id" class="v-card" shadow="hover">
        <div class="cover-wrap" @click="openDetail(v)">
          <img :src="v.cover_url || ''" class="cover" alt="封面" />
          <!-- 10A·B hover 沉浸蒙层：底部渐变 scrim 保角标可读 + hover 浮现查看提示 -->
          <div class="cover-scrim" aria-hidden="true" />
          <span class="cover-view" aria-hidden="true">点击查看详情</span>
          <el-tag v-if="v.is_demo" size="small" type="warning" effect="dark" class="cover-tag">演示</el-tag>
          <el-tag v-if="v.status !== 'normal'" size="small" type="danger" class="cover-tag">{{ statusText(v.status) }}</el-tag>
          <el-tag v-if="v.kb_status === 'included'" size="small" type="success" class="cover-tag-kb">已入库</el-tag>
        </div>
        <div class="v-title" :title="v.title" @click="openDetail(v)">{{ v.title }}</div>
        <div class="v-brief">
          <el-tag size="small" :type="briefTagType(v.brief_source)" effect="plain" class="brief-badge">{{ briefBadge(v.brief_source) }}</el-tag>
          <span v-if="v.extra?.part" class="el-tag el-tag--small" style="margin-right:4px">{{ v.extra.part }}{{ v.extra.part_title ? ": " + v.extra.part_title.slice(0, 12) : "" }}</span>
          <span class="brief-text" :title="v.brief_desc">{{ (v.brief_desc || '').startsWith((v.title || '').slice(0, 12)) ? (v.brief_desc || '').slice((v.title || '').length).replace(/^[。.\s]+/, '') : v.brief_desc }}</span>
        </div>
        <div class="v-kw">
          <el-tag v-for="k in (v.ai_keywords || []).slice(0, 4)" :key="k" size="small" class="kw">{{ k }}</el-tag>
        </div>
        <div class="v-meta">
          <span>{{ v.author_nickname }}</span>
          <span v-if="v.folder_path" class="folder">{{ v.folder_path }}</span>
          <!-- B-33（20261125）：标记与 only_pending 筛选同口径——有建议才「待确认」，
               无建议的 pending 是「待分类」（此前一律标「待确认分类」但筛选 0 条=预期违背） -->
          <span v-else class="folder pending">{{ v.folder_status === 'pending' ? (v.folder_suggest_id ? '待确认分类' : '待分类') : '未分类' }}</span>
        </div>
        <div class="v-actions">
          <el-checkbox v-model="v._checked" @change="syncSelected" />
          <!-- R4.2 b1：收藏独立标记（点击切换；收藏态高亮；与垃圾/古早 tag 分开） -->
          <el-button text size="small" class="star-btn" :class="{ starred: v.starred }"
            :title="v.starred ? '取消收藏' : '收藏（检索加权优先）'" @click="toggleStar(v)">
            <AppIcon name="Star" :size="16" />
          </el-button>
          <!-- R4.3 c1：待学习独立标记（与互不绑定；加入待学习复习清单） -->
          <el-button text size="small" class="learn-btn" :class="{ 'to-learn': v.to_learn }"
            :title="v.to_learn ? '移出待学习清单' : '加入待学习复习清单'" @click="toggleToLearn(v)">
            <AppIcon name="BookOpen" :size="16" />
          </el-button>
          <a :href="v.video_url" target="_blank" rel="noopener">原视频 ↗</a>
          <el-button text type="primary" size="small" @click="openDetail(v)">详情</el-button>
        </div>
      </el-card>
    </div>
    <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total"
      layout="prev, pager, next, total" style="justify-content:center;margin-top:16px" @current-change="loadVideos" />

    <!-- 身份证详情抽屉（编辑关键词/分类/标签/状态；处理级别控制） -->
    <el-drawer v-model="showDetail" :title="current?.title || '视频身份证'" size="520px" class="v-detail-drawer">
      <template v-if="current">
        <img :src="current.cover_url" style="width:100%;border-radius:8px" alt="封面" />
        <!-- R2-A：多集/合集信息（extra 契约字段：part/part_title/season_title/total_parts/parent_bvid） -->
        <div v-if="seasonInfo" style="margin-top:10px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <el-tag v-if="seasonInfo.seasonTitle || seasonInfo.totalParts" size="small" type="warning">
            合集：{{ seasonInfo.seasonTitle || '—' }}<template v-if="seasonInfo.totalParts">（共 {{ seasonInfo.totalParts }} 集）</template>
          </el-tag>
          <el-tag v-if="seasonInfo.part" size="small" type="primary" effect="dark">{{ seasonInfo.part }}</el-tag>
          <span v-if="seasonInfo.partTitle" class="tip">{{ seasonInfo.partTitle }}</span>
        </div>
        <el-descriptions :column="1" border style="margin-top:12px" size="small">
          <el-descriptions-item label="作者">{{ current.author_nickname }}</el-descriptions-item>
          <el-descriptions-item label="身份证序号">
            <code>{{ current.card_no || `${current.platform}:${current.aweme_id}` }}</code>
            <span class="tip" style="margin-left:8px">去重依据（平台+视频 ID 全局唯一）</span>
          </el-descriptions-item>
          <el-descriptions-item label="发布时间">
            {{ (current.publish_time || '').replace('T', ' ').slice(0, 16) || '缺失' }}
            <el-tag v-if="current.knowledge_state === 'stale'" size="small" type="warning" style="margin-left:6px">古早</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="链接">
            <a :href="current.video_url" target="_blank" rel="noopener">{{ current.video_url }}</a>
          </el-descriptions-item>
          <el-descriptions-item label="分类">
            {{ current.folder_path || '未分类' }}
            <!-- B-33 同口径：有建议=待确认，无建议 pending=待分类 -->
            <el-tag v-if="current.folder_status === 'pending'" size="small" type="warning" style="margin-left:6px">{{ current.folder_suggest_id ? '待确认' : '待分类' }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="统计">
            <AppIcon name="ThumbsUp" :size="14" /> {{ current.digg_count ?? '缺失' }} · <AppIcon name="Star" :size="14" /> {{ current.collect_count ?? '缺失' }} · <AppIcon name="MessageSquare" :size="14" /> {{ current.comment_count ?? '缺失' }}
          </el-descriptions-item>
          <el-descriptions-item label="本地视频">
            <template v-if="current.has_local_video">
              <el-button size="small" type="primary" @click="playVideo">▶ 播放</el-button>
              <el-button size="small" @click="revealVideo">打开文件夹</el-button>
            </template>
            <span v-else style="color:var(--el-text-color-secondary)">视频未保存（下载策略为「仅提取」时不留文件）</span>
          </el-descriptions-item>
          <el-descriptions-item label="处理级别">
            <el-tag size="small">{{ kbText(current.kb_status) }}</el-tag>
            <!-- 报告六节 UX：未入库视频问答搜不到——明示引导，避免「增强过了为什么问答还说不收录」 -->
            <span v-if="current.kb_status !== 'included'" class="tip" style="margin-left:8px">
              此视频未入知识库，问答搜不到——右上「知识库状态 → 加入知识库」后可检索
            </span>
          </el-descriptions-item>
        </el-descriptions>

        <!-- D9：文案链路状态（AI 总结 → 字幕 → 本地 ASR 三级逐级兜底；content_chain 契约） -->
        <div v-if="current.content_chain" class="brief-block" style="margin-top:12px">
          <div class="brief-head">
            <b>文案链路</b>
            <HelpDot text="视频文案的三级获取记录：优先用平台官方总结，没有就取字幕，最后本地语音转写。哪级成功就用哪级。" />
            <span class="tip">AI 总结 → 字幕 → 本地 ASR（逐级兜底）</span>
            <HelpDot text="状态含义：已获取=成功拿到文案；无内容=这级没有文字；失败=尝试过但出错；跳过=按策略未尝试。" />
          </div>
          <div v-for="lv in chainLevels" :key="lv.key" class="chain-row">
            <span class="chain-name">{{ lv.name }}</span>
            <el-tag size="small" :type="chainTagType(lv.status)">{{ chainText(lv.status) }}</el-tag>
            <span v-if="lv.reason" class="chain-reason">{{ lv.reason }}</span>
          </div>
          <div v-if="current.platform === 'douyin'" style="margin-top:6px">
            <!-- 3c：抓取中按钮文案提示耗时，防反复点击 -->
            <el-button size="small" :loading="fetchingAiSum" @click="fetchAiSummary">
              {{ fetchingAiSum ? '抓取中…约 25 秒' : '抓取官方 AI 总结（章节要点）' }}
            </el-button>
            <el-button size="small" @click="batchAiSummary">批量补全</el-button>
            <span class="tip" style="margin-left:6px">从抖音网页版抓官方 AI 生成总结（每条约 25 秒），照抄存入并可问答</span>
          </div>
        </div>

        <!-- I6：转写/文案全文展示（转写成功回填 subtitle_text——此前只显示链路状态不给看内容） -->
        <div v-if="current.subtitle_text" class="brief-block" style="margin-top:12px">
          <div class="brief-head"><b>转写/文案全文</b><HelpDot text="ASR 转写或平台字幕的全文（subtitles/asr 成功时回填）。问答与向量检索用的就是这段文字。" /></div>
          <div class="subtitle-full">{{ current.subtitle_text }}</div>
        </div>

        <!-- 1.3 知识生命周期标记（正常/古早/垃圾） -->
        <div class="brief-block" style="margin-top:12px">
          <div class="brief-head"><b>知识状态</b><HelpDot text="标记视频内容的可信度：「古早」内容太旧，问答会降权引用；「垃圾」彻底不被问答引用。" /></div>
          <el-radio-group :model-value="current.knowledge_state || 'normal'" size="small"
            @change="setKnowledgeState">
            <el-radio-button value="normal">正常</el-radio-button>
            <el-radio-button value="stale">古早</el-radio-button>
            <el-radio-button value="junk">垃圾</el-radio-button>
          </el-radio-group>
          <div v-if="current.stale_suggest" class="suggest-tip" style="margin-top:6px">
            发布于较早时间（超过古早阈值），建议标记「古早」——问答会降权并标注来源时效
          </div>
          <div class="tip" style="margin-top:4px">
            标「垃圾」后问答不再引用（向量同步清理）；「古早」保留检索但降权并在回答里标注
          </div>
        </div>

        <!-- 简略要素说明（必有模块：AI 生成 / 官方总结 / 系统整理） -->
        <div class="brief-block">
          <div class="brief-head">
            <b>要素说明</b>
            <el-tag size="small" :type="briefTagType(current.brief_source)" effect="plain">{{ briefBadge(current.brief_source) }}</el-tag>
          </div>
          <div class="brief-body">{{ current.brief_desc }}</div>
        </div>

        <!-- v1.8.0 三合一：结构化解析/章节大纲已并入「AI 自动填写」的结构化总结（summary
             含时间轴章节+要点+金句+适用人群），此处保留历史数据展示、生成入口退役 -->
        <div v-if="analysisText" class="brief-block" style="margin-top:10px">
          <div class="brief-head"><b>结构化解析（历史生成）</b>
            <HelpDot text="旧版单独生成的解析，新视频的三合一 AI 总结已包含同等内容。" /></div>
          <div class="brief-body" style="white-space:pre-wrap">{{ analysisText }}</div>
        </div>
        <div v-if="chapterData?.chapters?.length" class="brief-block" style="margin-top:10px">
          <div class="brief-head"><b>章节大纲（历史生成）</b></div>
          <div v-for="(c, i) in chapterData.chapters" :key="i" class="chapter-row">
            <span class="chapter-pct">{{ c.percent }}%</span>
            <b>{{ c.title }}</b>
            <span class="tip">{{ c.summary }}</span>
          </div>
          <div v-if="chapterData.quotes?.length" class="suggest-tip" style="margin-top:6px">
            金句：{{ chapterData.quotes.join('　|　') }}
          </div>
        </div>

        <!-- 2.3 评论（独立字段，不进检索） -->
        <div v-if="current.comments?.length" class="brief-block" style="margin-top:10px">
          <div class="brief-head"><b>热门评论（{{ current.comments.length }}）</b>
            <!-- N24/N13：评论观点摘要入口（此前端点无前端调用=孤儿功能） -->
            <el-button size="small" type="primary" plain style="margin-left:10px"
              :loading="summaryLoading" @click="genCommentSummary">AI 观点摘要</el-button>
          </div>
          <div v-if="commentSummary" class="brief-block" style="margin-top:8px;background:var(--vkb-primary-soft);padding:8px;border-radius:6px">
            <div style="white-space:pre-wrap;font-size:13px">{{ commentSummary }}</div>
          </div>
          <div v-for="(c, i) in current.comments" :key="i" class="chapter-row">
            <b>{{ c.user || '网友' }}</b>
            <span class="tip"><AppIcon name="ThumbsUp" :size="14" /> {{ c.likes ?? 0 }}</span>
            <span>{{ c.text }}</span>
          </div>
        </div>

        <el-form label-width="80px" style="margin-top:14px">
          <el-form-item label="关键词">
            <el-select v-model="edit.keywords" multiple filterable allow-create default-first-option style="width:100%">
              <el-option v-for="k in edit.keywords" :key="k" :label="k" :value="k" />
            </el-select>
          </el-form-item>
          <el-form-item label="摘要">
            <el-input v-model="edit.summary" type="textarea" :rows="3" />
          </el-form-item>
          <el-form-item label="分类">
            <el-select v-model="edit.folder_id" style="width:100%" clearable>
              <el-option v-for="p in folderPaths" :key="p.id" :label="p.path" :value="p.id" />
            </el-select>
            <div v-if="current.folder_suggest_reason" class="suggest-tip">
              AI 建议理由：{{ current.folder_suggest_reason }}
              <!-- 2.2：AI 分类建议一键落文件夹（与分类页采纳同 API） -->
              <el-button v-if="current.folder_suggest_id && current.folder_status === 'pending'"
                size="small" type="primary" text style="margin-left:8px"
                @click="acceptSuggest">采纳 AI 建议</el-button>
            </div>
          </el-form-item>
          <el-form-item label="标签">
            <el-select v-model="edit.tags" multiple filterable allow-create style="width:100%">
              <el-option v-for="t in edit.tags" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="状态">
            <el-radio-group v-model="edit.status">
              <el-radio-button value="normal">正常</el-radio-button>
              <el-radio-button value="invalid">失效</el-radio-button>
              <!-- P3 修（20261119）：下架态此前无对应 radio——原样回写让用户误以为改过 -->
              <el-radio-button v-if="edit.status === 'removed'" value="removed" disabled>下架（平台移除）</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="saving" @click="saveDetail">保存（自动重建向量）</el-button>
            <el-button @click="enrichOne" :loading="enriching">AI 自动填写</el-button>
            <!-- v1.7.0 I4：单条重转写（约 30~60 秒）
                 B-20 交互修（20261125 用户实测「点击切换没反应」）：①trigger=click——默认 hover
                 在快速移动+点击下菜单闪现即逝；②loading 走 button-props——el-dropdown 无 loading
                 prop，传了不显示，30~60 秒长任务全程静默被当成没反应；③菜单项=切换策略（按钮
                 文字随动=切换可见生效）并立即执行，起点即弹「已开始」提示 -->
            <el-dropdown split-button trigger="click" :button-props="{ loading: retranscribingOne }"
              @click="retranscribeWith(retransSource)" @command="retranscribeWith">
              重新转写（{{ retransLabels[retransSource] }}）
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="subtitle">字幕优先（官方字幕，取不到自动转写）</el-dropdown-item>
                  <el-dropdown-item command="local">本地 ASR 转写</el-dropdown-item>
                  <el-dropdown-item command="cloud">云 ASR 转写</el-dropdown-item>
                  <el-dropdown-item command="auto">自动（引擎链）</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <!-- B-20 同型修：trigger=click——hover trigger 点击弹层闪现即逝 -->
            <el-dropdown style="margin-left:8px" trigger="click" @command="setKb">
              <el-button>知识库状态<el-icon><ArrowDown /></el-icon></el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="included">加入知识库</el-dropdown-item>
                  <el-dropdown-item command="excluded">移出知识库</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-popconfirm title="删除后向量同步删除，确定？" @confirm="removeVideo">
              <template #reference><el-button type="danger" plain style="margin-left:8px">删除</el-button></template>
            </el-popconfirm>
          </el-form-item>
        </el-form>
      </template>
    </el-drawer>

    <!-- 10E·B 白卡浮条：只出现在需要时，永远给一个「取消」；破坏性操作放最后且不实心 -->
    <div v-if="selected.length" class="batch-float">
      <span class="bf-count">已选 {{ selected.length }} 条</span>
      <el-button size="small" :loading="batchBusy" @click="batchEnrich">批量 AI 自动填写</el-button>
      <el-button size="small" :loading="batchBusy" @click="batchConfirm">批量确认分类</el-button>
      <el-button size="small" :loading="batchBusy" @click="batchSetKb('included')">加入知识库</el-button>
      <el-button size="small" :loading="retranscribing" @click="batchRetranscribe">批量重转写</el-button>
      <el-button size="small" :loading="batchBusy" @click="batchSetKb('excluded')">移出知识库</el-button>
      <el-button size="small" text type="primary" @click="selected = []">取消</el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 项目看板（项目管理文档）：四要素卡片网格 + 本地筛选 + 导出 + 批量操作 + 身份证编辑。
 * 覆盖 AC-5.3-1~4 / AC-5.4 / 借鉴增强 E。
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../api/request'
import { downloadFile } from '../utils/download'
import HelpDot from '../components/HelpDot.vue'
import AppIcon from '../components/AppIcon.vue'

const route = useRoute()
const router = useRouter()
const projectId = Number(route.params.id)
let videoIdConsumed = false  // 全量审核 P1：video_id 一次性消费标志（防每次 loadVideos 重复定位）
const project = ref<any>(null)
const health = ref<any>({})
const videos = ref<any[]>([])
const folderPaths = ref<any[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 24
const filters = reactive({ q: '', folder_id: null as number | null, author: '', status: '',
  knowledge_state: '' as string, kb_status: '' as string, sort: '' as string })
const onlyPending = ref(false)
// BUG-8（20261129）：只看已收藏（⭐）快捷筛选
const onlyStarred = ref(false)
// BUG-9（20261129）：模糊档跨项目召回（默认折叠，标注来源项目）
const crossHits = ref<any[]>([])
const crossOpen = ref(false)
// v1.8.0 条5：搜索模式（关键词=LIKE / fuzzy=向量语义）
const searchMode = ref<'keyword' | 'fuzzy'>('keyword')
const rebuildingProj = ref(false)
async function rebuildProjectVectors() {
  rebuildingProj.value = true
  const res: any = await request.post(`/projects/${projectId}/rebuild-vectors`).catch(() => null)
  rebuildingProj.value = false
  // 审核修：失败（res=null）不再假成功——拦截器已提示错误
  if (res) ElMessage.success(res.msg || '本项目向量重建已开始（后台运行）')
}
const exporting = ref(false)
const selected = ref<any[]>([])

async function loadProject() {
  const res: any = await request.get(`/projects/${projectId}`).catch(() => null)
  project.value = res?.data
  const list: any = await request.get('/projects').catch(() => null)
  const found = (list?.data || []).find((p: any) => p.id === projectId)
  if (found) health.value = found.health || {}
}
async function loadFolders() {
  const res: any = await request.get('/folders/paths').catch(() => null)
  // paths 是字符串列表，转 {id,path} 需要 tree；简化：用 tree 扁平化
  const tree: any = await request.get('/folders/tree').catch(() => null)
  const flat: any[] = []
  const walk = (nodes: any[]) => (nodes || []).forEach((n) => { flat.push({ id: n.id, path: n.path }); walk(n.children) })
  walk(tree?.data || [])
  folderPaths.value = flat
}
let loadVideosSeq = 0  // 审查#15：请求序号防竞态——快速连改筛选时旧响应不得覆盖新响应
async function loadVideos() {
  const seq = ++loadVideosSeq
  const params: any = { page: page.value, page_size: pageSize }
  if (filters.q) params.q = filters.q
  if (filters.q && searchMode.value === 'fuzzy') params.search_mode = 'fuzzy'  // v1.8.0 条5
  if (filters.folder_id) params.folder_id = filters.folder_id
  if (filters.author) params.author = filters.author
  if (filters.status) params.status = filters.status
  if (filters.knowledge_state) params.knowledge_state = filters.knowledge_state
  if (filters.sort) params.sort = filters.sort
  // R4.4 P2-10：只看待确认分类（此前复选框没传参，勾了等于没勾）
  if (onlyPending.value) params.only_pending = 1
  // BUG-8（20261129）：入库状态 + 只看已收藏
  if (filters.kb_status) params.kb_status = filters.kb_status
  if (onlyStarred.value) params.starred = 1
  const res: any = await request.get(`/projects/${projectId}/videos`, { params }).catch(() => null)
  if (seq !== loadVideosSeq) return  // 已有更新的请求在途，丢弃过期响应
  if (res) {
    videos.value = (res.data.items || []).map((v: any) => ({ ...v, _checked: false }))
    total.value = res.data.total
    // BUG-9：模糊档跨项目召回（仅 fuzzy 模式有值；默认折叠）
    crossHits.value = (res.data.cross_hits || []) as any[]
    crossOpen.value = false
    // R4.4 P2-11：翻页/筛选重建列表后清空勾选（旧页选择跨页批量会误操作）
    selected.value = []
    // 审查#5：StudyView/FoldersView 带 ?video_id= 跳转——首次加载后定位并打开详情抽屉
    // 全量审核 P1（20261120）：history.replaceState 在 hash 路由下抹掉 #/ 导致刷新 404，
    // 且不通知 vue-router（query 未清）→ 每次 loadVideos 都重复定位。改 router.replace + 一次性标志
    const vid = Number(route.query.video_id)
    if (vid && !videoIdConsumed) {
      videoIdConsumed = true
      const hit = videos.value.find((v: any) => v.id === vid)
      if (hit) { openDetail(hit) }
      else ElMessage.info('目标视频不在当前页，请翻页或筛选查找')
      router.replace({ path: route.path })  // router 状态同步清 query
    }
  }
}
function syncSelected() {
  selected.value = videos.value.filter((v) => v._checked)
}

async function exportDoc(format: string) {
  exporting.value = true
  try {
    const res: any = await request.post(`/projects/${projectId}/export`, { format })
    // 复审修：先校验下载字段再 success+open——旧版 res.data 缺失时 window.open 抛错
    // 被 catch 吞=提示成功但没下载（假成功）
    if (!res?.data?.download_url) {
      ElMessage.warning(res?.msg || '导出未返回下载地址（服务端可能已留档 exports\\ 目录）')
      return
    }
    // 报告建议15：说明双份文件的关系——服务端 exports\ 留档 + 浏览器下载（BUG-12 修：改 fetch+blob 带登录态）
    ElMessage.success(`已生成：${res.data.filename}（已留档到 exports\\ 目录，文件正在下载）`)
    await downloadFile(res.data.download_url, res.data.filename || '项目导出')
  } catch { /* 已提示 */ } finally { exporting.value = false }
}

// 报告建议15：在资源管理器打开 exports 留档目录（后端 dry_run 可测）
async function openExportsDir() {
  const res: any = await request.post('/export/reveal', {}).catch(() => null)
  if (res) ElMessage.success(res.msg || '已在资源管理器中打开导出目录')
}

// 条目16：删除项目（级联确认弹窗——写明将删 N 条视频/向量/图谱/本地文件）
async function deleteProject() {
  const n = health.value?.total ?? project.value?.video_count ?? 0
  // R4.2 b2：同名分类保留提示（detail 透出 same_name_folder；不自动删分类）
  const same = project.value?.same_name_folder
  const keepTip = same
    ? `\n同名分类「${same.name}」${same.video_count > 0 ? `及其中 ${same.video_count} 条身份证` : ''}将保留，不随项目删除。`
    : ''
  try {
    await ElMessageBox.confirm(
      `将删除项目「${project.value?.name || ''}」下的 ${n} 条视频身份证，并级联清理：` +
      '对应的向量索引、知识图谱条目、已下载的本地视频文件。此操作不可恢复。' + keepTip,
      '删除项目确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消', confirmButtonClass: 'el-button--danger' },
    )
  } catch { return }
  const res: any = await request.delete(`/projects/${projectId}`).catch(() => null)
  if (res) {
    ElMessage.success(res.msg || '已删除')
    router.push('/projects')
  }
}

// ---- 详情抽屉 ----
const showDetail = ref(false)
const current = ref<any>(null)
const edit = reactive({ keywords: [] as string[], summary: '', folder_id: null as number | null, tags: [] as string[], status: 'normal' })
const saving = ref(false)
const enriching = ref(false)

function openDetail(v: any) {
  current.value = v
  // 全量审核 P2：切换视频时清异步回填状态（防止上一个视频的摘要/章节/分析残留给下一个）
  commentSummary.value = ''
  chapterData.value = null
  analysisText.value = ''
  edit.keywords = [...(v.ai_keywords || [])]
  edit.summary = v.ai_summary || ''
  edit.folder_id = v.folder_id
  edit.tags = [...(v.tags || [])]
  edit.status = v.status
  showDetail.value = true
  // 0.6d：列表数据不含本地视频标志，拉详情补齐（决定显示播放按钮还是「视频未保存」）
  request.get(`/videos/${v.id}`).then((res: any) => {
    if (current.value?.id === v.id) {
      current.value = { ...current.value, has_local_video: !!res.data?.has_local_video,
        // B-17 UI 闭环（20261125）：详情接口 full_text=True 返回全文——此前 merge 漏了
        // subtitle_text/desc_text，详情「转写/文案全文」一直显示列表接口的 500 字截断版
        subtitle_text: res.data?.subtitle_text ?? current.value?.subtitle_text,
        desc_text: res.data?.desc_text ?? current.value?.desc_text,
        content_chain: res.data?.content_chain ?? current.value?.content_chain,  // D9：文案链路（A 组契约）
        extra: res.data?.extra ?? res.data?.extra_json ?? res.data?.ai_extra ?? current.value?.extra }  // R2-A：合集/分P 契约字段
      chapterData.value = { chapters: res.data?.chapters || [], quotes: res.data?.quotes || [] }  // 2.5
      analysisText.value = res.data?.analysis || ''  // 2.4
    }
  }).catch(() => { /* 网络抖动保持默认「未保存」显示 */ })
}

// ---- R2-A：多集/合集信息（B站分P/合集逐集入库契约） ----
// extra 契约字段：{"part": "P1", "part_title": 集标题, "season_title": 合集名,
// "total_parts": N, "parent_bvid": 主bvid}；字段名兼容 extra/extra_json/ai_extra，
// 形态兼容 JSON 对象与 JSON 字符串（DB 列存文本）。
const seasonInfo = computed(() => {
  const raw = current.value?.extra ?? current.value?.extra_json ?? current.value?.ai_extra
  let ex: any = raw
  if (typeof raw === 'string') {
    try { ex = JSON.parse(raw) } catch { ex = null }
  }
  if (!ex || typeof ex !== 'object') return null
  const seasonTitle = String(ex.season_title || '')
  const totalParts = Number(ex.total_parts) || 0
  const part = String(ex.part || '')
  if (!seasonTitle && !totalParts && !part) return null
  return { seasonTitle, totalParts, part, partTitle: String(ex.part_title || '') }
})

// ---- 官方 AI 总结抓取（用户想法链：点按钮→等结果→复制进身份证）----
const fetchingAiSum = ref(false)
async function fetchAiSummary() {
  if (!current.value?.id) return
  fetchingAiSum.value = true
  try {
    const res: any = await request.post(`/videos/${current.value.id}/ai-summary/fetch`, {})
    const sum = res?.data?.summary || ''
    ElMessage.success('官方 AI 总结已抓取并存入知识卡片：' + sum.slice(0, 40) + '…')
    if (current.value.content_chain) current.value.content_chain.platform_summary = 'ok'
  } catch (e: any) {
    ElMessage.warning(e?.msg || '抓取失败，请稍后重试')
  } finally { fetchingAiSum.value = false }
}
async function batchAiSummary() {
  // 3b：确认防误触（慢速逐条约 25 秒/条，N 待接口返回 total 后提示）
  try {
    await ElMessageBox.confirm(
      '将逐条慢速抓取抖音官方 AI 总结（每条约 25 秒），确认开始？',
      '批量补全官方总结',
      { type: 'warning', confirmButtonText: '开始补全', cancelButtonText: '取消' },
    )
  } catch { return }
  try {
    const res: any = await request.post(`/videos/ai-summary/batch`, { limit: 30 })
    const total = res?.data?.total
    ElMessage.success(total != null ? `已开始补全 ${total} 条，可稍后刷新` : (res?.msg || '已开始，可稍后刷新'))
  } catch (e: any) {
    ElMessage.warning(e?.msg || '启动失败')
  }
}

// ---- D9：content_chain 文案链路三级状态（契约：{platform_summary, subtitles, asr, reason}，
// 每级 ok|empty|failed|skipped；兼容每级对象形态 {status, reason}） ----
const chainLevels = computed(() => {
  const c = current.value?.content_chain
  if (!c || typeof c !== 'object') return []
  const pick = (v: any, fallbackReason: string) => {
    if (v && typeof v === 'object') {
      return { status: String(v.status || v.state || 'empty'), reason: String(v.reason || fallbackReason || '') }
    }
    return { status: String(v || 'empty'), reason: String(fallbackReason || '') }
  }
  const globalReason = String(c.reason || '')
  const levels = [
    { key: 'platform_summary', name: 'AI 总结（平台）', ...pick(c.platform_summary, '') },
    { key: 'subtitles', name: '字幕', ...pick(c.subtitles, '') },
    { key: 'asr', name: '本地 ASR', ...pick(c.asr, '') },
  ]
  // 失败级别回落全局 reason（契约只带一条 reason 时贴到失败级；仅失败/无内容级展示）
  return levels.map((lv) => ({
    ...lv,
    reason: lv.reason || (['failed', 'empty'].includes(lv.status) ? globalReason : ''),
  }))
})
function chainTagType(s: string) {
  return ({ ok: 'success', empty: 'info', failed: 'danger', skipped: 'warning' } as any)[s] || 'info'
}
function chainText(s: string) {
  return ({ ok: '已获取', empty: '无内容', failed: '失败', skipped: '跳过' } as any)[s] || s
}
async function playVideo() {
  try {
    await request.post(`/videos/${current.value.id}/play`)
    ElMessage.success('已调起系统播放器')
  } catch { /* 已提示 */ }
}
// 1.3 知识生命周期标记
async function setKnowledgeState(state: string) {
  const res: any = await request.post(`/videos/${current.value.id}/set-knowledge-state`, { state }).catch(() => null)
  if (res) {
    ElMessage.success(res.msg)
    current.value = { ...current.value, knowledge_state: state, stale_suggest: false }
    loadVideos()
  }
}

// R4.2 b1：收藏独立标记（幂等切换；收藏态在卡片上高亮）
async function toggleStar(v: any) {
  const res: any = await request.post(`/videos/${v.id}/toggle-star`).catch(() => null)
  if (res) {
    v.starred = res.data.starred
    ElMessage.success(res.msg)
  }
}

// R4.3 c1：待学习独立标记（幂等切换；与收藏互不绑定，加入待学习复习清单）
async function toggleToLearn(v: any) {
  const res: any = await request.post(`/videos/${v.id}/toggle-to-learn`).catch(() => null)
  if (res) {
    v.to_learn = res.data.to_learn
    v.learn_state = res.data.learn_state
    ElMessage.success(res.msg)
  }
}

// 2.2 采纳 AI 分类建议（一键落文件夹）
  async function acceptSuggest() {
    const res: any = await request.post(`/videos/${current.value.id}/confirm-folder`, {}).catch(() => null)
    if (res) {
      ElMessage.success(res.msg || '已采纳 AI 分类建议')
      current.value = { ...current.value, folder_status: 'confirmed' }
      // 报告#8：采纳后抽屉表单即时回显新分类（响应已带 folder_id，此前重开抽屉才刷新）
      if (res.data?.folder_id) edit.folder_id = res.data.folder_id
      loadVideos()
    }
  }

// 2.5 章节大纲（按需生成，存 ai_extra）
const chapterData = ref<any>(null)

// 2.4 结构化解析（LLM 生成手机端 AI 解析同格式）
const analysisText = ref('')
async function revealVideo() {
  try {
    await request.post(`/videos/${current.value.id}/reveal`)
    ElMessage.success('已在资源管理器中定位')
  } catch { /* 已提示 */ }
}
async function saveDetail() {
  saving.value = true
  try {
    await request.patch(`/videos/${current.value.id}`, {
      ai_keywords: edit.keywords, ai_summary: edit.summary, folder_id: edit.folder_id, tags: edit.tags, status: edit.status,
    })
    ElMessage.success('已保存')
    showDetail.value = false
    loadVideos()
  } catch { /* 已提示 */ } finally { saving.value = false }
}
// ---- v1.7.0 I4 批量/单条重转写 ----
const retranscribing = ref(false)
const retranscribingOne = ref(false)
// B-20：重转写指定来源（subtitle=平台字幕优先 / local / cloud / auto=引擎链）
// B-20 交互修（20261125）：当前策略显式落状态——菜单项点击即时更新按钮文字（切换可见生效）
const retransSource = ref('subtitle')
const retransLabels: Record<string, string> = {
  subtitle: '字幕优先', local: '本地 ASR', cloud: '云 ASR', auto: '自动（引擎链）',
}
async function retranscribeWith(source: string) {
  // 防重入：转写中再点直接提示（此前无防重入会并发多个 30~60 秒长请求）
  if (retranscribingOne.value) { ElMessage.info('转写进行中，请稍候'); return }
  retransSource.value = source  // 切换即时生效（按钮文字随动）
  retranscribingOne.value = true
  ElMessage.info(`转写已开始（${retransLabels[source] || source}），约 30~60 秒，请稍候…`)
  try {
    const res: any = await request.post(`/videos/${current.value.id}/retranscribe`, { source })
    ElMessage.success(res?.msg || '已重新转写并回填')
    loadVideos()
    // 详情全文就地刷新（保持 drawer 打开——用户要看转写结果；此前直接关 drawer=结果不可见）
    const d: any = await request.get(`/videos/${current.value.id}`).catch(() => null)
    if (d?.data && current.value?.id) {
      current.value = { ...current.value,
        subtitle_text: d.data.subtitle_text ?? current.value.subtitle_text,
        desc_text: d.data.desc_text ?? current.value.desc_text,
        content_chain: d.data.content_chain ?? current.value.content_chain }
    }
  } catch { /* 已提示 */ } finally { retranscribingOne.value = false }
}
async function batchRetranscribe() {
  if (!selected.value.length) return ElMessage.warning('请先勾选要重转写的视频')
  try {
    await ElMessageBox.confirm(
      `将为选中的 ${selected.value.length} 条视频重新转写并覆盖原文案（每条约 30~60 秒，后台逐条进行）。继续？`,
      '批量重转写', { type: 'warning', confirmButtonText: '开始', cancelButtonText: '取消' })
  } catch { return }
  retranscribing.value = true
  try {
    // 复审修：selected.value 是对象数组——必须映射 id（旧版发对象数组批量重转写整条失败）
    const res: any = await request.post('/videos/retranscribe-batch',
      { video_ids: selected.value.map((v: any) => v.id) })
    ElMessage.success(res?.msg || '批量重转写已开始')
    pollRetranscribe()
  } catch { retranscribing.value = false }
}
let retransTimer: any = null
// 复审修：卸载清轮询——旧版离开项目页后 4s 轮询持续到任务结束还弹全局 toast+调已销毁组件
onUnmounted(() => { if (retransTimer) { clearInterval(retransTimer); retransTimer = null } })
function pollRetranscribe() {
  if (retransTimer) clearInterval(retransTimer)
  let failCount = 0  // 审查#8：连续失败计数——后端中断时解除按钮永久 loading
  retransTimer = setInterval(async () => {
    const res: any = await request.get('/videos/retranscribe-progress', { headers: { 'X-Quiet': '1' } }).catch(() => null)
    if (!res?.data) {
      failCount += 1
      if (failCount >= 3) {
        clearInterval(retransTimer); retransTimer = null
        retranscribing.value = false
        ElMessage.error('进度查询失败（后端可能已重启），请稍后手动刷新查看结果')
      }
      return
    }
    failCount = 0
    const d = res.data
    if (!d.running) {
      clearInterval(retransTimer); retransTimer = null
      retranscribing.value = false
      ElMessage.success(`批量重转写完成：${d.done - d.failed}/${d.total} 条成功${d.failed ? '（' + d.failed + ' 条失败，见任务明细）' : ''}`)
      loadVideos()
    }
  }, 4000)
}

async function enrichOne() {
  enriching.value = true
  try {
    await request.post(`/videos/${current.value.id}/enrich`)
    ElMessage.success('AI 自动填写完成')
    loadVideos()
    showDetail.value = false
  } catch { /* 已提示（未配置模型会引导） */ } finally { enriching.value = false }
}
// N24/N13：评论观点摘要（孤儿端点补前端入口+后端签名修复配套）
const summaryLoading = ref(false)
const commentSummary = ref('')
async function genCommentSummary() {
  summaryLoading.value = true
  commentSummary.value = ''
  try {
    const res: any = await request.post(`/videos/${current.value.id}/comment-summary`)
    commentSummary.value = res?.data?.summary || '（无输出）'
  } catch { /* 已提示（后端 fail 人话） */ } finally { summaryLoading.value = false }
}
async function setKb(cmd: string) {
  const res: any = await request.post(`/videos/${current.value.id}/set-kb`, { kb_status: cmd }).catch(() => null)
  if (!res) return
  ElMessage.success('知识库状态已更新')
  loadVideos(); showDetail.value = false
}
async function removeVideo() {
  const res: any = await request.delete(`/videos/${current.value.id}`).catch(() => null)
  if (!res) return
  ElMessage.success('已删除（向量同步删除）')
  showDetail.value = false
  loadVideos()
}

// ---- 批量 ----
// R4.1：全选本页 + 批量 set-kb 一次请求（替代前端循环 N 次单条）
const allChecked = computed(() => videos.value.length > 0 && videos.value.every((v: any) => v._checked))
function toggleAll() {
  const target = !allChecked.value
  videos.value.forEach((v: any) => { v._checked = target })
  syncSelected() // selected 是 ref，勾选变更后必须重算（漏调致批量条不出现）
}
const batchBusy = ref(false)  // N6 修复：批量浮条统一 loading——分钟级长任务防连点重复提交
async function batchEnrich() {
  const ids = selected.value.map((v) => v.id)
  // R4.4 P2-11：补 catch（失败不再 unhandled rejection，统一提示后静默）
  batchBusy.value = true
  try {
    const res: any = await request.post('/videos/batch-enrich', { video_ids: ids })
    ElMessage.success(`已完成 ${res.data.done} 条`)
    loadVideos()
  } catch { /* 已提示 */ } finally { batchBusy.value = false }
}
async function batchConfirm() {
  const ids = selected.value.map((v) => v.id)
  batchBusy.value = true
  try {
    const res: any = await request.post('/videos/batch-confirm-folder', { video_ids: ids })
    ElMessage.success(`已确认 ${res.data.confirmed} 条分类`)
    loadVideos()
  } catch { /* 已提示 */ } finally { batchBusy.value = false }
}
async function batchSetKb(status: string) {
  const ids = selected.value.map((v) => v.id)
  // N15 修复：移出知识库会同步清理向量（整批失效问答检索）——前置确认
  if (status === 'excluded') {
    try {
      await ElMessageBox.confirm(`将把 ${ids.length} 条视频移出知识库，问答检索即刻失效（重新加入需重新向量化）。确定？`,
        '批量移出确认', { confirmButtonText: '确认移出', cancelButtonText: '取消', type: 'warning' })
    } catch { return }
  }
  batchBusy.value = true
  try {
    const res: any = await request.post('/videos/batch-set-kb', { video_ids: ids, kb_status: status })
    ElMessage.success(res?.data?.failed ? `已更新 ${res.data.done} 条（失败 ${res.data.failed} 条）` : `已更新 ${res.data.done} 条`)
    loadVideos()
  } catch { /* 已提示 */ } finally { batchBusy.value = false }
}

function statusText(s: string) { return { invalid: '失效', private: '私密', removed: '下架' }[s] || s }
function kbText(s: string) { return { excluded: '仅身份证', pending: '待入知识库', included: '已入知识库' }[s] || s }
function briefBadge(src: string) { return { ai: 'AI 生成', official: '官方总结', system: '系统整理' }[src] || '系统整理' }
function briefTagType(src: string) { return ({ ai: 'primary', official: 'success', system: 'info' } as any)[src] || 'info' }

watch(() => filters.q, () => { page.value = 1 })
// bug⑦ 已由 MainLayout 的 router-view :key="route.fullPath" 根治（组件整体重建、
// onMounted 必跑）——旧 watch(route.params.id) 在 key 机制下造成切项目双发请求，
// 第 2 轮复审（P2-E）移除
onMounted(() => { loadProject(); loadFolders(); loadVideos() })
</script>

<style scoped>
/* bug#4：窄窗口下信息头/元信息允许换行，按钮组不再被挤出 */
.info-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.info-meta { display: flex; gap: 24px; color: var(--vkb-text-3); font-size: 13px; margin-top: 10px; flex-wrap: wrap; }
.filter-bar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.batch-bar { margin-top: 10px; display: flex; gap: 10px; align-items: center; color: var(--vkb-primary); font-size: 13px; }
.batch-hint { color: var(--vkb-text-3); font-size: 12px; }

/* BUG-9：跨项目召回折叠区（默认折叠；点击条目跳来源项目） */
.cross-head { display: flex; align-items: center; gap: 6px; cursor: pointer; font-size: 13px; }
.cross-list { margin-top: 10px; display: grid; gap: 8px; }
.cross-item {
  display: flex; align-items: center; gap: 10px; padding: 8px 12px;
  border: 1px solid var(--vkb-bg-block); border-radius: 8px; cursor: pointer; font-size: 13px;
}
.cross-item:hover { background: var(--vkb-bg-page); }
.cross-title { font-weight: 600; max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cross-author { color: var(--vkb-text-3); flex-shrink: 0; }
.cross-snippet { color: var(--vkb-text-3); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; min-width: 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 14px; margin-top: 14px; }
.grid > * { margin-bottom: 0; }  /* C1：网格行距只走 gap 14px，不吃全局卡片 mb 20px（否则 34/14 纵横撕裂） */
.v-card { /* H3：原 padding:0 为无效规则（EP 根节点无 padding）已删 */ }
/* 10A·B 封面卡三件套：底部 scrim（保角标可读）+ hover 沉浸蒙层 + 查看提示 */
.cover-wrap { position: relative; cursor: pointer; overflow: hidden; }
.cover-scrim {
  position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(to top, var(--vkb-scrim), transparent 52%);
  opacity: 0; transition: opacity .18s;
}
.cover-wrap:hover .cover-scrim { opacity: 1; }
.cover-view {
  position: absolute; left: 0; right: 0; bottom: 8px;
  text-align: center; color: var(--vkb-on-primary); font-size: 12px; letter-spacing: .06em;
  opacity: 0; transform: translateY(6px);
  transition: opacity .18s, transform .18s;
  pointer-events: none;
  text-shadow: 0 1px 6px var(--vkb-scrim);
}
.cover-wrap:hover .cover-view { opacity: 1; transform: none; }
/* 10E·B 白卡浮条 */
.batch-float {
  position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%);
  z-index: 2; /* §13：业务层只用 1/2——浮条盖内容即可，≥10 级让给 EP 弹层 */
  display: flex; align-items: center; gap: 9px;
  background: var(--vkb-surface); color: var(--vkb-text-1);
  border: 1px solid var(--vkb-line);
  border-radius: 10px; padding: 9px 14px;
  box-shadow: var(--vkb-shadow-2);
  animation: batch-float-in .3s cubic-bezier(.2,.8,.2,1) both;
}
.bf-count { font-size: 13px; color: var(--vkb-text-1); font-weight: 600; white-space: nowrap; }
@keyframes batch-float-in {
  from { opacity: 0; transform: translate(-50%, 12px); }
  to   { opacity: 1; transform: translate(-50%, 0); }
}
@media (prefers-reduced-motion: reduce) { .batch-float { animation: none; } }
.cover { width: 100%; height: 128px; object-fit: cover; border-radius: 6px; display: block; }
.cover-tag { position: absolute; top: 6px; left: 6px; }
.cover-tag-kb { position: absolute; top: 6px; right: 6px; }
.v-title { font-size: 13px; font-weight: 500; margin: 8px 0 6px; height: 36px; overflow: hidden;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; cursor: pointer; }
.v-brief { display: flex; align-items: flex-start; gap: 4px; margin-bottom: 6px; }
.brief-badge { flex-shrink: 0; transform: scale(0.85); transform-origin: left center; }
/* v3 模板摘要为"首行概述+分点"多行文本：pre-line 保留分点换行，仍两行截断（全文看抽屉） */
.brief-text { font-size: 12px; color: var(--vkb-text-2); line-height: 1.4; white-space: pre-line; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.brief-block { margin-top: 12px; padding: 10px 12px; background: var(--vkb-bg-page); border-radius: 8px; }
/* 审查#C：章节时间戳百分比等宽对齐（类名此前无任何样式定义，静默丢失） */
.chapter-pct { font-variant-numeric: tabular-nums; color: var(--vkb-text-2); margin-right: 6px; }
.subtitle-full { white-space: pre-wrap; font-size: 13px; color: var(--vkb-text-2); line-height: 1.7; max-height: 260px; overflow-y: auto; background: var(--vkb-surface); padding: 8px; border-radius: 6px; border: 1px solid var(--vkb-line-2); }
.brief-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.brief-body { font-size: 13px; color: var(--vkb-text-2); line-height: 1.6; white-space: pre-wrap; }
.v-kw { min-height: 24px; }
.kw { margin-right: 4px; margin-bottom: 2px; }
.v-meta { display: flex; justify-content: space-between; font-size: 12px; color: var(--vkb-text-3); margin: 6px 0; }
.folder { color: var(--vkb-primary); }
.folder.pending { color: var(--vkb-warn); }
.v-actions { display: flex; align-items: center; gap: 10px; border-top: 1px solid var(--vkb-bg-block); padding-top: 6px; flex-wrap: wrap; }
/* N8：窄卡下「原视频 ↗」不再竖排断行（flex:1 拉伸+nowrap） */
.v-actions a { color: var(--vkb-primary); font-size: 12px; text-decoration: none; flex: 1; white-space: nowrap; min-width: fit-content; }
/* R4.2 b1：收藏按钮（收藏态金色高亮，与垃圾/古早 tag 分离） */
.star-btn { font-size: 15px; line-height: 1; padding: 2px 4px; color: var(--vkb-text-4); }
.star-btn.starred { color: var(--vkb-warn); font-weight: 700; }
/* R4.3 c1：待学习按钮（加入态  蓝色高亮，与金色区分） */
.learn-btn { font-size: 15px; line-height: 1; padding: 2px 4px; color: var(--vkb-text-4); }
.learn-btn.to-learn { color: var(--vkb-primary); font-weight: 700; }
.suggest-tip { font-size: 12px; color: var(--vkb-warn); margin-top: 4px; }
/* D9：文案链路三级状态行 */
.chain-row { display: flex; align-items: center; gap: 8px; padding: 3px 0; font-size: 13px; }
.chain-name { width: 110px; color: var(--vkb-text-2); flex-shrink: 0; }
.chain-reason { color: var(--vkb-text-3); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* bug#4：详情抽屉长标题单行省略（不再顶高抽屉头部） */
.v-detail-drawer :deep(.el-drawer__header) { display: flex; align-items: center; }
.v-detail-drawer :deep(.el-drawer__title) { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
