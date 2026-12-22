<!--
  页面：注册（Register）。
  路由：/register（已登录访问时由路由守卫重定向至首页）。
  依赖接口：register（创建账号）、auth.login（自动登录）、uploadAvatar（可选头像上传）、auth.refreshMe（同步用户信息）。
-->
<template>
  <div class="login-page is-register">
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
        <div class="auth-kicker">YOUR NEXT CHAPTER</div>
        <h1 class="auth-heading">下一程，<br /><em>一起出发。</em></h1>
        <p class="auth-copy">不需要等到状态完美。创建你的运动档案，让每一次出发、每一滴汗水都有清晰记录。</p>
      </div>
      <div class="auth-stamp">START<br />TODAY<br />001</div>
      <div class="auth-meta"><span>建立档案</span><span>记录进步</span><span>遇见同好</span></div>
    </section>

    <main class="login-panel">
      <div class="login-card">
        <div class="login-eyebrow">JOIN THE CLUB / 加入悦动</div>
        <h2 class="login-title">建立你的运动档案</h2>
        <p class="login-subtitle">从一个名字开始，之后每一步都会被认真记下。</p>

        <div class="avatar-upload">
          <UserAvatar :avatar="avatarPreview" :name="form.nickname || form.username" :size="72" />
          <div>
            <el-upload accept="image/jpeg,image/png,image/webp" :auto-upload="false" :show-file-list="false" :on-change="handleAvatarChange">
              <el-button>选择头像</el-button>
            </el-upload>
            <div class="avatar-hint">jpg / png / webp，不超过 2MB，可跳过</div>
          </div>
        </div>

        <el-form :model="form" label-position="top" @keyup.enter="submit">
          <el-form-item label="用户名">
            <el-input v-model="form.username" autocomplete="username" maxlength="30" placeholder="3~30 个字符" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input v-model="form.password" type="password" autocomplete="new-password" show-password maxlength="30" placeholder="6~30 个字符" />
          </el-form-item>
          <el-form-item label="确认密码">
            <el-input v-model="form.confirmPassword" type="password" autocomplete="new-password" show-password maxlength="30" placeholder="请再次输入密码" />
          </el-form-item>
          <el-form-item label="昵称（可选）">
            <el-input v-model="form.nickname" maxlength="30" placeholder="不填则使用用户名" />
          </el-form-item>
          <el-button class="login-submit" type="success" size="large" :loading="loading" @click="submit">
            {{ loading ? '正在创建...' : '创建账号，开始运动' }}
          </el-button>
        </el-form>
        <div class="login-footer">已经有账号？<router-link to="/login">返回登录 →</router-link></div>
      </div>
    </main>
  </div>
</template>

<script setup>
import { ElButton, ElForm, ElFormItem, ElInput, ElMessage, ElUpload } from 'element-plus'
import { onBeforeUnmount, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { register, uploadAvatar } from '../api'
import { useAuthStore } from '../store'
import UserAvatar from '../components/UserAvatar.vue'

const router = useRouter()
const auth = useAuthStore()
const loading = ref(false)
const form = reactive({ username: '', password: '', confirmPassword: '', nickname: '' })
const avatarFile = ref(null)
const avatarPreview = ref('')
const AVATAR_TYPES = ['image/jpeg', 'image/png', 'image/webp']
const MAX_AVATAR_SIZE = 2 * 1024 * 1024

function handleAvatarChange(uploadFile) {
  const file = uploadFile.raw
  if (!file) return
  if (!AVATAR_TYPES.includes(file.type)) {
    ElMessage.warning('头像仅支持 jpg、png、webp 格式')
    return
  }
  if (file.size > MAX_AVATAR_SIZE) {
    ElMessage.warning('头像大小不能超过 2MB')
    return
  }
  if (avatarPreview.value) URL.revokeObjectURL(avatarPreview.value)
  avatarFile.value = file
  avatarPreview.value = URL.createObjectURL(file)
}

onBeforeUnmount(() => {
  if (avatarPreview.value) URL.revokeObjectURL(avatarPreview.value)
})

function validate() {
  const username = form.username.trim()
  const nickname = form.nickname.trim()
  if (!username) {
    ElMessage.warning('请输入用户名')
    return false
  }
  if (username.length < 3 || username.length > 30) {
    ElMessage.warning('用户名长度需在 3~30 之间')
    return false
  }
  if (!form.password || form.password.length < 6 || form.password.length > 30) {
    ElMessage.warning('密码长度需在 6~30 之间')
    return false
  }
  if (form.password !== form.confirmPassword) {
    ElMessage.warning('两次输入的密码不一致')
    return false
  }
  if (nickname.length > 30) {
    ElMessage.warning('昵称不能超过 30 个字符')
    return false
  }
  return true
}

async function submit() {
  if (!validate()) return
  loading.value = true
  try {
    const username = form.username.trim()
    const nickname = form.nickname.trim()
    await register({ username, password: form.password, nickname: nickname || undefined })
    await auth.login({ username, password: form.password })
    let avatarFailed = false
    if (avatarFile.value) {
      try {
        await uploadAvatar(avatarFile.value)
        await auth.refreshMe()
      } catch {
        avatarFailed = true
      }
    }
    if (avatarFailed) {
      ElMessage.warning('注册成功，头像上传失败，可到个人资料重试')
    } else {
      ElMessage.success('注册成功，开始第一段运动旅程吧')
    }
    router.push('/')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.avatar-upload {
  display: flex;
  align-items: center;
  gap: 16px;
}

.avatar-hint {
  max-width: 250px;
  margin-top: 6px;
  font-size: 11px;
  line-height: 1.6;
}
</style>
