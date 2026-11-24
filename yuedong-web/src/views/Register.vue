<!--
  页面：注册（Register）。
  路由：/register（无需登录，独立于 MainLayout 之外，见 router.js）。
  依赖接口：api.register（创建账号）、auth.login（注册成功后自动登录），
  失败提示由 request.js 统一处理。
-->
<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-title">悦动</div>
      <div class="login-subtitle">创建账号，开始运动打卡</div>
      <div class="avatar-upload">
        <UserAvatar :avatar="avatarPreview" :name="form.nickname || form.username" :size="80" />
        <div>
          <el-upload
            accept="image/jpeg,image/png,image/webp"
            :auto-upload="false"
            :show-file-list="false"
            :on-change="handleAvatarChange"
          >
            <el-button>选择头像</el-button>
          </el-upload>
          <div class="avatar-hint">支持 jpg、png、webp，不超过 2MB，可跳过</div>
        </div>
      </div>
      <el-form :model="form" label-position="top" @keyup.enter="submit">
        <el-form-item label="用户名">
          <el-input v-model="form.username" maxlength="30" placeholder="3~30 个字符" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="form.password" type="password" show-password maxlength="30" placeholder="6~30 个字符" />
        </el-form-item>
        <el-form-item label="确认密码">
          <el-input v-model="form.confirmPassword" type="password" show-password maxlength="30" placeholder="请再次输入密码" />
        </el-form-item>
        <el-form-item label="昵称（可选）">
          <el-input v-model="form.nickname" maxlength="30" placeholder="不填则使用用户名" />
        </el-form-item>
        <el-button type="success" size="large" style="width: 100%" :loading="loading" @click="submit">
          注册
        </el-button>
      </el-form>
      <div class="login-footer">
        已有账号？<router-link to="/login">去登录</router-link>
      </div>
    </div>
  </div>
</template>

<script setup>
// 注册页组件职责：校验注册表单后创建账号，并立即登录进入首页。
// 关键状态：form（用户名、密码、确认密码、可选昵称）、loading（提交中禁用按钮）。
import { onBeforeUnmount, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { register, uploadAvatar } from '../api'
import { useAuthStore } from '../store'
import UserAvatar from '../components/UserAvatar.vue'

const router = useRouter()
const auth = useAuthStore()
const loading = ref(false)
const form = reactive({
  username: '',
  password: '',
  confirmPassword: '',
  nickname: ''
})
const avatarFile = ref(null)
const avatarPreview = ref('')
const AVATAR_TYPES = ['image/jpeg', 'image/png', 'image/webp']
const MAX_AVATAR_SIZE = 2 * 1024 * 1024

// 选择头像只做本地预览，注册并登录成功后再调用上传接口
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
  if (avatarPreview.value) {
    URL.revokeObjectURL(avatarPreview.value)
  }
  avatarFile.value = file
  avatarPreview.value = URL.createObjectURL(file)
}

// 离开页面时释放预览地址，避免内存泄漏
onBeforeUnmount(() => {
  if (avatarPreview.value) {
    URL.revokeObjectURL(avatarPreview.value)
  }
})

// 前端校验：用户名 3~30、密码 6~30、两次密码一致、昵称不超过 30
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

// 提交注册：创建账号后使用同一份账号密码自动登录，再进入首页
async function submit() {
  if (!validate()) return
  loading.value = true
  try {
    const username = form.username.trim()
    const nickname = form.nickname.trim()
    await register({ username, password: form.password, nickname: nickname || undefined })
    await auth.login({ username, password: form.password })
    // 头像单独上传：注册接口不接收文件，登录拿到 token 后再传 OSS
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
      ElMessage.success('注册成功')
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
  margin-bottom: 20px;
}

.avatar-hint {
  margin-top: 8px;
  color: #94a3b8;
  font-size: 12px;
}

.login-footer {
  margin-top: 16px;
  text-align: center;
  color: #64748b;
  font-size: 13px;
}

.login-footer a {
  color: #16a34a;
  font-weight: 600;
  text-decoration: none;
}
</style>
