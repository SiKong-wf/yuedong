/**
 * 登录态全局仓库（Pinia）。
 * 职责：保存当前用户的 token 与用户信息，并同步到 localStorage，
 * 使刷新页面后仍保持登录；同时提供 isLogin / isAdmin 两个派生状态。
 * 被谁引用：Login.vue（登录）、MainLayout.vue（菜单与退出登录）、Board.vue（高亮本人行）、
 * Assistant.vue（手动携带 token 调用流式接口）、router.js 守卫（直接读取同一份 localStorage 键）。
 */
import { defineStore } from 'pinia'
import { login as loginApi, getMe } from './api'

// localStorage 存储键，与 request.js、router.js 中使用的键必须保持一致
const TOKEN_KEY = 'yuedong_token'
const USER_KEY = 'yuedong_user'

export const useAuthStore = defineStore('auth', {
  // 初始状态直接从 localStorage 恢复，保证刷新后登录态不丢
  state: () => ({
    token: localStorage.getItem(TOKEN_KEY) || '',
    user: JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  }),
  getters: {
    // 是否已登录
    isLogin: (state) => !!state.token,
    // 是否管理员，用于控制管理端菜单与路由
    isAdmin: (state) => state.user?.role === 'ADMIN'
  },
  actions: {
    // 登录：调用登录接口，成功后写入仓库与 localStorage，返回后端数据（含 token、user）
    async login(form) {
      const data = await loginApi(form)
      this.token = data.token
      this.user = data.user
      localStorage.setItem(TOKEN_KEY, data.token)
      localStorage.setItem(USER_KEY, JSON.stringify(data.user))
      return data
    },
    // 重新拉取当前用户信息（例如资料变更后），并同步本地缓存
    async refreshMe() {
      this.user = await getMe()
      localStorage.setItem(USER_KEY, JSON.stringify(this.user))
    },
    // 退出登录：清空内存状态与本地缓存，令牌失效由 401 处理的场景也会复用
    logout() {
      this.token = ''
      this.user = null
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem(USER_KEY)
    }
  }
})
