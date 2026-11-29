/**
 * 路由（hash 模式 —— Flask 静态托管免 fallback 配置）
 *
 * 鉴权（bug3 修复）：不再只看 localStorage 标记（残留标记会让人跳过登录），
 * 进入受保护页面前先向后端校验真实会话（/auth/me），401 一律去登录页。
 */
import { createRouter, createWebHashHistory } from 'vue-router'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/login', component: () => import('../views/LoginView.vue'), meta: { public: true } },
    { path: '/', component: () => import('../layouts/MainLayout.vue'), redirect: '/dashboard',
      children: [
        { path: 'dashboard', component: () => import('../views/DashboardView.vue') },
        { path: 'projects', component: () => import('../views/ProjectsView.vue') },
        { path: 'projects/:id', component: () => import('../views/ProjectDetailView.vue') },
        { path: 'folders', component: () => import('../views/FoldersView.vue') },
        { path: 'docs', component: () => import('../views/DocsView.vue') },
        { path: 'qa', component: () => import('../views/QAView.vue') },
        { path: 'agent', component: () => import('../views/AgentView.vue') },
        { path: 'search', component: () => import('../views/SearchView.vue') },
        { path: 'study', component: () => import('../views/StudyView.vue') },
        { path: 'graph', component: () => import('../views/GraphView.vue') },
        { path: 'settings', component: () => import('../views/SettingsView.vue') },
        { path: 'stats', component: () => import('../views/StatsView.vue') },
        { path: 'help', component: () => import('../views/HelpView.vue') },
      ],
    },
    { path: '/wizard', component: () => import('../views/WizardView.vue') },
    // 10I·A 错误页：路由未命中兜底（大数字错误码 + 发生了什么/现在能做什么）
    { path: '/:pathMatch(.*)*', component: () => import('../views/NotFoundView.vue'), meta: { public: true } },
  ],
})

// 后端真实会话校验（缓存 15 秒内不重复请求，避免同页面多次跳转）
let authCheckedAt = 0
let authOk = false

async function ensureAuth(): Promise<boolean> {
  const now = Date.now()
  if (now - authCheckedAt < 15000) return authOk
  try {
    const res: any = await fetch('/api/auth/me', { credentials: 'include' })
    if (res.status === 200) {
      const body = await res.json()
      authOk = body?.code === 0
    } else {
      authOk = false
    }
  } catch {
    authOk = false
  }
  authCheckedAt = now
  return authOk
}

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  const ok = await ensureAuth()
  if (!ok) {
    localStorage.removeItem('vkb_logged') // 清残留标记
    return '/login'
  }
  return true
})

/** 登录成功后调用：清鉴权缓存，让跳转立即重新校验会话 */
export function resetAuthCache() {
  authCheckedAt = 0
}

export default router
