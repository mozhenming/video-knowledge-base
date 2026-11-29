<template>
  <!-- 10I·A 错误页（样张 A 案：大数字错误码 + 只写两件事：发生了什么 / 现在能做什么） -->
  <div class="err-page">
    <div class="err-code">{{ code }}</div>
    <div class="err-title">{{ title }}</div>
    <div class="err-desc">{{ desc }}</div>
    <div class="err-actions">
      <el-button type="primary" @click="retry">{{ canRetry ? '30 秒后自动重试，或点此立即重试' : '回到概览' }}</el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 10I 错误页：404（路由未命中）。错误码等宽大字——那是用户要抄给支持的人看的东西。
 * 只写「发生了什么 + 现在能做什么」；404 不需要自动重试（内容不在）。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const code = computed(() => String(route.query.code || '404'))
const canRetry = computed(() => code.value === '500')
const countdown = ref(30)
let timer: ReturnType<typeof setInterval> | null = null

const meta: Record<string, { title: string; desc: string }> = {
  '403': { title: '没有访问权限', desc: '这一页需要更高的权限。用管理员账号登录，或回概览从侧边栏进入其他功能。' },
  '404': { title: '页面不存在或链接已过期', desc: '地址栏的路径在本系统里不存在——内容可能被移动或删除了。回概览重新进入。' },
  '500': { title: '服务出了点问题', desc: '后端服务暂时没有正常响应。多数情况下 30 秒内会自动恢复；持续失败请查看托盘日志再重启服务。' },
}
const title = computed(() => meta[code.value]?.title || '出错了')
const desc = computed(() => meta[code.value]?.desc || meta['404'].desc)

function retry() {
  stopTimer()  // 审查#1：立即重试前先停倒计时，防离开后 timer 继续跑触发幽灵导航
  if (canRetry.value) {
    countdown.value = 30
    router.replace(route.query.from ? String(route.query.from) : '/dashboard')
  } else {
    router.replace('/dashboard')
  }
}

function stopTimer() {
  if (timer) { clearInterval(timer); timer = null }
}

onMounted(() => {
  if (!canRetry.value) return
  timer = setInterval(() => {
    countdown.value -= 1
    if (countdown.value <= 0 && timer) {
      stopTimer()
      router.replace(route.query.from ? String(route.query.from) : '/dashboard')
    }
  }, 1000)
})
// 审查#1：倒计时进行中切走组件必须清 timer——否则 30 秒内被强制拉回目标页（幽灵导航）
onUnmounted(stopTimer)
</script>

<style scoped>
.err-page {
  min-height: 100vh;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  text-align: center;
  background: var(--vkb-bg-page);
}
/* 错误码等宽大字（10I 样张）——72px 为展示型特例（阶梯备案） */
.err-code {
  font-family: var(--vkb-font-mono);
  font-size: 72px; font-weight: 700;
  color: var(--vkb-primary);
  opacity: .9; letter-spacing: .04em;
  line-height: 1;
}
.err-title { margin-top: 18px; font-size: 18px; font-weight: 600; color: var(--vkb-text-1); }
.err-desc { margin-top: 8px; font-size: 13px; color: var(--vkb-text-3); max-width: 420px; line-height: 1.7; }
.err-actions { margin-top: 22px; display: flex; gap: 10px; }
</style>
