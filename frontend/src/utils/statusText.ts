/**
 * statusText.ts —— 全站唯一状态枚举中文映射（DESIGN.md §12 权威表）。
 * 规则：界面永远显示中文，禁止直渲染后端英文枚举值（回执 12A/06A 落地）。
 * 新增状态先补表再使用；各视图只准 import，不准各写各的。
 */

export const STATUS_TEXT: Record<string, string> = {
  valid: '已登录',
  invalid: '登录过期',
  risk: '风控拦截',
  network: '网络异常',
  unknown: '未校验',
  missing: '未配置',
  guest: '免登录',
  included: '已收录',
  excluded: '未收录',
}

export const STATUS_TYPE: Record<string, string> = {
  valid: 'success',
  guest: 'success',
  invalid: 'danger',
  risk: 'warning',
  missing: 'warning',
  excluded: 'warning',
  network: 'info',
  unknown: 'info',
}

/** 后端英文枚举 → 中文文案（未知值兜底「未知」，空值兜底「未校验」） */
export function statusText(s?: string | null): string {
  if (!s) return '未校验'
  return STATUS_TEXT[s] || '未知'
}

/** 后端英文枚举 → el-tag type（未知值兜底 info） */
export function statusType(s?: string | null): string {
  if (!s) return 'info'
  return STATUS_TYPE[s] || 'info'
}

/** 登录卡片三态归类（回执 12A=C：强调卡大字口径——风控/网络/未校验归「未登录」细节看 hint） */
export function loginCardState(s?: string | null): { text: string; type: 'success' | 'danger' | 'warning' } {
  if (s === 'valid') return { text: '已登录', type: 'success' }
  if (s === 'guest') return { text: '免登录', type: 'success' }
  if (s === 'invalid') return { text: '失效', type: 'danger' }
  return { text: '未登录', type: 'warning' }
}
