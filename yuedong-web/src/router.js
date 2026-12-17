/**
 * 前端路由表与全局路由守卫。
 * 职责：
 * 1. 声明登录页与主框架（layouts/MainLayout.vue）下的全部业务页面；
 * 2. 通过 meta.auth 标记需要登录、meta.admin 标记仅管理员可访问；
 * 3. beforeEach 中做登录态与角色校验，并阻止已登录用户重复进入登录页。
 * 被谁引用：main.js 中 app.use(router) 注册；MainLayout.vue 的菜单跳转、
 * 各页面的 $router.push 以及 request.js 401 后的整页跳转都依赖这里的路径。
 */
import { createRouter, createWebHistory } from 'vue-router'
import MainLayout from './layouts/MainLayout.vue'

const Login = () => import('./views/Login.vue')
const Register = () => import('./views/Register.vue')
const Dashboard = () => import('./views/Dashboard.vue')
const SportRecords = () => import('./views/SportRecords.vue')
const Points = () => import('./views/Points.vue')
const Board = () => import('./views/Board.vue')
const AdminRecords = () => import('./views/AdminRecords.vue')
const Mall = () => import('./views/Mall.vue')
const Orders = () => import('./views/Orders.vue')
const MyCoupons = () => import('./views/MyCoupons.vue')
const AdminProducts = () => import('./views/AdminProducts.vue')
const AdminSeckill = () => import('./views/AdminSeckill.vue')
const AdminCoupons = () => import('./views/AdminCoupons.vue')
const AdminSeasons = () => import('./views/AdminSeasons.vue')
const Assistant = () => import('./views/Assistant.vue')
const Profile = () => import('./views/Profile.vue')
const AdminUsers = () => import('./views/AdminUsers.vue')

// 路由表：登录页独立成页；其余页面作为 MainLayout 的子路由渲染在内容区
// meta.auth 需要登录，meta.admin 需要管理员角色（普通用户会被守卫重定向到首页）
const routes = [
  { path: '/login', component: Login },
  { path: '/register', component: Register },
  {
    path: '/',
    component: MainLayout,
    children: [
      { path: '', component: Dashboard, meta: { auth: true } },
      { path: 'sport', component: SportRecords, meta: { auth: true } },
      { path: 'points', component: Points, meta: { auth: true } },
      // 赛季总榜允许游客浏览，因此不标记 auth（页面内部再按需查询个人排名）
      { path: 'board', component: Board },
      { path: 'mall', component: Mall, meta: { auth: true } },
      { path: 'orders', component: Orders, meta: { auth: true } },
      { path: 'coupons', component: MyCoupons, meta: { auth: true } },
      { path: 'assistant', component: Assistant, meta: { auth: true } },
      { path: 'profile', component: Profile, meta: { auth: true } },
      { path: 'admin/users', component: AdminUsers, meta: { auth: true, admin: true } },
      { path: 'admin/products', component: AdminProducts, meta: { auth: true, admin: true } },
      { path: 'admin/seckill', component: AdminSeckill, meta: { auth: true, admin: true } },
      { path: 'admin/coupons', component: AdminCoupons, meta: { auth: true, admin: true } },
      { path: 'admin/seasons', component: AdminSeasons, meta: { auth: true, admin: true } },
      { path: 'admin/records', component: AdminRecords, meta: { auth: true, admin: true } }
    ]
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 全局前置守卫：按 meta 声明依次校验登录态与管理员权限
router.beforeEach((to) => {
  const token = localStorage.getItem('yuedong_token')
  const user = JSON.parse(localStorage.getItem('yuedong_user') || 'null')
  // 未登录访问受保护页面：跳到登录页
  if (to.meta.auth && !token) {
    return '/login'
  }
  // 已登录但非管理员访问管理端页面：退回首页（后端仍会做 403 兜底）
  if (to.meta.admin && user?.role !== 'ADMIN') {
    return '/'
  }
  // 已登录再访问登录页或注册页：直接进入首页
  if ((to.path === '/login' || to.path === '/register') && token) {
    return '/'
  }
  return true
})

export default router
