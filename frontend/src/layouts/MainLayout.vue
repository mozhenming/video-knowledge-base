<template>
  <el-container class="layout">
    <!-- 侧边导航：logo 用鲸鱼娘吃饭版瓦片（DESIGN.md §19）；菜单分 3 组 + 设置沉底（样张 07A 修复方向） -->
    <el-aside width="210px" class="aside">
      <div class="logo">
        <img :src="logoEat" alt="视频知识库" width="28" height="28" />
        <span>视频知识库</span>
      </div>
      <el-menu :key="active" :default-active="active" router class="menu">
        <div class="menu-group-title">浏览</div>
        <el-menu-item index="/dashboard"><el-icon><Odometer /></el-icon><span>概览</span></el-menu-item>
        <el-menu-item index="/projects"><el-icon><FolderOpened /></el-icon><span>采集项目</span></el-menu-item>
        <el-menu-item index="/folders"><el-icon><Files /></el-icon><span>分类文件夹</span></el-menu-item>
        <div class="menu-group-title">知识</div>
        <el-menu-item index="/docs"><el-icon><Document /></el-icon><span>知识库文档</span></el-menu-item>
        <el-menu-item index="/qa"><el-icon><ChatDotSquare /></el-icon><span>知识库问答</span></el-menu-item>
        <el-menu-item index="/study"><el-icon><Notebook /></el-icon><span>学习</span></el-menu-item>
        <el-menu-item index="/graph"><el-icon><Share /></el-icon><span>知识图谱</span></el-menu-item>
        <div class="menu-group-title">工具</div>
        <el-menu-item index="/agent"><el-icon><MagicStick /></el-icon><span>懒人助手</span></el-menu-item>
        <el-menu-item index="/search"><el-icon><Search /></el-icon><span>智能搜索</span></el-menu-item>
        <el-menu-item index="/stats"><el-icon><DataAnalysis /></el-icon><span>状态与审计</span></el-menu-item>
        <div class="menu-group-title">设置</div>
        <el-menu-item index="/settings" class="menu-item-last"><el-icon><Setting /></el-icon><span>设置</span></el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="header">
        <div class="header-title">{{ title }}</div>
        <div class="header-right">
          <!-- U3（P1-9）：进行中任务常驻可见（点击跳概览；已在概览页则滚动定位到任务列表）；
               加载图标换 AppIcon（回执 05A 清单） -->
          <el-button v-if="activeTasks > 0" size="small" type="warning" plain class="running-btn" @click="goDashboardTasks">
            <AppIcon name="LoaderCircle" :size="16" class="running-icon" />
            <span>进行中任务 {{ activeTasks }}</span>
          </el-button>
          <!-- v5 bug1：模式开关从全局顶栏移除——只在分类文件夹/概览页出现 -->
          <el-button size="small" @click="$router.push('/help')">使用帮助</el-button>
          <el-button size="small" @click="$router.push('/wizard')">使用向导</el-button>
          <el-button size="small" type="primary" plain @click="logout">退出登录</el-button>
        </div>
      </el-header>
      <!-- 0.3：Cookie 过期强提示横幅（全站顶部，启动校验后 10 秒内可见）；
           12D=A el-alert 修复版——高度自适应样式在 ep-override.css 集中管理 -->
      <el-alert v-if="cookieAlert && !bannerDismissed" type="error" :closable="true" show-icon class="cookie-banner"
        :title="cookieAlert" @close="dismissBanner">
        <template #default>
          <el-button size="small" type="danger" plain @click="$router.push('/settings')">去设置重新获取</el-button>
          <el-button size="small" text @click="dismissBanner">本次登录不再提示</el-button>
        </template>
      </el-alert>
      <el-main class="main">
        <!-- R4.4 P1-4：按 fullPath 重建路由组件——同组件换路由参数（如 /projects/1 → /projects/7）
             此前被 Vue 复用、onMounted 不重跑，watch 里 projectId 又是 setup 期常量，页面停留旧数据 -->
        <router-view :key="route.fullPath" />
      </el-main>
    </el-container>
    <!-- 合规知情弹窗：首次配置 Cookie 前必须确认（PRD 5.1） -->
    <ComplianceDialog v-model="showCompliance" />
  </el-container>
</template>

<script setup lang="ts">
/**
 * 主布局：侧边导航 + 顶栏 + 内容区。
 * 合规知情弹窗在此挂载：未同意前禁用采集相关入口（PRD 5.1 风险提示）。
 * v1.8.5 UI 治理：侧栏 logo 换鲸鱼娘吃饭版、菜单分 3 组、加载图标换 AppIcon、
 * EP 全局覆盖迁 styles/ep-override.css、删死代码 localStorage('vkb_logged')。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { resetAuthCache } from '../router'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import ComplianceDialog from '../components/ComplianceDialog.vue'
import AppIcon from '../components/AppIcon.vue'
import logoEat from '@/assets/brand/logo-eat-28.png'

const route = useRoute()
const router = useRouter()
const active = computed(() => '/' + (route.path.split('/')[1] || 'dashboard'))
// 页面标题映射（简单直观，改路由时同步维护）
const TITLES: Record<string, string> = {
  '/dashboard': '概览与任务', '/projects': '采集项目', '/folders': '分类文件夹',
  '/docs': '知识库文档', '/qa': '知识库问答', '/agent': '懒人助手', '/search': '智能搜索',
  '/settings': '设置', '/stats': '状态与审计', '/graph': '知识图谱',
  // 报告#14：学习页此前回退显示产品名——补路由标题（1.5.1 #21）
  '/study': '学习', '/help': '使用帮助',
}
const title = computed(() => TITLES[active.value] || '视频收藏夹知识库管理器')

// 合规弹窗控制
const showCompliance = ref(false)
const activeTasks = ref(0)  // U3：进行中任务数

// 0.3：Cookie 过期强提示横幅（读 /accounts/health，60 秒轮询）
// 用户意见2：关闭后本次登录不再弹出——dismissed 闸门阻断轮询重写
const cookieAlert = ref('')
const bannerDismissed = ref(false)
function dismissBanner() {
  bannerDismissed.value = true
  cookieAlert.value = ''
}
async function checkCookieHealth() {
  try {
    const res: any = await request.get('/accounts/health', { headers: { 'X-Quiet': '1' } })
    // U3：顺带拉进行中任务数（running/partial）给顶栏徽标
    request.get('/tasks', { headers: { 'X-Quiet': '1' } }).then((tr: any) => {
      activeTasks.value = (tr?.data || []).filter((t: any) => ['running', 'partial', 'paused'].includes(t.status)).length
    }).catch(() => {})
    if (bannerDismissed.value) return  // 已关闭：不再弹出
    const h = res?.data || {}
    const expired = Object.entries(h)
      .filter(([, v]: any) => v.configured && v.status === 'invalid')
      .map(([k]) => (k === 'douyin' ? '抖音' : 'B站'))
    cookieAlert.value = expired.length ? `${expired.join('、')}登录态已过期——收藏夹采集将失败，请重新获取` : ''
  } catch { /* 健康检查失败不打扰 */ }
}

onMounted(async () => {
  try {
    const res: any = await request.get('/consent')
    if (!res.data.accepted) showCompliance.value = true
  } catch { /* 忽略 */ }
  checkCookieHealth()
  // 复审修：interval 存量+卸载清理——旧版登出→登录每次泄漏一个 60s 轮询
  healthTimer = setInterval(checkCookieHealth, 60000)
})

let healthTimer: any = null
onUnmounted(() => { if (healthTimer) { clearInterval(healthTimer); healthTimer = null } })

async function logout() {
  const res: any = await request.post('/auth/logout').catch(() => null)
  // 报告#3：免密开启时退出会被 LoginView 的自动登录立刻登回——写一次性登出标记，
  // LoginView 检测到近期登出则本次跳过自动登录，让用户真正停在登录页
  sessionStorage.setItem('vkb_logout_at', String(Date.now()))
  // P2 修（20261118）：清 ensureAuth 15 秒缓存——否则登出后 15 秒内受保护路由
  // 仍按缓存放行（未登录可达全部页面）
  resetAuthCache()
  // 体验修（20261118）：免密开启时明确告知（后端已带提示语），不再「静默弹回」
  if (res?.data?.auto_login_enabled) {
    ElMessage.warning(res.msg || '免密登录开启中，退出后将自动重新进入；共享电脑请先到设置关闭免密')
  }
  router.push('/login')
}

// 报告#17=报告#28（顶栏横幅）：已在概览页时点击「进行中任务」此前是同路由空导航无感知——滚动定位到近期任务
function goDashboardTasks() {
  const to = '/dashboard'
  if (route.path === to) {
    document.querySelector('#recent-tasks')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } else {
    router.push(to)
  }
}
</script>

<style scoped>
/* ============ 布局私有样式（EP 全局覆盖已迁 styles/ep-override.css） ============ */
.layout { height: 100vh; }
.aside { background: var(--vkb-surface); border-right: 1px solid var(--vkb-line); overflow-y: auto; scrollbar-width: none; -ms-overflow-style: none; }
.aside::-webkit-scrollbar { display: none; }  /* 去掉滚动条（用户意见1） */
.logo { display: flex; align-items: center; gap: 9px; padding: 12px 16px; font-weight: 600; font-size: 15px; color: var(--vkb-text-1); }
.logo img { border-radius: 7px; flex-shrink: 0; }
.menu { border-right: none; }
.menu .el-menu-item { margin: 2px 8px; border-radius: 8px; height: 38px; line-height: 38px; }  /* 紧凑化：去滚动条配套 */
/* 导航分组标题（样张 07A）：字色比菜单项深、加粗、小号、带字距——清晰可辨（意见 07A 修复「太淡」） */
.menu-group-title {
  padding: 10px 18px 1px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--vkb-text-2);
  user-select: none;
  cursor: default;
}
.menu-group-title:first-child { padding-top: 6px; }
.menu-item-last { margin-bottom: 16px; }
.header { display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--vkb-line-2);
  background: var(--vkb-surface); padding: 0 28px; }
.header-title { font-weight: 600; font-size: 15px; color: var(--vkb-text-1); }
.header-right { display: flex; align-items: center; gap: 10px; }
/* 进行中任务按钮：图标与文字间距（加载图标已换 AppIcon） */
.running-btn { display: inline-flex; align-items: center; gap: 6px; }
.running-icon { animation: running-spin 1.6s linear infinite; }
@keyframes running-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .running-icon { animation: none; } }
/* 内容区：页面底用令牌（20261119 明度修正值） */
.main { background: var(--vkb-bg-page); overflow-y: auto; overflow-x: hidden; padding: 24px 28px 40px; } /* 07A：页面级不出横向滚动条（表格内部滚动不受影响） */
</style>
