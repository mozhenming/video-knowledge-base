<template>
      <el-card>
        <template #header><b>采集与下载</b><HelpDot text="采集速度、下载策略与限额等进阶参数。不确定就保持推荐默认值，随时可改。" /></template>
        <el-form label-width="170px" class="settings-form">
          <el-divider content-position="left"><b>采集与搜索参数</b><span class="grp-note">速度/策略/限额等进阶参数，不确定就保持默认</span></el-divider>
          <el-form-item>
            <template #label>搜索 Top N（推荐 25）</template>
            <el-input-number v-model="topN" :min="5" :max="50" />
            <div class="tip">多方向汇总后呈现条数（20~30 比较合适）</div>
          </el-form-item>
          <el-form-item>
            <template #label>采集延时秒（推荐 1.5 ~ 3.5）</template>
            <el-input-number v-model="delayMin" :min="0.5" :max="10" :step="0.5" />
            <span style="margin:0 8px">～</span>
            <el-input-number v-model="delayMax" :min="0.5" :max="20" :step="0.5" />
            <div class="tip">请求间隔随机区间（防风控，调小可加快采集但风险上升）</div>
          </el-form-item>
          <el-form-item>
            <template #label>每日采集上限（推荐 300）</template>
            <el-input-number v-model="dailyLimit" :min="10" :max="2000" />
          </el-form-item>
          <el-form-item>
            <template #label>默认处理级别 <HelpDot text="仅身份证=0 token 只存标题/封面/链接；+AI 自动填写=再生成关键词/摘要/分类建议；+入知识库=再向量化可被问答检索。" /></template>
            <el-radio-group v-model="s.default_ai_level">
              <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
              <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
              <el-radio-button value="full">+入知识库</el-radio-button>
            </el-radio-group>
            <div class="tip">决定采集时默认的 token 开销，随时可在采集页改</div>
          </el-form-item>
          <el-form-item>
            <template #label>视频下载策略 <HelpDot text="决定视频文件要不要留在磁盘：仅提取不留文件；临时下载转写后删；永久保存长期留着（占磁盘）。" /></template>
            <el-radio-group v-model="videoPolicy">
              <div style="width:100%">
                <el-radio value="extract_only" style="display:block;margin-bottom:8px">
                  模式一：仅提取，不保存视频
                  <span class="tip">只生成视频身份证和字幕入知识库。抖音无平台字幕接口，会先把视频下到系统临时目录转写、完成后立即删除（不占 video 目录、无残留）；B站/YouTube 直接取平台字幕，不下载视频</span>
                </el-radio>
                <el-radio value="temp" style="display:block;margin-bottom:8px">
                  模式二：临时下载，提取后自动删除
                  <span class="tip">视频下载到平台 video 目录 → 提取字幕/转写 → 生成身份证入知识库 → 确认字幕与身份证都保存成功后才删除视频；任一步失败会保留视频并提示</span>
                </el-radio>
                <el-radio value="keep" style="display:block">
                  模式三：下载并永久保存（推荐）
                  <span class="tip">视频保留在 video/{平台}/ 长期存放，同时正常提取字幕、生成身份证、入知识库</span>
                </el-radio>
              </div>
            </el-radio-group>
            <div class="tip" style="margin-top:4px">全局生效，作用于<b>单条入库/抖音采集</b>；整收藏夹/播放列表批量导入不下载视频（避免一次拉几十 GB）。视频文件统一按平台存到「路径与存储 → 视频文件」目录</div>
          </el-form-item>
          <el-form-item>
            <template #label>下载画质 <HelpDot text="只有「模式三（永久保存）」才用得上；模式一/二的转写临时下载固定最低画质（只要音轨，高画质纯浪费）。" /></template>
            <el-radio-group v-model="videoQuality">
              <el-radio value="480p">480P（默认）</el-radio>
              <el-radio value="720p">720P</el-radio>
              <el-radio value="1080p">1080P</el-radio>
              <el-radio value="max">最高</el-radio>
            </el-radio-group>
            <div class="tip" style="width:100%">仅<b>模式三（永久保存）</b>生效；模式一/二的转写下载固定最低画质（只需音轨，高画质纯浪费）。B站无登录态时上限 480P（平台限速）</div>
          </el-form-item>
          <el-form-item>
            <template #label>古早阈值</template>
            <el-input-number v-model="staleDays" :min="0" :max="3650" :step="30" style="width:160px" />
            <span class="tip" style="margin-left:8px">天（默认 540）；发布距今超过该值的视频会提示建议标「古早」。0=关闭建议</span>
          </el-form-item>
          <!-- 2.7 定时增量采集 -->
          <el-divider content-position="left"><b>定时增量采集</b><span class="grp-note">到点自动拉最新一页，新视频幂等入库</span></el-divider>
          <el-form-item label="自动增量">
            <el-switch v-model="collectAuto.enabled" />
            <el-input-number v-model="collectAuto.hours" :min="1" :max="720" :step="6"
              style="width:120px;margin-left:12px" />
            <span class="tip" style="margin-left:8px">小时/次（默认 24）；到点对目标收藏夹拉最新一页，新视频自动入库（幂等不重复）</span>
          </el-form-item>
          <el-form-item label="目标收藏夹">
            <el-input v-model="collectAuto.targets" placeholder="收藏夹 media_id，逗号分隔（可多个）" clearable />
            <div class="tip" style="width:100%">media_id 在「多平台批量导入 → 加载收藏夹」处可见；留空不执行</div>
          </el-form-item>
          <!-- 2.3 评论抓取 -->
          <el-divider content-position="left"><b>评论抓取</b><span class="grp-note">默认关；入库时顺带抓评论</span></el-divider>
          <el-form-item label="抓取开关">
            <el-switch v-model="commentsCfg.enabled" />
            <el-input-number v-model="commentsCfg.count" :min="1" :max="100"
              style="width:120px;margin-left:12px" />
            <span class="tip" style="margin-left:8px">条/视频（默认 20）；开=入库时顺带抓评论（重采不重复抓）</span>
          </el-form-item>
          <el-form-item label="过滤档">
            <el-radio-group v-model="commentsCfg.filter">
              <el-radio value="likes">纯点赞排序</el-radio>
              <el-radio value="llm">点赞粗筛+LLM 精选 3 条（剔玩梗）</el-radio>
            </el-radio-group>
            <div class="tip" style="width:100%">评论接口反爬严：抓取失败自动放弃不重试；支持 B站/抖音（YouTube 暂不支持）</div>
          </el-form-item>
          <el-form-item label=" ">
            <!-- v1.6.3 K3：本卡此前无保存按钮（改了不生效）——分区保存统一 -->
            <el-button type="primary" :loading="savingCollectSection" @click="saveCollectSection">保存采集与下载设置（即时生效）</el-button>
            <span class="tip" style="margin-left:8px">只保存本卡内容（采集速度/下载策略/评论抓取等），不影响其他区块</span>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card style="margin-top:16px">
        <template #header><b>搜索与检索</b><HelpDot text="智能搜索的打分权重、联网增强与搜索源组合。只勾「本地知识库」=零外网请求。" /></template>
        <el-form label-width="170px" class="settings-form">
          <el-divider content-position="left"><b>契合度打分权重</b><span class="grp-note">四项总和必须 = 100</span></el-divider>
          <el-form-item>
            <template #label>意图契合（推荐 40）</template>
            <el-input-number v-model="w.intent" :min="0" :max="100" />
          </el-form-item>
          <el-form-item>
            <template #label>内容质量（推荐 25）</template>
            <el-input-number v-model="w.quality" :min="0" :max="100" />
          </el-form-item>
          <el-form-item>
            <template #label>时效性（推荐 20）</template>
            <el-input-number v-model="w.fresh" :min="0" :max="100" />
          </el-form-item>
          <el-form-item>
            <template #label>完整度（推荐 15）</template>
            <el-input-number v-model="w.completeness" :min="0" :max="100" />
            <el-tag :type="weightSum === 100 ? 'success' : 'danger'" style="margin-left:10px">
              总和 {{ weightSum }}
            </el-tag>
            <div class="tip">默认 40/25/20/15；想更看重「跟我需求贴不贴」就调高意图契合</div>
          </el-form-item>

          <el-divider content-position="left"><b>联网搜索与搜索源</b><span class="grp-note">只勾本地两源 = 零外网请求</span></el-divider>
          <el-form-item>
            <template #label>联网搜索增强</template>
            <el-switch v-model="webSearch" />
            <span class="tip" style="margin-left:8px">智能搜索联网检索网页与开源项目；无 Key 用免费源（Bing 等），有 Key 优先官方源</span>
          </el-form-item>
          <el-form-item>
            <template #label>GitHub 项目搜索</template>
            <el-switch v-model="ghEnabled" />
            <span class="tip" style="margin-left:8px">开=搜索时顺带搜 GitHub 高分开源项目（≤8 条）；关=完全不搜、省 token</span>
          </el-form-item>
          <!-- 1.4 + v1.6.3：搜索源六开关自由组合（本地两源+联网四源，至少勾一个） -->
          <el-form-item>
            <template #label>搜索源组合</template>
            <div>
              <el-checkbox v-model="srcLocal">本地知识库（语义检索）</el-checkbox>
              <el-checkbox v-model="srcCard">本地身份证（关键词）</el-checkbox>
              <el-checkbox v-model="webSearch">AnySearch 联网</el-checkbox>
              <el-checkbox v-model="ghEnabled">GitHub</el-checkbox>
              <el-checkbox v-model="srcBili">B站</el-checkbox>
              <el-checkbox v-model="srcDouyin">抖音</el-checkbox>
            </div>
            <div class="tip" style="width:100%">
              六个数据源自由组合（至少勾一个）；<b>只勾本地两源时零外网请求</b>——
              本地知识库=已入知识库内容语义检索，本地身份证=标题/简介/作者关键词直查
            </div>
          </el-form-item>
          <el-form-item>
            <template #label>Tavily API Key</template>
            <el-input v-model="advForm.tavilyKey" placeholder="选填；留空不走该源" style="width:320px" show-password />
          </el-form-item>
          <el-form-item>
            <template #label>AnySearch API 地址</template>
            <el-input v-model="advForm.anysearchUrl" placeholder="https://api.anysearch.com" style="width:320px" />
          </el-form-item>
          <el-form-item>
            <template #label>AnySearch API Key</template>
            <el-input v-model="advForm.anysearchKey" placeholder="选填；留空匿名模式（按 IP 限流）" style="width:320px" show-password />
          </el-form-item>
          <el-form-item>
            <template #label>GitHub Token</template>
            <el-input v-model="advForm.githubToken" placeholder="选填；免 Key 可用（限速较低），填了提高限额" style="width:320px" show-password />
          </el-form-item>
          <el-divider content-position="left"><b>网络代理与外网体检</b><span class="grp-note">YouTube 等外网功能走此代理</span></el-divider>
          <el-form-item>
            <template #label>网络代理</template>
            <el-input v-model="advForm.networkProxy" placeholder="如 socks5://127.0.0.1:12450 或 http://127.0.0.1:7890；留空=用系统环境变量" style="width:320px" />
            <div class="tip">YouTube 等外网功能走此代理（VPN 为系统代理/SOCKS 模式时必填）；保存后立即生效</div>
          </el-form-item>
          <el-form-item>
            <template #label>外网连通性</template>
            <el-button type="primary" :loading="probingExternal" @click="testExternal">测试外网连接</el-button>
            <span v-if="externalResult" class="tip" style="margin-left:8px">{{ externalResult }}</span>
            <div v-if="externalDetails.length" class="tip" style="margin-top:4px">
              <span v-for="r in externalDetails" :key="r.name" style="margin-right:10px">
                {{ r.name }}：<b :style="{ color: r.ok ? 'var(--vkb-ok)' : 'var(--vkb-bad)' }">{{ r.ok ? '正常' : '失败' }}</b>
              </span>
            </div>
          </el-form-item>
          <el-form-item>
            <el-button type="success" :loading="saving" @click="save">保存设置（即时生效）</el-button>
            <el-button @click="restoreDefaults">恢复推荐默认值</el-button>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- 建议4/图3：自定义存储路径 + 可视化目录选择 -->
      <el-card style="margin-top:16px">
        <template #header><b>路径与存储（两条路径相互独立）</b><HelpDot text="①身份证数据（数据库/封面/日志）②视频文件（MP4）分开放。改目录后按提示重启生效；换电脑时记住这两个位置方便迁移。" /></template>
        <el-form label-width="170px" class="settings-form">
          <el-divider content-position="left"><b>① 视频身份证</b><span class="grp-note">数据库/封面/导出/日志</span></el-divider>
          <el-form-item label="当前目录">
            <el-input :model-value="dataRoot.data_dir" readonly />
            <div class="tip">数据库、视频身份证、封面、导出文件、日志都放在这里（默认在项目文件夹内，删除项目即彻底清除）</div>
          </el-form-item>
          <el-form-item label="自定义目录">
            <el-input v-model="newDataRoot" placeholder="如 D:/vkb-data （留空则恢复项目内默认）" clearable>
              <template #append>
                <!-- 图3 需求：系统选择器 + 网页版浏览双通道 -->
                <el-button @click="openNativePicker('identity')"><el-icon><Monitor /></el-icon> 系统选择…</el-button>
                <el-button @click="openPicker('identity')"><el-icon><FolderOpened /></el-icon> 网页浏览…</el-button>
              </template>
            </el-input>
            <div class="tip">「系统选择…」调用 Windows 官方文件夹选择框（可进子目录、新建文件夹）；「网页浏览…」为内置弹窗。保存后<b>重启服务生效</b></div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="savingRoot" @click="saveDataRoot">保存存储位置</el-button>
            <el-tag v-if="dataRoot.is_custom" type="warning" style="margin-left:8px">已启用自定义目录</el-tag>
          </el-form-item>

          <el-divider content-position="left"><b>② 视频文件</b><span class="grp-note">下载的 MP4，按平台分目录存放</span></el-divider>
          <el-form-item v-for="p in videoPlatforms" :key="p.key" :label="p.label">
            <el-input v-model="videoDirs[p.key]" :placeholder="`默认 ${p.key}/（留空恢复默认）`" clearable style="width:calc(100% - 210px)">
              <template #append>
                <el-button @click="openNativePicker(p.key)"><el-icon><Monitor /></el-icon> 系统选择…</el-button>
                <el-button @click="openPicker(p.key)"><el-icon><FolderOpened /></el-icon> 网页浏览…</el-button>
              </template>
            </el-input>
            <div>
              <el-button size="small" type="primary" :loading="savingVideoStore" @click="saveVideoDirs" style="margin-top:6px">保存视频目录（即时生效）</el-button>
              <el-button size="small" @click="restoreVideoDir(p.key)">恢复默认</el-button>
              <el-tag size="small" type="info" style="margin-left:8px">当前生效：{{ videoStore[p.key] || `video/${p.key}` }}</el-tag>
            </div>
          </el-form-item>
          <el-form-item label="历史迁移">
            <el-button :loading="migrating" @click="migrateVideos">把旧目录的历史视频迁到新平台目录</el-button>
            <div class="tip">只移动不删除：扫描旧位置（data/videos、data/library）的 MP4 按平台归入 video/{douyin|bilibili|youtube}，同名自动去重；识别不了平台的会跳过并说明</div>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- 0.1：全部产物路径一览（10 项可见可设 + 大小统计） -->
      <el-card style="margin-top:16px">
        <template #header>
          <b>产物路径一览（所有文件都在这些位置）</b>
          <HelpDot text="软件产生的所有文件都在这 10 个位置：路径、占用大小一目了然，可逐项自定义或一键清理缓存。" />
          <el-button size="small" style="float:right" @click="loadStoragePaths">刷新大小</el-button>
        </template>
        <el-table :data="storageItems" size="small" border>
          <el-table-column label="产物" width="170">
            <template #default="{ row }">
              <div class="path-label">{{ row.label }}</div>
              <div class="tip path-desc">{{ row.desc }}</div>
            </template>
          </el-table-column>
          <el-table-column label="当前路径" min-width="220">
            <template #default="{ row }">
              <el-tooltip :content="row.path" placement="top">
                <span class="path-text">{{ row.path }}</span>
              </el-tooltip>
              <el-tag v-if="row.is_custom" size="small" type="warning" style="margin-left:6px">自定义</el-tag>
              <div v-if="row.sync_warning" class="tip" style="color:var(--vkb-warn);font-size:12px">注意：{{ row.sync_warning }}</div>
            </template>
          </el-table-column>
          <el-table-column label="占用" width="110">
            <template #default="{ row }">
              {{ formatSize(row.size_bytes) }}
              <div class="tip" style="font-size:12px">{{ row.size_files }} 个文件{{ row.size_truncated ? '（超限截断）' : '' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="250">
            <template #default="{ row }">
              <template v-if="editablePath(row.key)">
                <el-input v-model="row.custom_value" :placeholder="`默认：${row.default_path}`" clearable size="small" style="width:120px" />
                <!-- BUG-14（20261129 拍板）：每行「选择目录…」——系统文件夹选择框回填 -->
                <el-button size="small" style="margin-left:4px" @click="pickStoragePath(row)">选择目录…</el-button>
                <el-button size="small" type="primary" style="margin-left:4px" @click="saveStoragePath(row)">保存</el-button>
                <el-button size="small" @click="restoreStoragePath(row)">恢复默认</el-button>
              </template>
              <span v-else class="tip">在上方「路径与存储」修改</span>
            </template>
          </el-table-column>
        </el-table>
        <div class="tip" style="margin-top:8px">
          导出/日志/封面/ASR 模型/临时文件/缓存可独立自定义（留空恢复默认）；保存<b>即时生效</b>。
          临时文件是转写用的中间视频，用完即删、启动自动清理孤儿——放在视频目录的 <b>_temp/</b> 下便于统一管理。
          <b>缓存</b>是 yt-dlp 元数据/分词等可再生数据（删了自动重建）——堆多了可到「数据与备份 → 清理工具」一键释放。
        </div>
      </el-card>

      <!-- 3.1/3.4 MCP 工具集 + v1.5 零摩擦入库 -->
      <el-card style="margin-top:16px">
        <template #header><b>对外集成（MCP / 零摩擦入库）</b><HelpDot text="把本项目开放给你的 AI 助手（如 Claude Code），或生成浏览器书签一键入库。连接令牌只存在本机，可随时轮换。" /></template>
        <el-form label-width="170px" class="settings-form">
          <el-divider content-position="left"><b>MCP 工具集</b><span class="grp-note">agent 即插即用；连接令牌只存本机</span></el-divider>
          <el-form-item label="连接令牌">
            <el-tag v-if="mcpStat.token_set" size="small" type="success">已配置 {{ mcpStat.token_masked }}</el-tag>
            <el-tag v-else size="small" type="info">未配置（HTTP 通道不开放）</el-tag>
            <el-button size="small" style="margin-left:8px" @click="genMcpToken">生成新令牌</el-button>
            <el-button size="small" style="margin-left:8px" @click="copyMcpToken">复制令牌</el-button>
            <el-button size="small" style="margin-left:8px" @click="copyMcpConfig">一键复制 MCP 配置</el-button>
            <div class="tip" style="width:100%">
              stdio：<code>python -m mcp_server.server</code>｜HTTP：<code>--http --port 8766</code>
              （Authorization: Bearer 令牌）。pi agent/Claude Code 插上即用；「一键复制」直接拿客户端配置 JSON
            </div>
          </el-form-item>
          <el-form-item label="危险工具">
            <el-switch v-model="mcpDangerous" @change="saveMcpDangerous" />
            <span class="tip" style="margin-left:8px">管 MCP 远端通道（pi agent/Claude Code 等外部助手）：删除/标垃圾等默认禁用；开启后每次操作仍需一次性确认令牌（服务端拦截）。内嵌懒人助手的权限由下方「懒人助手权限」三档独立管控。</span>
          </el-form-item>
          <el-form-item label="懒人助手权限">
            <div style="width:100%">
              <el-radio-group v-model="agentPermMode" @change="saveAgentPermMode">
                <div style="margin:2px 0">
                  <el-radio value="strict"><AppIcon name="Lock" :size="16" class="radio-ic" /> 严格（改动就问）</el-radio>
                  <div class="tip" style="margin-left:24px">每一步写操作（含采集/归类/调设置）都弹窗请你确认——最稳，共享电脑/谨慎用户选这个</div>
                </div>
                <div style="margin:2px 0">
                  <el-radio value="standard"><AppIcon name="Scale" :size="16" class="radio-ic" /> 标准（高风险才问）</el-radio>
                  <div class="tip" style="margin-left:24px">日常操作自动执行；删除/清库/改密码等危险操作才弹窗问你——推荐</div>
                </div>
                <div style="margin:2px 0">
                  <el-radio value="auto"><AppIcon name="Zap" :size="16" class="radio-ic" /> 完全放行</el-radio>
                  <div class="tip" style="margin-left:24px">全部自动执行不再询问——风险自担，仅建议私人电脑；所有操作留审计记录并在对话中明示「已自动执行」</div>
                </div>
              </el-radio-group>
              <div class="tip" style="width:100%;margin-top:4px">三档都不会把确认令牌交给 AI——确认永远由你在界面点按钮完成（防提示注入冒领执行权）。</div>
            </div>
          </el-form-item>
          <el-divider content-position="left"><b>零摩擦入库入口</b><span class="grp-note">浏览器书签一键入库</span></el-divider>
          <el-form-item>
            <template #label><span class="bookmark-label">书签口令</span></template>
            <div class="bookmark-row">
              <el-button @click="genInboxToken" :loading="inboxLoading">生成/轮换口令</el-button>
              <el-button v-if="inboxBookmark" @click="copyBookmark">复制书签脚本</el-button>
            </div>
            <div class="tip" style="width:100%">
              生成后把下方「书签脚本」拖到浏览器书签栏；在抖音/B站/YouTube 视频页点它，
              即可一键入库（本地确认页）。口令只存在本机，可随时轮换。
            </div>
            <div v-if="inboxBookmark" class="bookmark-box">{{ inboxBookmark }}</div>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- 可视化目录选择弹窗（图3） -->
      <el-dialog v-model="pickerVisible" title="选择文件夹" width="520px">
        <div class="picker-path"><AppIcon name="MapPin" :size="16" class="radio-ic" /> {{ pickerCurrent || '此电脑' }}</div>
        <div class="picker-list">
          <div v-if="pickerParent" class="picker-item" @click="browseTo(pickerParent)">
            <el-icon><Back /></el-icon> 返回上级
          </div>
          <div v-for="d in pickerDirs" :key="d" class="picker-item" @click="browseTo(d)">
            <el-icon><Folder /></el-icon> {{ d.split(/[\\/]/).pop() || d }}
          </div>
          <el-empty v-if="!pickerDirs.length" description="该目录下没有子文件夹" :image-size="60" />
        </div>
        <template #footer>
          <el-button @click="pickerVisible = false">取消</el-button>
          <el-button type="primary" @click="pickCurrent">选择当前目录</el-button>
        </template>
      </el-dialog>
</template>

<script setup lang="ts">
/** SettingsAdvancedTab：设置页「高级」tab（自 SettingsView.vue 拆分——模板原文逐字搬入零改动，
 *  标识符从 useSettingsState() 单例解构平铺，保证模板裸标识符在 setup 作用域可见）。 */
import HelpDot from '../../components/HelpDot.vue'
import AppIcon from '../../components/AppIcon.vue'
import { useSettingsState } from './useSettings'

const state = useSettingsState() as Record<string, any>
const s = state.s // 设置表单 reactive（模板 s.xxx 访问；对应原 SettingsView 的 const s）
const {
  advForm, agentPermMode, browseTo, collectAuto,
  commentsCfg, copyBookmark, copyMcpConfig, copyMcpToken,
  dailyLimit, dataRoot, delayMax, delayMin,
  editablePath, externalDetails, externalResult, formatSize,
  genInboxToken, genMcpToken, ghEnabled, inboxBookmark,
  inboxLoading, loadStoragePaths, mcpDangerous, mcpStat,
  migrateVideos, migrating, newDataRoot, openNativePicker,
  openPicker, pickCurrent, pickStoragePath, pickerCurrent, pickerDirs,
  pickerParent, pickerVisible, probingExternal, restoreDefaults,
  restoreStoragePath, restoreVideoDir, save, saveAgentPermMode,
  saveCollectSection, saveDataRoot, saveMcpDangerous, saveStoragePath,
  saveVideoDirs, saving, savingCollectSection, savingRoot,
  savingVideoStore, srcBili, srcCard, srcDouyin,
  srcLocal, staleDays, storageItems, testExternal,
  topN, videoDirs, videoPlatforms, videoPolicy,
  videoQuality, videoStore, w, webSearch,
  weightSum
} = state as any
</script>

<style scoped>
/* label 加宽让「max_tokens（推荐 2048）」完整展示（图2 截断修复） */
.settings-form :deep(.el-form-item__label) { width: 170px; }
.settings-form { max-width: 760px; }
/* .tip 已收编至 ep-override.css 全局 */
.radio-ic { margin-right: 4px; vertical-align: -3px; }
/* 目录选择弹窗（图3） */
.picker-path { background: var(--vkb-bg-page); padding: 10px 14px; border-radius: 8px; font-size: 13px; margin-bottom: 12px;
  word-break: break-all; }
.picker-list { max-height: 340px; overflow-y: auto; }
.picker-item { display: flex; align-items: center; gap: 8px; padding: 10px 12px; border-radius: 8px;
  cursor: pointer; font-size: 14px; }
.picker-item:hover { background: var(--vkb-primary-soft); color: var(--vkb-primary); }
/* 产物路径一览：表格内文字防截断（多行展示 + 路径省略号悬浮看全文） */
.path-label { white-space: normal; }
.path-desc { white-space: normal; font-size: 12px; line-height: 1.4; margin-top: 2px; }
.path-text { display: inline-block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
/* 修3：书签口令 label 与按钮垂直对齐 */
/* 修3：书签口令 label 与按钮行对齐——label 顶部对齐 + 微调 */
.bookmark-label { display: block; padding-top: 6px; }  /* 与 el-button 垂直居中行对齐 */
.bookmark-row { display: flex; gap: 8px; align-items: center; }
/* 修3：书签口令所在 form-item 顶部对齐 */
.settings-form .el-form-item:has(.bookmark-row) { align-items: flex-start; }
/* 审查#C：__label 是 EP 内部元素 scoped 必须 :deep 才命中（旧规则静默失效；label 对齐由 .bookmark-label 兜底） */
.settings-form .el-form-item:has(.bookmark-row) :deep(.el-form-item__label) { padding-top: 6px; }
/* 零摩擦入库书签脚本展示框 */
.bookmark-box { width: 100%; margin-top: 8px; padding: 10px; background: var(--vkb-bg-page); border: 1px solid var(--vkb-line);
  border-radius: 8px; font-family: Consolas, monospace; font-size: 12px; word-break: break-all; }
</style>
