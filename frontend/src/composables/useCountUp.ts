/**
 * 05C · 数字滚动（样张 A 案）
 * 只在首屏进入视口时跑一次，0.9 秒三次方缓出；reduced-motion 直接显示终值。
 * 不要每次数据刷新都滚——那会让人读不到数。
 */
import { onMounted, onUnmounted, ref, watch, type Ref } from 'vue'

export function useCountUp(target: Ref<number>, el: Ref<HTMLElement | null>) {
  const shown = ref(0)
  let io: IntersectionObserver | null = null
  let ran = false
  let rafId = 0  // 全量审核 P2：rAF 竞态——动画中 target 更新会被旧 to 覆盖

  const animate = (to: number) => {
    cancelAnimationFrame(rafId)
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      shown.value = to
      return
    }
    const t0 = performance.now()
    const tick = (now: number) => {
      const p = Math.min(1, (now - t0) / 900)
      shown.value = Math.round(target.value * (1 - Math.pow(1 - p, 3)))  // 用现值非闭包旧值
      if (p < 1) rafId = requestAnimationFrame(tick)
    }
    rafId = requestAnimationFrame(tick)
  }

  onMounted(() => {
    if (!el.value || !('IntersectionObserver' in window)) {
      shown.value = target.value
      return
    }
    io = new IntersectionObserver(ents => {
      for (const e of ents) {
        if (!e.isIntersecting) continue
        io?.disconnect()
        if (ran) return
        ran = true
        animate(target.value)
      }
    }, { threshold: .4 })
    io.observe(el.value)
  })

  // 数据后续刷新：直接落终值，取消在跑动画
  watch(target, v => {
    cancelAnimationFrame(rafId)
    shown.value = v
  })

  onUnmounted(() => {
    cancelAnimationFrame(rafId)  // 全量审核 P2：卸载时取消 rAF
    io?.disconnect()
  })
  return shown
}
