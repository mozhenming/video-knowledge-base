<template>
  <!-- 合规知情确认弹窗（PRD 5.1 / 3.3：仅本人数据、只读、不商用、不二次分发） -->
  <el-dialog :model-value="modelValue" title="采集合规须知" width="560px" :close-on-click-modal="false"
    @update:model-value="$emit('update:modelValue', $event)">
    <div class="consent-body">
      <p>本系统的抖音采集功能使用<strong>你本人的登录态</strong>，请在使用前确认知悉并同意以下条款：</p>
      <ul>
        <li>仅采集<strong>本人账号</strong>的收藏数据，不采集他人数据；</li>
        <li>采集为<strong>只读</strong>操作：不点赞、不评论、不发布、不下载视频本体；</li>
        <li>数据仅限<strong>个人学习与小圈子使用</strong>，不商用、不二次分发；</li>
        <li>Cookie 加密存储于本机，不会上传任何第三方；</li>
        <li>低并发+随机延时+每日上限，降低风控风险，但使用非官方接口仍存在一定风险，请自行判断。</li>
      </ul>
      <el-checkbox v-model="agreed">我已阅读并同意以上条款</el-checkbox>
    </div>
    <template #footer>
      <el-button @click="reject">暂不使用采集功能</el-button>
      <el-button type="primary" :disabled="!agreed" @click="accept">同意并继续</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 合规知情弹窗：用户确认后写入设置（consent_accepted_at），采集入口才可用。 */
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import request from '../api/request'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits(['update:modelValue'])

const agreed = ref(false)

// 全量审核 P2：弹窗每次打开重置同意状态（防二次确认形同虚设）
watch(() => props.modelValue, v => { if (v) agreed.value = false })

async function accept() {
  const res: any = await request.post('/consent/accept').catch(() => null)
  if (!res) return
  ElMessage.success('已确认，可开始配置登录态')
  agreed.value = false
  emit('update:modelValue', false)
}

function reject() {
  emit('update:modelValue', false)
  ElMessage.info('你可以先浏览演示数据；配置登录态前会再次提示')
}
</script>

<style scoped>
.consent-body ul { padding-left: 20px; line-height: 1.9; color: var(--vkb-text-2); }
</style>
