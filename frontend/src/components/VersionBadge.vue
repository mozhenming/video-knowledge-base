<template>
  <!-- 版本声明组件（bug#3 前端）：版本徽标 + 点击弹窗看版本号与更新说明；接口未就绪容错显示占位 -->
  <span class="version-badge-wrap">
    <el-tag class="version-badge" size="small" effect="plain" @click="open">版本 v{{ version || '—' }}</el-tag>
    <HelpDot text="当前软件版本号。点一下可查看版本号与更新内容列表。" />
    <el-dialog v-model="visible" title="版本声明" width="460px">
      <div class="ver-line">当前版本：<b>v{{ version || '—' }}</b></div>
      <template v-if="changelog.length">
        <div v-for="(c, i) in changelog" :key="i" class="ver-item">
          <div class="ver-head">
            <el-tag size="small" type="primary" effect="plain">v{{ c.ver }}</el-tag>
            <span v-if="c.date" class="ver-date">{{ c.date }}</span>
          </div>
          <ul class="ver-list">
            <li v-for="(it, j) in (c.items || [])" :key="j">{{ it }}</li>
          </ul>
        </div>
      </template>
      <el-empty v-else description="暂无更新说明" :image-size="60" />
      <template #footer>
        <el-button type="primary" @click="visible = false">知道了</el-button>
      </template>
    </el-dialog>
  </span>
</template>

<script setup lang="ts">
/**
 * 版本声明组件（bug#3 前端）：
 * - 徽标显示版本号，点击弹窗展示版本号 + 更新内容列表（changelog 契约：[{ver,date,items[]}]）。
 * - 版本号来源降级链：GET /api/stats/version（体验组契约）→ /api/version → /api/health → package.json。
 * - 接口未就绪一律容错：版本号显示占位、更新说明显示「暂无更新说明」，不弹错误。
 */
import { onMounted, ref } from 'vue'
import HelpDot from './HelpDot.vue'
import request from '../api/request'
import pkg from '../../package.json'

const version = ref('')
const changelog = ref<Array<{ ver: string; date?: string; items?: string[] }>>([])
const visible = ref(false)
const loaded = ref(false)

async function loadVersion() {
  if (loaded.value) return
  loaded.value = true
  // 1) 契约接口：GET /stats/version → {"version","changelog":[{ver,date,items[]}]}
  const r1: any = await request.get('/stats/version', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (r1?.data?.version) {
    version.value = String(r1.data.version)
    changelog.value = Array.isArray(r1.data.changelog) ? r1.data.changelog : []
    return
  }
  // 2) 既有接口 /version（返回 {version}）
  const r2: any = await request.get('/version', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (r2?.data?.version) { version.value = String(r2.data.version); return }
  // 审查#B2：删除旧「/health 兜底」——/health 返回 {db,vec,mock,vec_version} 无 version 键，
  // 该分支永不生效属幽灵字段死代码
  // 3) package.json 兜底（均不可用时徽标显示占位「—」，弹窗显示「暂无更新说明」）
  version.value = String((pkg as any)?.version || '')
}

function open() {
  loadVersion()
  visible.value = true
}
onMounted(loadVersion)
</script>

<style scoped>
.version-badge-wrap { display: inline-flex; align-items: center; }
.version-badge { cursor: pointer; user-select: none; transition: opacity .15s; }
.version-badge:hover { opacity: .8; }
.ver-line { font-size: 14px; margin-bottom: 12px; color: var(--vkb-text-1); }
.ver-item { margin-bottom: 12px; }
.ver-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.ver-date { color: var(--vkb-text-3); font-size: 12px; }
.ver-list { margin: 4px 0 0; padding-left: 20px; color: var(--vkb-text-2); font-size: 13px; line-height: 1.8; }
</style>
