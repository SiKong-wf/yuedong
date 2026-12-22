<!--
  页面：登录（Login）。
  路由：/login（已登录访问时由路由守卫重定向至首页）。
  依赖接口：auth.login（见 store.js -> api.js）。
-->
<template>
  <div class="login-page">
    <section class="auth-visual" aria-label="悦动品牌介绍">
      <div class="auth-brand">
        <span class="auth-brand-mark" aria-hidden="true">
          <svg viewBox="0 0 32 32" fill="none">
            <path d="M7 22.5 13.5 9l4 8L23 7M6 26h20" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </span>
        <span class="auth-brand-name">悦动</span>
        <span class="auth-brand-en">YUEDONG CLUB</span>
      </div>

      <div class="auth-story">
        <div class="auth-kicker">MOVE WITH PURPOSE</div>
        <h1 class="auth-heading">把热爱，<br /><em>练成日常。</em></h1>
        <p class="auth-copy">从一次十分钟的轻松运动开始，记录成长、积累积分，也让每一个普通日子拥有向前的节奏。</p>
      </div>

      <div class="auth-stamp">MOVE<br />DAILY<br />001</div>
      <div class="auth-meta"><span>运动记录</span><span>积分成长</span><span>AI 教练</span></div>
    </section>

    <main class="login-panel">
      <div class="login-card">
        <div class="login-eyebrow">WELCOME BACK / 欢迎回来</div>
        <h2 class="login-title">继续你的<br />运动节奏。</h2>
        <p class="login-subtitle">登录悦动，查看今天的积分、排名与训练进度。</p>

        <el-form :model="form" label-position="top" @keyup.enter="submit">
          <el-form-item label="用户名">
            <el-input v-model="form.username" autocomplete="username" placeholder="请输入用户名" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input v-model="form.password" type="password" autocomplete="current-password" show-password placeholder="请输入密码" />
          </el-form-item>
          <el-button class="login-submit" type="success" size="large" :loading="loading" @click="submit">
            {{ loading ? '正在进入...' : '进入我的运动空间' }}
          </el-button>
        </el-form>

        <div class="register-link">第一次来悦动？<router-link to="/register">创建账号 →</router-link></div>
        <div class="demo-tip">
          <strong>本地演示账号</strong>
          <span>管理员　admin / admin123</span>
          <span>普通用户　user / user123</span>
        </div>
      </div>
    </main>
  </div>
</template>

<script setup>
import { ElButton, ElForm, ElFormItem, ElInput, ElMessage } from 'element-plus'
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../store'

const router = useRouter()
const auth = useAuthStore()
const loading = ref(false)
const form = reactive({ username: 'user', password: 'user123' })

async function submit() {
  if (!form.username || !form.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  loading.value = true
  try {
    await auth.login(form)
    ElMessage.success('登录成功，欢迎回来')
    router.push('/')
  } finally {
    loading.value = false
  }
}
</script>
