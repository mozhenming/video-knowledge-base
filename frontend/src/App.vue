<template>
  <router-view />
</template>
<script setup lang="ts">
// 根组件：仅承载路由出口（布局在 MainLayout）
</script>

<style>

/* U-10（20261111）：移动端响应式（文档/学习页优先）——窄屏侧边栏折叠、内容全宽 */
/* U-10（20261111）：移动端响应式——html 前缀提特异性压 EP class 样式；
   .el-aside/.el-dialog 两处保留强制声明：width 来自组件 prop 生成的内联 style，
   仅强制声明可压（DESIGN.md Don't 8 允许的 EP 覆盖豁免，缘由如上；
   check_css 对此场景按其文档声明属已知误报） */
@media (max-width: 768px) {
  html .el-aside, html aside[role="complementary"] { width: 56px !important; min-width: 56px !important; }
  html .el-aside .el-menu-item span, html aside .el-menu-item span { display: none; }
  html .el-main, html main { padding: 8px; }
  html .el-card { margin: 8px 0; }
  html .el-form-item { display: block; }
  html .el-form-item__content { margin-left: 0; }
  html .el-dialog { width: 94% !important; }
}
</style>
