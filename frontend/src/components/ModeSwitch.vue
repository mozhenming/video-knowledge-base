<template>
  <!-- v5 bug1：演示/正式模式开关——只放在分类文件夹页与概览页（原全局顶栏开关已移除） -->
  <div class="mode-switch">
      <span class="mode-label" :class="{ demo: demoMode }">{{ demoMode ? '演示模式' : '正式模式' }}</span>
      <el-switch :model-value="demoMode" active-text="演" inactive-text="正" @change="switchMode" />
      <HelpDot text="演示模式：随便试不会写磁盘、不发起真实采集（带「演示」角标的资料默认隐藏）；正式模式：一切真实生效并同步磁盘目录。切换后页面自动刷新。" />
    </div>
</template>

<script setup lang="ts">
/**
 * 模式切换小组件：读服务端权威状态（ui_mode），切换后整页刷新重载数据。
 * 两棵树分离后：演示模式看 demo 树、正式模式看 real 树，互不可见。
 */
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import HelpDot from './HelpDot.vue'

const emit = defineEmits<{ (e: 'changed', demo: boolean): void }>()
const demoMode = ref(true)

onMounted(async () => {
  try {
    const settings: any = await request.get('/settings')
    demoMode.value = settings?.data?.ui_mode !== 'real'
  } catch { /* 忽略：默认演示 */ }
})

async function switchMode(val: boolean) {
  const res: any = await request.put('/settings', { ui_mode: val ? 'demo' : 'real' }, { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (!res) return
  ElMessage.success(
    val
      ? '已进入演示模式：分类操作不写磁盘、不发起真实采集'
      : '已进入正式模式：一切真实生效；可点「同步到磁盘」对账实体目录'
  )
  emit('changed', val)
  // 整页刷新：所有按模式过滤的数据重载
  setTimeout(() => location.reload(), 400)
}
</script>

<style scoped>
.mode-switch { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 16px;
  background: var(--vkb-bg-block); }
.mode-label { font-size: 12px; font-weight: 600; color: var(--vkb-primary); }
.mode-label.demo { color: var(--vkb-warn); }
</style>
