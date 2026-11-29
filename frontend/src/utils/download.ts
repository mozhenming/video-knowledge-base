/**
 * 统一文件下载（BUG-12 修：20261129）
 *
 * 背景：导出/备份/学习卡片等下载原用 window.open 新标签 GET——该请求不带
 *       有效登录 Cookie（会话级），导致导出功能全线 401。
 * 修法：fetch(credentials:'same-origin') → blob → a.download 程序化另存，
 *       401 给中文引导并跳登录页；文件名优先取 Content-Disposition。
 * 代价说明：blob 全量进内存（备份 zip 含视频可达 GB 级）——本项目规模可接受；
 *          若未来导出体量显著增大再考虑流式方案。
 */
import { ElMessage } from 'element-plus'
import router from '../router'

function pickName(cd: string, fallback: string): string {
  // Flask send_from_directory 对中文文件名带 filename*=UTF-8''...，纯 ASCII 用 filename="..."
  const star = cd.match(/filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/)
  const plain = cd.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/)
  if (star) {
    try { return decodeURIComponent(star[1].trim()) } catch { /* 保留 fallback */ }
  }
  if (plain) {
    const raw = (plain[1] || plain[2] || '').trim().replace(/^"|"$/g, '')
    try { return decodeURIComponent(raw) } catch { return raw || fallback }
  }
  return fallback
}

/**
 * 下载文件到用户磁盘。
 * @param url 相对或绝对下载地址（如 /api/export/download?path=xxx）
 * @param fallbackName 后端未带 Content-Disposition 时的兜底文件名
 * @returns 是否发起了下载（401/网络失败返回 false，提示已由本函数给出）
 */
export async function downloadFile(url: string, fallbackName = '导出文件'): Promise<boolean> {
  try {
    const res = await fetch(url, { credentials: 'same-origin' })
    if (res.status === 401) {
      // 与 request.ts 拦截器同款登录态清理 + 跳登录（fetch 不走 axios 拦截器，此处自处理）
      ElMessage.warning('登录已过期，请重新登录后再导出')
      localStorage.removeItem('vkb_logged')
      if (router.currentRoute.value.path !== '/login') router.push('/login')
      return false
    }
    if (!res.ok) {
      ElMessage.error(`下载失败（HTTP ${res.status}），请稍后重试`)
      return false
    }
    const blob = await res.blob()
    const name = pickName(res.headers.get('Content-Disposition') || '', fallbackName)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = name
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(a.href)
    return true
  } catch {
    ElMessage.error('下载失败：网络异常或服务未响应')
    return false
  }
}
