<!--
  主框架：深墨绿训练导航 + 暖纸色内容区。
  桌面端固定侧栏，窄屏切换为可关闭抽屉；用户信息、权限菜单与路由逻辑保持不变。
-->
<template>
  <div class="app-shell">
    <button
      v-if="navOpen"
      class="nav-backdrop"
      type="button"
      aria-label="关闭导航"
      @click="navOpen = false"
    ></button>

    <aside id="app-navigation" class="sidebar" :class="{ 'is-open': navOpen }" aria-label="主导航">
      <router-link class="brand" to="/" aria-label="悦动首页">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 32 32" fill="none">
            <path d="M7 22.5 13.5 9l4 8L23 7" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M6 26h20" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" />
          </svg>
        </span>
        <span>
          <span class="brand-name">悦动</span>
          <span class="brand-sub">YUEDONG CLUB</span>
        </span>
      </router-link>

      <button class="sidebar-close" type="button" aria-label="关闭导航" @click="navOpen = false">
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="m6 6 12 12M18 6 6 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
        </svg>
      </button>

      <div class="nav-caption">PERSONAL JOURNAL</div>
      <el-menu :default-active="route.path" router class="menu" @select="navOpen = false">
        <el-menu-item index="/"><span class="nav-index">01</span><span>今日概览</span></el-menu-item>
        <el-menu-item index="/sport"><span class="nav-index">02</span><span>运动记录</span></el-menu-item>
        <el-menu-item index="/points"><span class="nav-index">03</span><span>积分与签到</span></el-menu-item>
        <el-menu-item index="/board"><span class="nav-index">04</span><span>赛季总榜</span></el-menu-item>
        <div class="menu-group">生活方式</div>
        <el-menu-item index="/mall"><span class="nav-index">05</span><span>运动商城</span></el-menu-item>
        <el-menu-item index="/orders"><span class="nav-index">06</span><span>我的订单</span></el-menu-item>
        <el-menu-item index="/coupons"><span class="nav-index">07</span><span>我的优惠券</span></el-menu-item>
        <el-menu-item index="/assistant"><span class="nav-index">08</span><span>AI 教练</span><span class="nav-new">AI</span></el-menu-item>
        <template v-if="auth.isAdmin">
          <div class="menu-group">管理工作台</div>
          <el-menu-item index="/admin/records"><span class="nav-index">A1</span><span>运动记录</span></el-menu-item>
          <el-menu-item index="/admin/users"><span class="nav-index">A2</span><span>用户管理</span></el-menu-item>
          <el-menu-item index="/admin/products"><span class="nav-index">A3</span><span>商品管理</span></el-menu-item>
          <el-menu-item index="/admin/seckill"><span class="nav-index">A4</span><span>秒杀管理</span></el-menu-item>
          <el-menu-item index="/admin/coupons"><span class="nav-index">A5</span><span>优惠券管理</span></el-menu-item>
          <el-menu-item index="/admin/seasons"><span class="nav-index">A6</span><span>赛季管理</span></el-menu-item>
        </template>
      </el-menu>

      <div class="sidebar-note">
        <span class="status-dot" aria-hidden="true"></span>
        <div>
          <strong>保持热爱，持续在场</strong>
          <span>让每一次运动都有回响</span>
        </div>
      </div>
    </aside>

    <section class="workspace">
      <header class="header">
        <div class="header-left">
          <button
            class="menu-toggle"
            type="button"
            aria-label="打开导航"
            aria-controls="app-navigation"
            :aria-expanded="navOpen"
            @click="navOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M4 7h16M4 12h16M4 17h11" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
          </button>
          <div>
            <div class="header-kicker">TRAINING JOURNAL</div>
            <div class="header-title">{{ pageTitle }}</div>
          </div>
        </div>

        <div class="user-box">
          <UserAvatar :avatar="auth.user?.avatar" :name="auth.user?.nickname || auth.user?.username" :size="38" />
          <div class="user-identity">
            <span class="user-name">{{ auth.user?.nickname || auth.user?.username }}</span>
            <span class="user-role">{{ auth.isAdmin ? '管理员' : '运动成员' }}</span>
          </div>
          <div class="user-actions">
            <button type="button" @click="router.push('/profile')">个人资料</button>
            <button type="button" class="logout-action" @click="logout">退出</button>
          </div>
        </div>
      </header>

      <main class="main">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </section>
  </div>
</template>

<script setup>
import { ElMenu, ElMenuItem } from 'element-plus'
// 布局只负责导航、身份展示和移动端抽屉；业务数据仍由各页面自行加载。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../store'
import UserAvatar from '../components/UserAvatar.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const navOpen = ref(false)

const titles = {
  '/': '今日概览',
  '/sport': '运动记录',
  '/points': '积分与签到',
  '/board': '赛季总榜',
  '/mall': '运动商城',
  '/orders': '我的订单',
  '/coupons': '我的优惠券',
  '/assistant': 'AI 运动教练',
  '/profile': '个人资料',
  '/admin/records': '全平台运动记录',
  '/admin/users': '用户管理',
  '/admin/products': '商品管理',
  '/admin/seckill': '秒杀管理',
  '/admin/coupons': '优惠券管理',
  '/admin/seasons': '赛季管理'
}
const pageTitle = computed(() => titles[route.path] || '运动打卡与积分')

watch(() => route.path, () => {
  navOpen.value = false
})

watch(navOpen, (open) => {
  document.body.style.overflow = open ? 'hidden' : ''
})

function logout() {
  auth.logout()
  router.push('/login')
}

onBeforeUnmount(() => {
  document.body.style.overflow = ''
})
</script>

<style scoped>
.app-shell {
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  min-height: 100vh;
}

.sidebar {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  flex-direction: column;
  height: 100svh;
  padding: 28px 18px 22px;
  overflow: hidden;
  background: var(--color-primary-deep);
  color: var(--color-on-dark);
}

.sidebar::after {
  content: "";
  position: absolute;
  right: -75px;
  bottom: 70px;
  width: 180px;
  height: 180px;
  border: 1px solid rgba(247, 244, 233, 0.08);
  border-radius: 50%;
  box-shadow: 0 0 0 28px rgba(247, 244, 233, 0.025), 0 0 0 56px rgba(247, 244, 233, 0.02);
  pointer-events: none;
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 10px;
  color: inherit;
  text-decoration: none;
}

.brand-mark {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  flex: none;
  background: var(--color-accent);
  border-radius: 50%;
  color: var(--color-primary-deep);
  transition: transform var(--dur-base) var(--ease-out);
}

.brand:hover .brand-mark {
  transform: rotate(-10deg);
}

.brand-mark svg {
  width: 26px;
  height: 26px;
}

.brand-name {
  display: block;
  font-family: var(--font-serif);
  font-size: 22px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: 0.14em;
}

.brand-sub {
  display: block;
  margin-top: 5px;
  color: var(--color-on-dark-muted);
  font-family: var(--font-display);
  font-size: 9px;
  letter-spacing: 0.18em;
}

.nav-caption {
  margin: 42px 14px 12px;
  color: #84998b;
  font-family: var(--font-display);
  font-size: 9px;
  letter-spacing: 0.17em;
}

.menu {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  background: transparent;
  border-right: 0;
  scrollbar-width: thin;
}

.menu :deep(.el-menu-item) {
  display: flex;
  gap: 13px;
  height: 46px;
  margin: 3px 0;
  padding: 0 14px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  color: #c4d0c7;
  font-size: 13px;
  transition: color var(--dur-fast) ease-out, background var(--dur-fast) ease-out,
    transform var(--dur-fast) ease-out;
}

.menu :deep(.el-menu-item:hover) {
  background: rgba(247, 244, 233, 0.07);
  color: var(--color-on-dark);
  transform: translateX(3px);
}

.menu :deep(.el-menu-item.is-active) {
  background: var(--color-accent);
  color: var(--color-primary-deep);
  font-weight: 700;
}

.nav-index {
  width: 20px;
  flex: none;
  color: #7f9687;
  font-family: var(--font-display);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.05em;
}

.menu :deep(.is-active) .nav-index {
  color: var(--color-primary-deep);
}

.nav-new {
  margin-left: auto;
  padding: 0 5px;
  border: 1px solid currentColor;
  border-radius: 3px;
  font-family: var(--font-display);
  font-size: 8px;
  line-height: 16px;
}

.menu-group {
  margin: 24px 14px 8px;
  color: #7f9687;
  font-size: 10px;
  letter-spacing: 0.12em;
}

.sidebar-note {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 18px;
  padding: 18px 10px 0;
  border-top: 1px solid rgba(247, 244, 233, 0.12);
}

.status-dot {
  width: 7px;
  height: 7px;
  flex: none;
  margin-top: 7px;
  background: var(--color-accent);
  border-radius: 50%;
  box-shadow: 0 0 0 4px rgba(255, 120, 73, 0.12);
}

.sidebar-note strong,
.sidebar-note span {
  display: block;
}

.sidebar-note strong {
  font-size: 11px;
  font-weight: 600;
}

.sidebar-note div > span {
  margin-top: 3px;
  color: #84998b;
  font-size: 10px;
}

.workspace {
  min-width: 0;
}

.header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 88px;
  padding: 0 clamp(24px, 3vw, 48px);
  background: rgba(242, 240, 232, 0.9);
  border-bottom: 1px solid var(--color-border);
  backdrop-filter: blur(16px);
}

.header-left {
  display: flex;
  align-items: center;
  gap: 14px;
}

.header-kicker {
  color: var(--color-muted);
  font-family: var(--font-display);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.17em;
}

.header-title {
  margin-top: 1px;
  color: var(--color-primary-deep);
  font-size: 15px;
  font-weight: 600;
}

.user-box,
.user-actions {
  display: flex;
  align-items: center;
}

.user-box {
  gap: 12px;
}

.user-identity {
  min-width: 72px;
}

.user-name,
.user-role {
  display: block;
}

.user-name {
  max-width: 120px;
  overflow: hidden;
  color: var(--color-primary-deep);
  font-size: 13px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-role {
  color: var(--color-muted);
  font-size: 10px;
}

.user-actions {
  gap: 2px;
  margin-left: 8px;
  padding-left: 12px;
  border-left: 1px solid var(--color-border);
}

.user-actions button {
  min-height: 44px;
  padding: 0 10px;
  background: transparent;
  border: 0;
  border-radius: var(--radius-sm);
  color: var(--color-muted);
  cursor: pointer;
  font-size: 12px;
}

.user-actions button:hover {
  background: var(--color-primary-soft);
  color: var(--color-primary);
}

.user-actions .logout-action:hover {
  background: #f7e8e4;
  color: var(--color-danger);
}

.main {
  width: 100%;
  max-width: 1580px;
  margin: 0 auto;
  padding: 36px clamp(24px, 3vw, 48px) 56px;
}

.menu-toggle,
.sidebar-close,
.nav-backdrop {
  display: none;
}

.page-enter-active,
.page-leave-active {
  transition: opacity 220ms ease-out, transform 300ms var(--ease-out);
}

.page-enter-from {
  opacity: 0;
  transform: translateY(12px);
}

.page-leave-to {
  opacity: 0;
  transform: translateY(-5px);
}

@media (max-width: 1024px) {
  .app-shell {
    display: block;
  }

  .sidebar {
    position: fixed;
    left: 0;
    transform: translateX(-102%);
    width: 272px;
    transition: transform var(--dur-base) var(--ease-out);
  }

  .sidebar.is-open {
    transform: translateX(0);
    box-shadow: var(--shadow-3);
  }

  .nav-backdrop {
    position: fixed;
    z-index: 29;
    inset: 0;
    display: block;
    width: 100%;
    height: 100%;
    padding: 0;
    background: rgba(14, 43, 34, 0.5);
    border: 0;
    backdrop-filter: blur(3px);
  }

  .sidebar-close {
    position: absolute;
    top: 26px;
    right: 16px;
    display: grid;
    place-items: center;
    width: 44px;
    height: 44px;
    padding: 0;
    background: transparent;
    border: 0;
    border-radius: 50%;
    color: var(--color-on-dark-muted);
  }

  .sidebar-close:hover {
    background: rgba(247, 244, 233, 0.08);
    color: var(--color-on-dark);
  }

  .sidebar-close svg {
    width: 22px;
  }

  .menu-toggle {
    display: grid;
    place-items: center;
    width: 44px;
    height: 44px;
    margin-left: -10px;
    padding: 0;
    background: transparent;
    border: 0;
    border-radius: 50%;
    color: var(--color-primary);
  }

  .menu-toggle:hover {
    background: var(--color-primary-soft);
  }

  .menu-toggle svg {
    width: 24px;
  }
}

@media (max-width: 640px) {
  .header {
    height: 74px;
    padding: 0 16px;
  }

  .header-kicker,
  .user-role,
  .user-actions .logout-action {
    display: none;
  }

  .header-title {
    font-size: 13px;
  }

  .user-box {
    gap: 8px;
  }

  .user-identity {
    min-width: 0;
  }

  .user-name {
    max-width: 72px;
    font-size: 12px;
  }

  .user-actions {
    margin: 0;
    padding: 0;
    border: 0;
  }

  .user-actions button {
    padding: 0 6px;
    font-size: 11px;
  }

  .main {
    padding: 24px 16px 40px;
  }
}
</style>
