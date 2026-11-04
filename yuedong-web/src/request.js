import axios from 'axios'
import { ElMessage } from 'element-plus'

const request = axios.create({
  baseURL: '/api',
  timeout: 10000
})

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
    return Promise.reject(new Error(message))
  },
  (error) => {
    const status = error.response?.status
    const body = error.response?.data
    if (status === 401) {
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
