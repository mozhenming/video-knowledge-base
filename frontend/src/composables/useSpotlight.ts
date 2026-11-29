/**
 * 02C · 聚光跟随（样张 B 案：边缘 glare）
 * 只改两个 CSS 变量，动的是背景位置不是元素，性能好。
 * 用法：容器 .spot 上绑定返回的事件处理器；CSS 里 ::before 引用 --mx/--my。
 */
import type { Directive } from 'vue'

export const vSpotlight: Directive<HTMLElement> = {
  mounted(el: HTMLElement) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const move = (e: PointerEvent) => {
      const r = el.getBoundingClientRect()
      el.style.setProperty('--mx', `${e.clientX - r.left}px`)
      el.style.setProperty('--my', `${e.clientY - r.top}px`)
    }
    el.addEventListener('pointermove', move)
    ;(el as HTMLElement & { __spotlightCleanup?: () => void }).__spotlightCleanup = () =>
      el.removeEventListener('pointermove', move)
  },
  unmounted(el: HTMLElement) {
    ;(el as HTMLElement & { __spotlightCleanup?: () => void }).__spotlightCleanup?.()
  },
}
