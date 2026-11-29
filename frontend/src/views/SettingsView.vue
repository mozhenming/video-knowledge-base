<template>
  <el-tabs v-model="tab" type="card" class="settings-tabs">
    <!-- ① 模型相关（建议5 重分组）：LLM / 生成参数 / Embedding / ASR / 本地模型管理 -->
    <el-tab-pane label="模型相关" name="models">
      <SettingsModelsTab />
    </el-tab-pane>

    <!-- ② 账户与安全（建议5 重分组）：密码 / 登录方式 / 扫码 / Cookie -->
    <el-tab-pane label="账户与安全" name="security">
      <SettingsAccountTab />
    </el-tab-pane>

    <!-- ③ 数据与备份（建议5 重分组）：备份/换机/版本/清理 -->
    <el-tab-pane label="数据与备份" name="data">
      <SettingsDataTab />
    </el-tab-pane>

    <!-- ④ 高级（建议5 重分组）：下载策略/限额/搜索/路径/对外集成 -->
    <el-tab-pane label="高级" name="advanced">
      <SettingsAdvancedTab />
    </el-tab-pane>

    <!-- ⑤ Prompt 模板（可修改 skill） -->
    <el-tab-pane label="Prompt 模板" name="prompts">
      <SettingsPromptsTab />
    </el-tab-pane>
  </el-tabs>
</template>

<script setup lang="ts">
/**
 * 设置页壳组件（2026-11-19 由 ~2600 行巨型组件按 tab 拆分，内容零改动）：
 * 状态与逻辑在 views/settings/useSettings.ts 单例 composable；
 * 五个 el-tab-pane 内容为 views/settings/Settings*Tab.vue（模板原文逐字搬入）。
 */
import { ref, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import SettingsModelsTab from './settings/SettingsModelsTab.vue'
import SettingsAccountTab from './settings/SettingsAccountTab.vue'
import SettingsDataTab from './settings/SettingsDataTab.vue'
import SettingsAdvancedTab from './settings/SettingsAdvancedTab.vue'
import SettingsPromptsTab from './settings/SettingsPromptsTab.vue'
import { useSettingsState, useSettingsLifecycle } from './settings/useSettings'

const tab = ref('models') // 建议5 重分组后默认进「模型相关」

// 审查#3：跨页锚点的目标卡在未激活 tab 中（accounts/douyin-account→安全、external→高级），
// el-tab-pane 隐藏区 scrollIntoView 是 no-op——先按 anchor 切到目标 tab，再交给 useSettings 的滚动定位
const anchorTab = (useRoute().query.anchor as string) || ''
if (anchorTab === 'accounts' || anchorTab === 'douyin-account') tab.value = 'security'
else if (anchorTab === 'external') tab.value = 'advanced'

useSettingsState() // 建单例状态（五个 tab 组件共享同一份）

// 生命周期由壳注册（useSettingsLifecycle 返回钩子体，含单例保护）
const life = useSettingsLifecycle()
onMounted(life.onMounted)
onUnmounted(life.onUnmounted)
</script>

<style scoped>
.settings-tabs { /* 整页自然滚动，表单不再被挤压（bug4） */ }
</style>
