<!--
  根组件：整个应用的挂载点。
  职责：只渲染一级路由出口，登录/注册页与主框架（layouts/MainLayout.vue）都由 router.js 决定。
  依赖：vue-router 的 router-view，全局实例在 main.js 中注册。
-->
<template>
  <router-view />
</template>
