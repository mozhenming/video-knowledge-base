/**
 * 应用入口：挂载 Vue + Element Plus + Router。
 * Element Plus 按需无关（单机后台体量小，全量引入更简单）；
 * 中文语言包本地化，无在线字体（PRD 数据边界）。
 */
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
// 样式引入顺序（DESIGN.md §14）：EP 基础 -> 设计令牌 -> 样张组件层 -> EP 全局覆盖 -> 热区修复
import 'element-plus/dist/index.css'
import './styles/tokens.css'        // 设计令牌（全站唯一变量源）
import './styles/visual.css'        // 样张回执落地全局层（DESIGN.md §15/§16）
import './styles/ep-override.css'   // EP 全局覆盖（集中管理）
import './assets/hotfix.css'        // v1.8.4：EP 热区修复（报告#21）
import * as Icons from '@element-plus/icons-vue'
import App from './App.vue'
import router from './router'

const app = createApp(App)
app.use(router)
app.use(ElementPlus, { locale: zhCn })
// 全局注册图标（模板中 <el-icon><Search /></el-icon> 直接可用）
for (const [name, comp] of Object.entries(Icons)) app.component(name, comp as any)
app.mount('#app')
