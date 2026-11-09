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

// 创建 axios 实例：请求统一以 /api 为前缀（开发环境由 Vite 代理转发到网关），超时 10 秒
const request = axios.create({
  baseURL: '/api',
  timeout: 10000
})

// 请求拦截器：为每个请求附加 Bearer Token，未登录时原样放行（由后端返回 401）
request.interceptors.request.use((config) => {
  const token = localStorage.getItem('yuedong_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截器：成功分支负责解包统一响应体，失败分支负责按状态码提示并清理登录态
request.interceptors.response.use(
  (response) => {
    const body = response.data
    if (body && body.code === 200) {
      // 业务成功：直接把 data 交给调用方，页面拿到的就是业务数据本身
      return body.data
    }
    // 业务失败：弹出后端 msg 并 reject，调用方只需处理异常而不用判断 code
    const message = body?.msg || '请求失败'
    ElMessage.error(message)
    return Promise.reject(new Error(message))
  },
  (error) => {
    const status = error.response?.status
    const body = error.response?.data
    if (status === 401) {
      // 401 令牌失效：清空本地登录态并跳转登录页（已在登录页则不重复跳转，避免循环）
      localStorage.removeItem('yuedong_token')
      localStorage.removeItem('yuedong_user')
      if (location.pathname !== '/login') {
        location.href = '/login'
      }
      ElMessage.error(body?.msg || '登录已失效')
    } else if (status === 403) {
      // 403 登录有效但没有权限（例如普通用户访问管理端接口）
      ElMessage.error(body?.msg || '无权限')
    } else {
      // 其他情况：优先后端 msg，其次 axios 错误信息，最后兜底为网络异常
      ElMessage.error(body?.msg || error.message || '网络异常')
    }
    return Promise.reject(error)
  }
)

// 导出单例，供 api.js 复用
export default request
