<template>
  <!-- 使用帮助（v4 条8）：小白友好、纯静态内容（不引 md 渲染库——离线可用、构建轻） -->
  <div class="help-page">
    <el-card>
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b style="font-size:18px">使用帮助（新手 10 分钟上手）</b>
          <el-button size="small" @click="$router.back()">← 返回</el-button>
        </div>
      </template>

      <el-alert type="info" :closable="false" style="margin-bottom:16px"
        title="本系统把抖音收藏视频变成可检索、可问答的知识库。全程只用浏览器，无需命令行。" />

      <!-- 顶部步骤导航 -->
      <el-steps :active="6" align-center finish-status="success" style="margin-bottom:20px">
        <el-step title="① 登录" /><el-step title="② 配模型" /><el-step title="③ 配 Cookie" />
        <el-step title="④ 采集" /><el-step title="⑤ 分类" /><el-step title="⑥ 问答/搜索" />
      </el-steps>

      <div class="help-section" v-for="s in sections" :key="s.title">
        <h3 class="help-h3"><AppIcon :name="(s.icon as any)" :size="20" /> {{ s.title }}</h3>
        <div v-html="s.html"></div>
      </div>

      <!-- 10J·A 平铺键帽表：让用户发现有键盘操作（只列真实存在的键位，不发明） -->
      <div class="help-section">
        <h3 class="help-h3"><AppIcon name="Command" :size="20" /> 键盘操作</h3>
        <div class="kbd-table">
          <div class="kbd-row"><span><span class="kbd">Enter</span></span><span>登录框里直接提交登录；表单里的确认按钮也能用回车触发。</span></div>
          <div class="kbd-row"><span><span class="kbd">Esc</span></span><span>关闭当前弹窗 / 抽屉，焦点回到触发按钮。</span></div>
          <div class="kbd-row"><span><span class="kbd">Enter</span></span><span>问答输入框：回车直接发送；需要换行内容可先在别处写好粘贴进来。</span></div>
          <div class="kbd-row"><span><span class="kbd">Tab</span></span><span>在表单项之间移动；焦点环会告诉你当前在哪。</span></div>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import AppIcon from '../components/AppIcon.vue'
/**
 * 帮助页（v4 条8）：分节图文说明，小白能自助上手。
 * 内容为静态字符串（v-html 渲染简结构标签）——避免引入 markdown 库。
 */
const sections = [
  {
    icon: 'KeyRound', title: '第 1 步：登录',
    html: '<p>默认账号 <b>admin</b> / 密码 <b>admin123</b>。登录后建议到「设置 → 账户与安全」修改密码并设置<b>密保问题</b>（忘记密码时用）。私人电脑可开启「免密登录」。</p>',
  },
  {
    icon: 'Bot', title: '第 2 步：配置大模型（也可以先跳过）',
    html: '<p>到「设置 → 模型相关」：<b>选一个「参数模板」</b>（小米 MiMo / DeepSeek / Kimi / 通义 / 本地 Ollama）→ 填入你的 API Key → 点「保存并测试连接」。</p>' +
      '<p>提示：不配模型也能用：采集、看板、分类、导出全部正常；只有 AI 自动填写、问答、体检会提示「请先配置模型」。</p>',
  },
  {
    icon: 'Cookie', title: '第 3 步：配置抖音登录态（Cookie）——四种方式任选',
    html: '<p><b>方式一「自动读取」（推荐）</b>：点按钮后会弹出浏览器窗口自动获取 Cookie。要求该浏览器登录过抖音网页版。</p>' +
      '<p><b>方式二「一键脚本」（最简单）</b>：① 复制按钮给的一行小脚本 ② 在抖音网页版按 F12 → 点「控制台/Console」→ 粘贴回车 ③ 回来点「保存」。脚本会自动把 Cookie 复制到剪贴板。</p>' +
      '<p><b>方式三「智能粘贴」</b>：F12 → Network → 点任意请求 → 复制 Request Headers 整段粘进来，系统自动识别 Cookie。</p>' +
      '<p><b>方式四：不配 Cookie</b>——在概览页「单条入库」粘贴视频链接，公开视频可直接入库（注意：<b>整夹采集必须 Cookie</b>：收藏夹/喜欢列表是你的私有数据，抖音要求登录）。</p>' +
      '<p>提示：校验失败会提示具体原因（缺凭证/已过期/网络/风控），照提示处理即可。Cookie 加密保存在本机，绝不外发。</p>',
  },
  {
    icon: 'Download', title: '第 4 步：首次采集',
    html: '<p>概览页「发起采集」→ 点「加载列表」选收藏夹 → 选处理级别：</p>' +
      '<p>· <b>仅身份证（0 token）</b>：只存标题/封面/链接，不花钱（推荐先用这档）</p>' +
      '<p>· <b>+AI 自动填写</b>：自动生成关键词/摘要/分类建议（消耗少量 token）</p>' +
      '<p>· <b>+入知识库</b>：再向量化，之后可被问答检索</p>' +
      '<p><b>注意：顶栏「演示模式」时不发起真实采集</b>——切到「正式模式」再采。</p>',
  },
  {
    icon: 'FolderOpen', title: '第 5 步：分类管理',
    html: '<p>「分类文件夹」页：树上可新建/改名/拖拽/合并/删除；悬停有「在资源管理器打开」按钮可打开本地文件夹（正式模式才创建实体文件夹）。</p>' +
      '<p><b>分类体检</b>按钮：让 AI 检查分类是否合理并给调整建议（会提示约耗多少 token，手动触发）。</p>' +
      '<p><b>演示模式 vs 正式模式</b>（顶栏切换）：演示模式随便改分类不会动你的真实文件夹；正式模式一切真实生效，演示资料默认隐藏（筛选里可勾「显示演示资料」）。「设置 → 数据与备份」可一键清除演示资料。</p>',
  },
  {
    icon: 'MessageCircle', title: '第 6 步：问答与搜索',
    html: '<p><b>知识库问答</b>：「我收藏过 XX 吗」找回视频；「XX 怎么实现」基于收藏内容作答（标注 [知识库] 来源可点击跳转）。</p>' +
      '<p>· <b>深度思考</b>开关：复杂问题开（回答更严谨更慢）</p>' +
      '<p>· <b>知识扩展</b>开关：关=严格只用知识库；开=知识库为主+模型知识为辅（每段标注 [知识库] / [AI补充]）</p>' +
      '<p>· 未收录时三选项：转搜索 / 开启知识扩展重答 / 记录待补清单（右侧可编辑/删除/标记已解决）</p>' +
      '<p><b>智能搜索</b>：模糊描述需求 → AI 澄清追问（最多 5 问，可跳过）→ 多方向搜索 → 四维打分 → 对比导出 → 一键入库。</p>' +
      '<p>· <b>联网增强</b>（搜索页右上设置按钮）：可调视频/联网条数、勾选平台、开关 GitHub 项目搜索；结果顶部是 AI 综合答案（[V]视频/[W]网页/[G]开源项目角标），下方分区列候选。需在设置→高级配置联网 Key（不配也能用免费源）。</p>' +
      '<p><b>视频身份证</b>：详情抽屉的「要素说明」恒有内容（AI 生成 > 官方总结 > 系统整理，徽标标注来源）；AI 增强后的摘要是「首行概述+分点知识点」结构，可直接支撑知识库检索。</p>' +
      '<p><b>知识页</b>：分类文件夹页可编译 LLM Wiki——综述+内容目录+来源清单，兼作文件夹地图（人能看懂、AI 能定位）。</p>',
  },
  {
    icon: 'Compass', title: '能力边界（哪些能做/哪些不能）',
    html: '<p><b>能做</b>：抖音/B站/YouTube 视频与图文入库→AI 摘要与问答（引用可跳转）→学习卡与复习→智能搜索跨平台找新视频→知识文档导出（Obsidian 兼容）→数据备份恢复→全部本地/可选云服务。</p>' +
      '<p><b>边界</b>：</p>' +
      '<p>· <b>手机 ŠŠ 口令</b>只有抖音 App 能识别——网页端请用「分享→复制链接」拿短链，或复制 article 网页链接</p>' +
      '<p>· <b>整夹采集必须登录态</b>（收藏夹是私有数据）；公开单视频可免登录</p>' +
      '<p>· <b>附图问答</b>需要全模态模型（如 MiMo 全模态）；纯文本模型会自动降级为文字回答</p>' +
      '<p>· <b>图集作品</b>无语音可转写——文案来自正文与配图 vision 分析（需配置模型）</p>' +
      '<p>· <b>YouTube</b> 需要代理可达；B站清晰度受登录态影响（无 Cookie 上限 480P）</p>' +
      '<p>· <b>云服务</b>（云 ASR/联网搜索/Embedding）按你配置的厂商计费；本地模型零费用零外网</p>' +
      '<p>· 本工具仅采集<b>本人账号有权访问</b>的内容，只读不写、不商用、不二次分发（合规须知）</p>',
  },
  {
    icon: 'CircleHelp', title: '常见问题',
    html: '<p><b>Q：Cookie 总是抓不到？</b>：新 Chrome 加密限制所致。用「一键脚本」方式几乎必成。</p>' +
      '<p><b>Q：AI 功能提示未配置？</b>到设置页配模型；不配也能用其他全部功能。</p>' +
      '<p><b>Q：保存时提示向量写入失败？</b>业务数据已保存，点「重建向量」重试即可。</p>' +
      '<p><b>Q：数据存在哪？</b>「设置 → 高级 → 路径与存储」显示完整路径（默认项目内 data/），可改自定义目录。</p>' +
      '<p><b>Q：token 花了多少？</b>「状态与审计」页有按模型分类的用量面板。</p>',
  },
]
</script>

<style scoped>
.help-page { max-width: 900px; margin: 0 auto; }
.help-section h3 { margin: 22px 0 8px; font-size: 15px; color: var(--vkb-text-1); }
.help-section :deep(p) { margin: 6px 0; line-height: 1.8; color: var(--vkb-text-2); font-size: 13px; }
.help-section :deep(b) { color: var(--vkb-text-1); }
</style>

<style scoped>
.help-h3 { display: flex; align-items: center; gap: 8px; }
/* 10J·A 键帽表：两列、按使用频率排、每条一句人话 */
.kbd-table { display: grid; grid-template-columns: 1fr; gap: 6px; margin-top: 6px; }
.kbd-row { display: grid; grid-template-columns: 220px 1fr; gap: 12px; align-items: center; font-size: 13px; color: var(--vkb-text-2); }
.kbd-row > span:first-child { display: flex; gap: 4px; align-items: center; }
</style>
