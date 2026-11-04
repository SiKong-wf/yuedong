<template>
  <el-container class="app-shell">
    <el-aside width="220px" class="sidebar">
      <div class="brand">
        <div class="brand-mark">Y</div>
        <div>
          <div class="brand-name">悦动</div>
          <div class="brand-sub">运动打卡与积分</div>
        </div>
      </div>
      <el-menu :default-active="$route.path" router class="menu">
        <el-menu-item index="/">今日概览</el-menu-item>
        <el-menu-item index="/sport">运动记录</el-menu-item>
        <el-menu-item index="/points">积分与签到</el-menu-item>
        <el-menu-item index="/board">赛季总榜</el-menu-item>
        <el-menu-item index="/mall">运动商城</el-menu-item>
        <el-menu-item index="/orders">我的订单</el-menu-item>
        <el-menu-item index="/coupons">我的优惠券</el-menu-item>
        <el-menu-item index="/assistant">AI 教练</el-menu-item>
        <template v-if="auth.isAdmin">
          <div class="menu-group">管理员</div>
          <el-menu-item index="/admin/rules">积分规则</el-menu-item>
          <el-menu-item index="/admin/records">记录审核</el-menu-item>
          <el-menu-item index="/admin/products">商品管理</el-menu-item>
          <el-menu-item index="/admin/coupons">优惠券管理</el-menu-item>
          <el-menu-item index="/admin/seasons">赛季管理</el-menu-item>
        </template>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="header">
        <div class="header-title">让每一次运动都有回响</div>
        <div class="user-box">
          <span class="user-role">{{ auth.isAdmin ? '管理员' : '普通用户' }}</span>
          <span class="user-name">{{ auth.user?.nickname || auth.user?.username }}</span>
          <el-button text type="danger" @click="logout">退出</el-button>
        </div>
      </el-header>
      <el-main class="main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { useRouter } from 'vue-router'
import { useAuthStore } from '../store'

const router = useRouter()
const auth = useAuthStore()

function logout() {
  auth.logout()
  router.push('/login')
}
</script>

<style scoped>
.app-shell {
  min-height: 100vh;
}

.sidebar {
  background: #0f172a;
  color: #e2e8f0;
  padding: 18px 12px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px 22px;
}

.brand-mark {
  width: 38px;
  height: 38px;
  border-radius: 12px;
  background: linear-gradient(135deg, #22c55e, #f97316);
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 900;
  font-size: 20px;
  color: #fff;
}

.brand-name {
  font-size: 20px;
  font-weight: 800;
}

.brand-sub {
  font-size: 11px;
  color: #94a3b8;
  margin-top: 2px;
}

.menu {
  background: transparent;
  border-right: none;
}

.menu :deep(.el-menu-item) {
  color: #cbd5e1;
  border-radius: 10px;
  margin-bottom: 4px;
}

.menu :deep(.el-menu-item:hover) {
  background: rgba(255, 255, 255, 0.08);
  color: #fff;
}

.menu :deep(.el-menu-item.is-active) {
  background: #22c55e;
  color: #fff;
}

.menu-group {
  color: #64748b;
  font-size: 12px;
  padding: 18px 12px 6px;
}

.header {
  background: #fff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  box-shadow: 0 1px 8px rgba(15, 23, 42, 0.06);
}

.header-title {
  font-weight: 600;
  color: #334155;
}

.user-box {
  display: flex;
  align-items: center;
  gap: 12px;
}

.user-role {
  font-size: 12px;
  color: #16a34a;
  background: #dcfce7;
  padding: 3px 8px;
  border-radius: 999px;
}

.user-name {
  font-weight: 600;
}

.main {
  padding: 22px;
}
</style>
