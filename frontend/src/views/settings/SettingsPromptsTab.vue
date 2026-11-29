<template>
      <el-card>
        <el-alert type="info" :closable="false" style="margin-bottom:12px"
          title="每个 AI 任务的输出契约与行为规则都在这里，可在线调教；保存后下次调用生效，改坏可一键恢复默认" />
        <el-row :gutter="14">
          <el-col :xs="24" :md="7" :span="7">
            <el-menu @select="(k: string) => openPrompt(k)">
              <el-menu-item v-for="t in prompts" :key="t.name" :index="t.name">
                {{ promptTitle(t.name) }}
                <el-tag v-if="t.modified" size="small" type="warning" style="margin-left:6px">已改</el-tag>
              </el-menu-item>
            </el-menu>
          </el-col>
          <el-col :xs="24" :md="17" :span="17">
            <template v-if="currentPrompt">
              <div style="margin-bottom:8px;color:var(--vkb-text-3);font-size:12px">
                声明变量：{{ (currentPrompt.vars || []).join(', ') || '无' }}
              </div>
              <el-input v-model="currentPrompt.content" type="textarea" :rows="22" style="width:100%" />
              <div style="margin-top:10px">
                <el-button type="primary" @click="savePrompt">保存模板</el-button>
                <el-popconfirm title="恢复为内置默认内容？" @confirm="resetPrompt">
                  <template #reference><el-button type="warning" plain>恢复默认</el-button></template>
                </el-popconfirm>
              </div>
            </template>
            <el-empty v-else description="选择左侧模板查看/编辑" />
          </el-col>
        </el-row>
      </el-card>
</template>

<script setup lang="ts">
/** SettingsPromptsTab：设置页「Prompt 模板」tab（自 SettingsView.vue 拆分——模板原文逐字搬入零改动，
 *  标识符从 useSettingsState() 单例解构平铺，保证模板裸标识符在 setup 作用域可见）。 */
import { useSettingsState } from './useSettings'

const state = useSettingsState() as Record<string, any>
const {
  currentPrompt, openPrompt, promptTitle, prompts,
  resetPrompt, savePrompt
} = state as any
</script>

