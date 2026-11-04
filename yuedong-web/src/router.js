import { createRouter, createWebHistory } from 'vue-router'
import Login from './views/Login.vue'
import MainLayout from './layouts/MainLayout.vue'
import Dashboard from './views/Dashboard.vue'
import SportRecords from './views/SportRecords.vue'
import Points from './views/Points.vue'
import Board from './views/Board.vue'
import AdminRules from './views/AdminRules.vue'
import AdminRecords from './views/AdminRecords.vue'
import Mall from './views/Mall.vue'
import Orders from './views/Orders.vue'
import MyCoupons from './views/MyCoupons.vue'
import AdminProducts from './views/AdminProducts.vue'
import AdminCoupons from './views/AdminCoupons.vue'
import AdminSeasons from './views/AdminSeasons.vue'
import Assistant from './views/Assistant.vue'

const routes = [
  { path: '/login', component: Login },
  {
    path: '/',
    component: MainLayout,
    children: [
      { path: '', component: Dashboard, meta: { auth: true } },
      { path: 'sport', component: SportRecords, meta: { auth: true } },
      { path: 'points', component: Points, meta: { auth: true } },
      { path: 'board', component: Board },
      { path: 'mall', component: Mall, meta: { auth: true } },
      { path: 'orders', component: Orders, meta: { auth: true } },
      { path: 'coupons', component: MyCoupons, meta: { auth: true } },
      { path: 'assistant', component: Assistant, meta: { auth: true } },
      { path: 'admin/products', component: AdminProducts, meta: { auth: true, admin: true } },
      { path: 'admin/coupons', component: AdminCoupons, meta: { auth: true, admin: true } },
      { path: 'admin/seasons', component: AdminSeasons, meta: { auth: true, admin: true } },
      { path: 'admin/rules', component: AdminRules, meta: { auth: true, admin: true } },
      { path: 'admin/records', component: AdminRecords, meta: { auth: true, admin: true } }
    ]
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach((to) => {
  const token = localStorage.getItem('yuedong_token')
  const user = JSON.parse(localStorage.getItem('yuedong_user') || 'null')
  if (to.meta.auth && !token) {
    return '/login'
  }
  if (to.meta.admin && user?.role !== 'ADMIN') {
    return '/'
  }
  if (to.path === '/login' && token) {
    return '/'
  }
  return true
})

export default router
