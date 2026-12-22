/**
 * 登录态全局仓库（Pinia）。
 * 职责：保存当前用户的 token 与用户信息，并同步到 localStorage，
 * 使刷新页面后仍保持登录；同时提供 isLogin / isAdmin 两个派生状态。
 * 被谁引用：Login.vue / Register.vue（登录与注册自动登录）、MainLayout.vue（菜单与退出）、
 * Profile.vue（资料更新后刷新）、AdminUsers.vue（本人行判断）、Board.vue（高亮本人行）、
 * Assistant.vue（手动携带 token 与 401 登出）；request.js 与 router.js 直接共享同一份 localStorage 键。
 */
import { defineStore } from 'pinia'
import { login as loginApi, getMe } from './api'

// localStorage 存储键，与 request.js、router.js 中使用的键必须保持一致
const TOKEN_KEY = 'yuedong_token'
const USER_KEY = 'yuedong_user'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: localStorage.getItem(TOKEN_KEY) || '',
    user: JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  }),
  getters: {
    isLogin: (state) => !!state.token,
    isAdmin: (state) => state.user?.role === 'ADMIN'
  },
  actions: {
    async login(form) {
      const data = await loginApi(form)
      this.token = data.token
      this.user = data.user
      localStorage.setItem(TOKEN_KEY, data.token)
      localStorage.setItem(USER_KEY, JSON.stringify(data.user))
      return data
    },
    async refreshMe() {
      this.user = await getMe()
      localStorage.setItem(USER_KEY, JSON.stringify(this.user))
    },
    // MainLayout 主动退出与 Assistant.vue 401 失效共用
    logout() {
      this.token = ''
      this.user = null
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem(USER_KEY)
    }
  }
})
