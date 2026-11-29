/**
 * Axios 实例（统一拦截器）
 *
 * 职责：携带 session Cookie（withCredentials）、统一处理 {code,data,msg} 响应结构，
 *      code=401 清登录态跳登录（bug3：会话失效后不应停留在主界面）；
 *      支持 X-Quiet 静默请求（测试连接等场景由页面自己渲染结果，避免提示重复——bug2）。
 */
import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '../router'

const request = axios.create({
  baseURL: '/api',
  timeout: 120000, // AI 调用可能较慢，放宽到 120s
  withCredentials: true,
})

// 响应拦截：后端统一 {code, data, msg}；非 0 抛错（部分接口 code=1001 为 AI 降级引导）
request.interceptors.response.use(
  (resp) => {
    // 静默请求（X-Quiet）由调用方自行处理提示
    const quiet = (resp.config.headers || {})['X-Quiet'] === '1'
    const body = resp.data
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code === 0) return body
      if (body.code === 401) {
        // 会话失效：清本地登录标记并跳登录（防止“未登录停留主界面+反复报错”）
        localStorage.removeItem('vkb_logged')
        if (router.currentRoute.value.path !== '/login') router.push('/login')
        if (!quiet) ElMessage.warning(body.msg || '请先登录')
        return Promise.reject(body)
      }
      // 业务错误：展示中文消息（AI 未配置等引导型错误也走这里）
      if (!quiet) ElMessage.warning(body.msg || '操作失败')
      return Promise.reject(body)
    }
    return body
  },
  (error) => {
    const quiet = (error?.config?.headers || {})['X-Quiet'] === '1'
    const body = error?.response?.data
    if (body && typeof body === 'object' && body.code === 401) {
      localStorage.removeItem('vkb_logged')
      if (router.currentRoute.value.path !== '/login') router.push('/login')
    }
    const msg = body?.msg || error?.message || '网络异常，请确认后端已启动'
    if (!quiet) ElMessage.error(msg)
    return Promise.reject(body || error)
  }
)

export default request
