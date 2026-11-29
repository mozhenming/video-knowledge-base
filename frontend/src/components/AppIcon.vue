<template>
  <component :is="icons[props.name]" :size="props.size" :stroke-width="1.75" class="app-icon" />
</template>

<script setup lang="ts">
/**
 * AppIcon —— 业务图标唯一渲染入口（治理铁律）。
 * 图标本体从 @lucide/vue 具名导入并集中登记于 @/icons（写错名字编译期报错）。
 * 尺寸三档 16/20/24；颜色 currentColor 跟随文字；stroke 统一 1.75。
 */
import { icons, type IconName } from '@/icons'

const props = withDefaults(defineProps<{
  name: IconName
  size?: 16 | 20 | 24
}>(), { size: 16 })
</script>

<style scoped>
.app-icon {
  color: currentColor;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
}
</style>
