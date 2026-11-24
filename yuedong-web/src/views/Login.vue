<!--
  页面：登录（Login）。
  路由：/login（无需登录；已登录用户访问会被 router.js 守卫重定向到首页）。
  依赖接口：auth/login（经 store.js 的 auth.login 调用），失败提示由 request.js 统一处理。
-->
<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-title">悦动</div>
      <div class="login-subtitle">运动打卡与积分平台</div>
      <el-form :model="form" label-position="top" @keyup.enter="submit">
        <el-form-item label="用户名">
          <el-input v-model="form.username" placeholder="请输入用户名" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="form.password" type="password" show-password placeholder="请输入密码" />
        </el-form-item>
        <el-button type="success" size="large" style="width: 100%" :loading="loading" @click="submit">
          登录
        </el-button>
      </el-form>
      <div class="register-link">没有账号？<router-link to="/register">去注册</router-link></div>
      <div class="demo-tip">
        管理员：admin / admin123<br />
        普通用户：user / user123
      </div>
    </div>
  </div>
</template>

<script setup>
// 登录页组件职责：收集用户名密码并完成登录。
// 关键状态：form（表单，默认填充演示账号）、loading（提交中禁用按钮）。
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../store'

const router = useRouter()
const auth = useAuthStore()
const loading = ref(false)
// 预填演示账号，方便本地体验；管理员可用 admin / admin123
const form = reactive({ username: 'user', password: 'user123' })

// 提交登录：校验必填 -> 调用 store 登录（写入 token 与用户信息）-> 跳转首页
async function submit() {
  if (!form.username || !form.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  loading.value = true
  try {
    await auth.login(form)
    ElMessage.success('登录成功')
    router.push('/')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.register-link {
  margin-top: 16px;
  text-align: center;
  color: #64748b;
  font-size: 13px;
}

.register-link a {
  color: #16a34a;
  font-weight: 600;
  text-decoration: none;
}
</style>
