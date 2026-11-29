<script setup lang="ts">
/**
 * 05C · 数字滚动（样张 A 案封装）：首屏进入视口一次性 0.9s 滚动。
 * reduced-motion 直接显示终值；数据后续刷新直接更新不重播。
 */
import { computed, ref } from 'vue'
import { useCountUp } from '../../composables/useCountUp'

const props = withDefaults(defineProps<{
  value?: number | null
  /** 数字后缀（如 %） */
  suffix?: string
}>(), { value: 0, suffix: '' })

const num = computed(() => Number(props.value ?? 0))
const el = ref<HTMLElement | null>(null)
const shown = useCountUp(num, el)
</script>

<template>
  <span ref="el" class="stat-num">{{ shown }}<span v-if="suffix" class="stat-suffix">{{ suffix }}</span></span>
</template>

<style scoped>
.stat-num { font-variant-numeric: tabular-nums; }
.stat-suffix { font-size: 0.55em; font-weight: 600; color: var(--vkb-text-3); margin-left: 1px; }
</style>
