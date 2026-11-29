<template>
  <div class="login-page hero-glow bg-mesh grain">
    <!-- 01E·B 极光双球：登录页专属，全站唯一整块动的背景（特效预算 #2） -->
    <div class="aurora" aria-hidden="true"><i class="a1" /><i class="a2" /></div>
    <div class="login-card">
      <div class="login-title">
        <img :src="logoEat" alt="视频知识库" width="64" height="64" class="login-logo" />
        <h2>视频收藏夹知识库管理器</h2>
        <p>本地单机部署 · 数据不出本机</p>
      </div>
      <el-form :model="form" @submit.prevent="doLogin">
        <el-form-item>
          <el-input v-model="form.username" placeholder="用户名（默认 admin）" size="large" autocomplete="username" />
        </el-form-item>
        <el-form-item>
          <el-input v-model="form.password" type="password" placeholder="密码（默认 admin123）" size="large" show-password autocomplete="current-password" @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) doLogin() }" />
        </el-form-item>
        <el-button type="primary" size="large" class="login-btn" :loading="loading" :disabled="lockLeft > 0" @click="doLogin">
          {{ lockLeft > 0 ? `账号已锁定（${lockLeft} 秒后可重试）` : '登 录' }}
        </el-button>
      </el-form>
      <div class="login-tip">
        默认账号 admin / admin123，登录后请在「设置」中修改密码
        <div style="margin-top:8px">
          <el-button text type="primary" size="small" @click="openForgot">忘记密码？</el-button>
        </div>
      </div>
    </div>

    <!-- 02D·B 玻璃浮条（彩底之上才成立）；版本号不在此显示——真源在后端，页内看 VersionBadge -->
    <div class="glass-chip login-ver">
      <span>本地单机部署 · 数据不出本机</span>
    </div>

    <!-- 忘记密码（v2 建议4）：密保问题验证后重置 -->
    <el-dialog v-model="forgotVisible" title="通过密保问题重置密码" width="420px">
      <el-form label-width="90px">
        <el-form-item label="密保问题">
          <el-input :model-value="fq" readonly />
        </el-form-item>
        <el-form-item label="密保答案">
          <el-input v-model="fa" placeholder="不区分大小写" />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="fnew" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="forgotVisible = false">取消</el-button>
        <el-button type="primary" :loading="resetting" @click="doReset">重置密码</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 登录页：本地账号密码登录 + 忘记密码（密保） + 免密自动进入（v2 建议4）。
 * v1.8.5 第二轮样张落地（DESIGN.md §16.1）：
 * 01F·B 双色柔和网格渐变底 + 01B·B 双层双点光晕（.hero-glow）+ 01E·B 极光双球（特效预算 #2）
 * + 01G·A 颗粒噪点（.grain，5.5% 消塑料感）+ 02D·B 玻璃版本浮条 + 白卡入场 320ms（#3）
 * + 意见 09A 登录卡放大 1/4（500→625px）。登录/免密/密保/锁定逻辑逐字保留。
 */
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import { resetAuthCache } from '../router'
import logoEat from '@/assets/brand/logo-eat-64.png'
const router = useRouter()
const form = reactive({ username: 'admin', password: '' })
const loading = ref(false)
// 0.5 密码策略：登录锁定倒计时（秒，0=未锁定）
const lockLeft = ref(0)
let lockTimer: ReturnType<typeof setInterval> | null = null
// 20261111 审计修复（资源泄漏）：页面卸载时锁定倒计时未完则定时器泄漏
onUnmounted(() => {
  if (lockTimer) clearInterval(lockTimer)
  lockTimer = null
})

function startLockCountdown(seconds: number) {
  lockLeft.value = seconds
  if (lockTimer) clearInterval(lockTimer)
  lockTimer = setInterval(() => {
    lockLeft.value -= 1
    if (lockLeft.value <= 0 && lockTimer) {
      clearInterval(lockTimer)
      lockTimer = null
    }
  }, 1000)
}

// 忘记密码弹窗
const forgotVisible = ref(false)
const fq = ref('')
const fa = ref('')
const fnew = ref('')
const resetting = ref(false)

async function openForgot() {
  const res: any = await request.get('/auth/security-question', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  fq.value = res?.data?.question || ''
  if (!fq.value) {
    ElMessage.warning('尚未设置密保问题，请管理员登录后在「设置 → 账户与安全」补设')
    return
  }
  fa.value = ''; fnew.value = ''
  forgotVisible.value = true
}
async function doReset() {
  if (!fa.value || !fnew.value) return ElMessage.warning('请填写答案和新密码')
  resetting.value = true
  try {
    await request.post('/auth/reset-password', { answer: fa.value, new_password: fnew.value })
    ElMessage.success('密码已重置，请用新密码登录')
    forgotVisible.value = false
    form.password = ''
  } catch { /* 拦截器已提示 */ } finally { resetting.value = false }
}

// 免密登录：开启时进登录页即自动进入（v2 建议4）
onMounted(async () => {
  // 报告#3：刚点过「退出登录」（5 秒内）则本次跳过自动登录——否则免密开启时
  // 退出会被立即登回，用户以为已退出实际还在登录态
  const logoutAt = Number(sessionStorage.getItem('vkb_logout_at') || 0)
  if (logoutAt && Date.now() - logoutAt < 5000) {
    sessionStorage.removeItem('vkb_logout_at')
    ElMessage.info('已退出登录（免密登录开启中，重新打开将自动进入）')
    return
  }
  try {
    const res: any = await request.post('/auth/auto-login', {}, { headers: { 'X-Quiet': '1' } })
    if (res?.code === 0) {
      resetAuthCache()
      ElMessage.success('已免密进入')
      router.push('/dashboard')
    }
  } catch { /* 未开启免密，正常显示登录页 */ }
})

async function doLogin() {
  if (!form.password) return ElMessage.warning('请输入密码')
  if (lockLeft.value > 0) return
  loading.value = true
  try {
    await request.post('/auth/login', form)
    resetAuthCache() // 立即重验会话，避免被 15 秒缓存误拦
    ElMessage.success('登录成功')
    // 首次进入检查向导完成状态（P1：查询失败也要跳转，不能卡登录页）
    let toWizard = true
    try {
      const status: any = await request.get('/wizard/status')
      const s = status.data || {}
      toWizard = !(s.consent && s.step1_model && s.step2_cookie)
    } catch {
      toWizard = false // 向导状态查不到就直接进主页
    }
    router.push(toWizard ? '/wizard' : '/dashboard')
  } catch (e: any) {
    // 0.5：锁定提示带倒计时（P1：业务错在 e.msg）
    const text = e?.msg || e?.message || ''
    const m = /请 (\d+) 秒后再试/.exec(text)
    if (m) startLockCountdown(Number(m[1]))
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
/* 第二轮样张落地：01F 网格渐变底（.bg-mesh）+ 01B 双层光晕（.hero-glow）+ 01G 噪点（.grain）
   三个全局类挂根节点；此处只管层级与卡片。噪点不盖正文：卡片 z-index 高于 grain 层。 */
.login-page {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  overflow: hidden;
}
/* 01G 噪点层垫底：absolute 铺满在 .grain::after 生效于本页（z 序低于卡片） */
.login-page > .login-card { z-index: 2; }
/* 卡片放大 1/4（意见 09A 第二轮：500→625px），留白同步加厚 */
.login-card {
  position: relative;
  width: 625px;
  max-width: calc(100vw - 48px);
  background: var(--vkb-surface);
  border-radius: var(--vkb-radius-lg);
  border: 1px solid var(--vkb-line);
  box-shadow: var(--vkb-shadow-2);
  padding: 52px 56px 42px;
  animation: cardIn 320ms cubic-bezier(0.2, 0.8, 0.2, 1) both; /* 特效预算 #3：一次性入场 */
}
@keyframes cardIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) { .login-card { animation: none; } }
.login-title { text-align: center; margin-bottom: 32px; }
.login-logo { border-radius: 14px; display: inline-block; margin-bottom: 14px; }
.login-title h2 { margin: 0 0 6px; font-size: 18px; color: var(--vkb-text-1); letter-spacing: -0.01em; }
.login-title p { color: var(--vkb-text-3); font-size: 12px; margin: 0; }
.login-btn { width: 100%; margin-top: 4px; }
.login-tip { margin-top: 24px; text-align: center; color: var(--vkb-text-4); font-size: 12px; }
/* 02D 玻璃版本浮条：底部居中，白字靠彩底支撑可读性 */
.login-ver {
  position: absolute;
  left: 50%; bottom: 22px;
  transform: translateX(-50%);
  z-index: 2;
  display: flex; align-items: center; gap: 10px;
  padding: 7px 16px;
  border-radius: 99px;
  color: var(--vkb-text-1);
  font-size: 12px;
}
</style>
