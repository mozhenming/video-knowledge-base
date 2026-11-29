/**
 * icons/index.ts —— 全站唯一图标登记入口（DESIGN.md Do 2 / 治理铁律）。
 * 新增图标：先在这里登记，再 <AppIcon name="…" /> 使用——写错名字类型报错。
 * 禁止 import * as Lucide（全量打包）；本表具名导入 tree-shaking 安全。
 * 注意：EP 菜单/组件内置图标（@element-plus/icons-vue 全局注册）不在本表治理范围。
 */
import {
  // 文档树 / 文档
  Folder, FolderOpen, FileText, FileStack, FileVideo, FileArchive, FileBarChart,
  // 向导 / 账户安全
  Monitor, Clipboard, Search, KeyRound,
  // 设置页动作
  Save, Star, Lightbulb, RotateCcw, Trash2, Download,
  // 状态与反馈
  CircleCheck, CircleX, TriangleAlert, Check, LoaderCircle, Clock,
  // 展开折叠（BUG-9 跨项目召回折叠区）
  ChevronDown, ChevronRight,
  // 学习 / 图像 / 媒体类型
  BookOpen, BookMarked, Image, Music, Film,
  // 权限三档 / 集成
  Scale, Lock, Zap, MapPin,
  // 统计卡（12B=C 图标块+数字）与数据展示
  Cookie, Target, MessagesSquare, TrendingUp,
  // 搜索来源与互动（SearchView/ProjectDetail）
  Globe, ThumbsUp, MessageSquare, MessageCircle, Bot, Settings, Wrench, Paperclip,
  // 帮助页步骤
  CircleHelp, Compass,
  // 采集操作 / 键帽表
  RefreshCw, Command,
} from '@lucide/vue'

export const icons = {
  Folder, FolderOpen, FileText, FileStack, FileVideo, FileArchive, FileBarChart,
  Monitor, Clipboard, Search, KeyRound,
  Save, Star, Lightbulb, RotateCcw, Trash2, Download,
  CircleCheck, CircleX, TriangleAlert, Check, LoaderCircle, Clock,
  ChevronDown, ChevronRight,
  BookOpen, BookMarked, Image, Music,
  Scale, Lock, Zap, MapPin,
  Film, Cookie, Target, MessagesSquare, TrendingUp,
  Globe, ThumbsUp, MessageSquare, MessageCircle, Bot, Settings, Wrench, Paperclip,
  CircleHelp, Compass, RefreshCw, Command,
} as const

export type IconName = keyof typeof icons
