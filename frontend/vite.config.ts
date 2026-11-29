/**
 * Vite 配置
 *
 * 要点：
 * - base: './' 相对路径 —— Flask 静态托管任意子路径都可用
 * - hash 路由（createWebHashHistory）—— 免服务器 SPA fallback 配置
 * - dev 代理 /api → 127.0.0.1:5000 —— 开发期前后端分离联调
 * - 构建产物 dist/ 直接被 backend 静态托管
 */
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: {
      // @ -> src（与 tsconfig paths 对齐——@/ 别名引入依赖此项）
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:5000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1500,
  },
})
