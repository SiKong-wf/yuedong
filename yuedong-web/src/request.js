/**
 * 全局 HTTP 请求封装（axios 单例）。
 * 职责：
 * 1. 统一注入登录令牌：从 localStorage 的 yuedong_token 读取后写入 Authorization 头；
 * 2. 统一解包后端响应体 { code, msg, data }，业务成功时直接返回 data，页面无需再判断 code；
 * 3. 统一错误处理：401 清理登录态并跳转登录页，403 提示无权限，其余提示后端 msg 或网络异常。
 * 被谁引用：src/api.js 的全部接口函数；store.js（读写同一份 token/user 存储键）、
 * router.js（路由守卫同样读取这两个键）与本文约定共享存储键。
 */
import axios from 'axios'
import { ElMessage } from 'element-plus'

// 开发环境由 Vite 代理将 /api 转发到网关
const request = axios.create({
  baseURL: '/api',
  timeout: 10000
})

// 未登录时原样放行，由后端按接口决定是否返回 401
request.interceptors.request.use((config) => {
  const token = localStorage.getItem('yuedong_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

request.interceptors.response.use(
  (response) => {
    const body = response.data
    if (body && body.code === 200) {
      return body.data
    }
    const message = body?.msg || '请求失败'
    ElMessage.error(message)
    const err = new Error(message)
    err.bizCode = body?.code
    return Promise.reject(err)
  },
  (error) => {
    const status = error.response?.status
    const body = error.response?.data
    if (status === 401) {
      // 已在登录页时不重复跳转，避免循环重定向
      localStorage.removeItem('yuedong_token')
      localStorage.removeItem('yuedong_user')
      if (location.pathname !== '/login') {
        location.href = '/login'
      }
      ElMessage.error(body?.msg || '登录已失效')
    } else if (status === 403) {
      ElMessage.error(body?.msg || '无权限')
    } else {
      ElMessage.error(body?.msg || error.message || '网络异常')
    }
    return Promise.reject(error)
  }
)

export default request
