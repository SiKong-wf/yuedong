/**
 * Vite 开发与构建配置。
 *
 * 开发服务器固定 5173；/api 和 /agent 都代理到网关 8080，
 * 这样前端只认一个后端入口，JWT 校验和路由都由网关统一处理。
 * /agent 不直连 8090，避免绕过网关的用户身份注入。
 */
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      // 业务微服务接口：user/sport/points/product
      '/api': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true
      },
      // AI 教练接口：网关校验 JWT 后转发到 Agent 8090，SSE 也会经此代理
      '/agent': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true
      }
    }
  }
})
