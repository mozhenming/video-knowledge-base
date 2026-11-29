<template>
  <!-- 小问号帮助说明：标题右侧的灰色问号，悬停/点击显示该功能是干嘛的 -->
  <el-tooltip :content="text" placement="top" effect="dark" popper-class="help-dot-popper">
    <span class="help-dot" tabindex="0">?</span>
  </el-tooltip>
</template>

<script setup lang="ts">
/** 共用「小问号」组件：封装 16px 圆形问号 + el-tooltip，各视图标题右侧复用。 */
defineProps<{ text: string }>()
</script>

<style scoped>
.help-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--vkb-text-4);
  color: var(--vkb-surface);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: help;
  margin-left: 6px;
  flex-shrink: 0;
  user-select: none;
  vertical-align: middle;
  transition: background 0.15s;
}
.help-dot:hover { background: var(--vkb-text-3); }
</style>

<style>
/* popper 挂载到 body，需全局样式控制说明宽度 */
.help-dot-popper { max-width: 320px; line-height: 1.7; }
</style>
