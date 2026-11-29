/**
 * 03C · 磁吸按钮（样张 B 案：位移+微倾斜）
 * 位移最多 ±7px、0.22s 回弹。给「发起采集」这类核心动作加一点物理感，幅度必须小。
 */
import type { Directive } from 'vue'

export const vMagnet: Directive<HTMLElement> = {
  mounted(el: HTMLElement) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const move = (e: PointerEvent) => {
      const r = el.getBoundingClientRect()
      const dx = (e.clientX - (r.left + r.width / 2)) / r.width
      const dy = (e.clientY - (r.top + r.height / 2)) / r.height
      el.style.transform = `translate(${(dx * 7).toFixed(1)}px, ${(dy * 7).toFixed(1)}px)`
    }
    const leave = () => { el.style.transform = '' }
    el.classList.add('magnet')
    el.addEventListener('pointermove', move)
    el.addEventListener('pointerleave', leave)
    ;(el as HTMLElement & { __magnetCleanup?: () => void }).__magnetCleanup = () => {
      el.removeEventListener('pointermove', move)
      el.removeEventListener('pointerleave', leave)
    }
  },
  unmounted(el: HTMLElement) {
    ;(el as HTMLElement & { __magnetCleanup?: () => void }).__magnetCleanup?.()
  },
}
